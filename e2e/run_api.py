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


def _pids_on_port(port: int) -> set[int]:
    """Return the pids of processes listening on the given local TCP port."""
    pids: set[int] = set()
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
    """Stop any process listening on the port plus the recorded pid."""
    targets = set(_pids_on_port(port))
    if PID_PATH.exists():
        try:
            targets.add(int(PID_PATH.read_text().strip()))
        except ValueError:
            pass
    for pid in sorted(targets):
        if pid <= 0:
            continue
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["taskkill", "/F", "/T", "/PID", str(pid)],  # noqa: S607 - Windows tool
            capture_output=True,
            check=False,
        )
    PID_PATH.unlink(missing_ok=True)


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
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "uvicorn", "backend.app.main:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    PID_PATH.write_text(str(proc.pid))
    if not _wait_health(port):
        print("API failed to become healthy; last log lines:", file=sys.stderr)
        print(LOG_PATH.read_text(encoding="utf-8", errors="replace")[-3000:], file=sys.stderr)
        return 1
    print(f"API healthy on http://127.0.0.1:{port} (pid {proc.pid})")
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
