"""Dev/E2E process supervisor for the API (Windows-safe start/stop).

Starts uvicorn for ``backend.app.main:app`` in the background, waits for the
liveness probe to answer, and records the pid so subsequent runs can stop the
previous instance deterministically (``pkill`` is unreliable on Windows).

Usage:
    python e2e/run_api.py start [--port 8000]
    python e2e/run_api.py stop  [--port 8000]
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E2E_DIR = ROOT / "e2e"
LOG_PATH = E2E_DIR / "api.log"
PID_PATH = E2E_DIR / "api.pid"
WORKER_LOG_PATH = E2E_DIR / "worker.log"
WORKER_PID_PATH = E2E_DIR / "worker.pid"


def _pids_on_port(port: int) -> set[int]:
    """Return the pids of processes listening on the given local TCP port.

    Cross-platform: Windows uses ``netstat -ano`` (the LISTENING format the
    parser below expects); POSIX prefers ``lsof``/``ss`` since Linux netstat
    does not share the Windows flag set or output shape.
    """
    pids: set[int] = set()
    if os.name != "nt":
        for command in (
            ["lsof", "-ti", f"tcp:{port}"],
            ["ss", "-ltnp", f"sport = :{port}"],
        ):
            try:
                out = subprocess.run(  # noqa: S603 - fixed argv, no shell
                    command,
                    capture_output=True,
                    text=True,
                    check=False,
                ).stdout
            except OSError:
                continue
            if command[0] == "lsof":
                pids.update(
                    int(token) for token in out.split() if token.isdigit()
                )
            else:
                # ss -ltnp prints users:(("python",pid=1234,...)) inside the
                # process column.
                for token in out.replace("pid=", " ").replace(",", " ").split():
                    if token.isdigit():
                        pids.add(int(token))
            if pids:
                return pids
        return pids
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],  # noqa: S607 - Windows system tool
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except OSError:
        return pids
    needle = f":{port}"
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or "LISTENING" not in line.upper():
            continue
        if not parts[1].endswith(needle):
            continue
        if parts[-1].isdigit():
            pids.add(int(parts[-1]))
    return pids


def stop(port: int) -> None:
    """Stop any process listening on the port plus the recorded pid.

    Cross-platform: Windows uses ``taskkill /T`` (kills the child uvicorn
    tree), POSIX sends SIGTERM directly (uvicorn handles it and exits).
    """
    targets = set(_pids_on_port(port))
    for pid_file in (PID_PATH, WORKER_PID_PATH):
        if pid_file.exists():
            try:
                targets.add(int(pid_file.read_text().strip()))
            except ValueError:
                pass
    for pid in sorted(targets):
        if pid <= 0:
            continue
        if os.name == "nt":
            subprocess.run(  # noqa: S603 - fixed argv, no shell
                ["taskkill", "/F", "/T", "/PID", str(pid)],  # noqa: S607 - Windows tool
                capture_output=True,
                check=False,
            )
        else:
            import signal

            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    PID_PATH.unlink(missing_ok=True)
    WORKER_PID_PATH.unlink(missing_ok=True)


def start_worker() -> int:
    """Spawn the ingestion worker against the running stack, returning its pid.

    The compose topology runs the API and the worker as separate processes, so the
    local stack does the same: without it the async-ingestion smoke check can only
    ever see a job stay ``queued``, which would make the one-command local story a
    half-truth.
    """
    if WORKER_PID_PATH.exists():
        try:
            existing = int(WORKER_PID_PATH.read_text().strip())
        except ValueError:
            existing = 0
        if existing > 0 and _pid_alive(existing):
            return existing
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    log = WORKER_LOG_PATH.open("a", encoding="utf-8")
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "backend.worker", "--poll", "0.5"],
        cwd=str(ROOT),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    WORKER_PID_PATH.write_text(str(proc.pid))
    return proc.pid


def _pid_alive(pid: int) -> bool:
    """Return True when the process exists (best effort, cross-platform)."""
    if os.name == "nt":
        out = subprocess.run(  # noqa: S603,S607 - Windows system tool
            ["tasklist", "/FI", f"PID eq {pid}"],  # noqa: S607 - Windows system tool
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _port_free(port: int) -> bool:
    """Return True when nothing is listening on the port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def _wait_health(port: int, timeout: float = 45.0) -> bool:
    """Poll the liveness probe until it answers 200 or the timeout elapses."""
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{port}/health"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:  # noqa: S310 - localhost
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    return False


def start(port: int) -> int:
    """Start the API and block until it is healthy. Returns a process exit code."""
    stop(port)
    deadline = time.time() + 20
    while not _port_free(port) and time.time() < deadline:
        time.sleep(0.3)

    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    log = LOG_PATH.open("w", encoding="utf-8")
    # Windows: the selector loop survives client disconnects (an escaping
    # WinError 64 kills the Proactor accept loop and the whole server); see
    # e2e/dev_server.py. POSIX keeps plain uvicorn.
    if os.name == "nt":
        argv = [sys.executable, str(ROOT / "e2e" / "dev_server.py"), "--port", str(port)]
    else:
        argv = [sys.executable, "-m", "uvicorn", "backend.app.main:app",
                "--host", "127.0.0.1", "--port", str(port)]
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        argv,
        cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    PID_PATH.write_text(str(proc.pid))
    if not _wait_health(port):
        print("API failed to become healthy; last log lines:", file=sys.stderr)
        print(LOG_PATH.read_text(encoding="utf-8", errors="replace")[-3000:], file=sys.stderr)
        return 1
    print(f"API healthy on http://127.0.0.1:{port} (pid {proc.pid})")
    worker_pid = start_worker()
    print(f"ingestion worker started (pid {worker_pid}); log: {WORKER_LOG_PATH.name}")
    return 0


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop"])
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.action == "stop":
        stop(args.port)
        print(f"stopped listeners on port {args.port}")
        return 0
    return start(args.port)


if __name__ == "__main__":
    raise SystemExit(main())
