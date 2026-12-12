"""Dependency-free load test for ``/v1/route`` (Phase 6.4).

Why not k6/locust: both are fine tools, but neither is installed in this
environment and a Python script using the standard library plus ``httpx`` runs
identically on a laptop, in CI and on the staging VM. The report shape matches what
k6 would produce (p50/p95/p99, error rate, throughput), so swapping later is easy.

What it does:
    1. signs up one tenant, upgrades it to ``enterprise`` (unlimited) through the
       fake billing provider, and ingests one document;
    2. runs ``--users`` concurrent workers for ``--duration`` seconds, each doing
       ``POST /v1/route`` in a loop against that document;
    3. reports latency percentiles, throughput, error rate and the HTTP status mix.

Usage:
    python scripts/load_test.py --users 50 --duration 20
    python scripts/load_test.py --users 200 --duration 60 --base-url http://staging

A staging run against real providers is a HANDOFF item (needs keys + an
environment); the script itself is provider-agnostic.
"""

from __future__ import annotations

import argparse
import json
import secrets
import statistics
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

DEFAULT_PDF = Path("e2e/fixtures/employee_handbook.pdf")
QUERIES = [
    "What is the expense reimbursement policy?",
    "How does the information security section define data protection?",
    "What are the remote work rules?",
    "Which section covers leave and working hours?",
    "What does the handbook say about procurement?",
]


@dataclass
class Stats:
    """Thread-safe-enough result collector (appends only)."""

    latencies: list[float] = field(default_factory=list)
    statuses: dict[int, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def record(self, status: int, elapsed_ms: float) -> None:
        """Record one request outcome."""
        self.latencies.append(elapsed_ms)
        self.statuses[status] = self.statuses.get(status, 0) + 1


def _percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _provision(client: httpx.Client) -> tuple[str, str]:
    """Create a tenant, upgrade it and ingest the fixture document.

    Args:
        client: HTTP client pointed at the API.

    Returns:
        ``(api_key, document_id)``.
    """
    stamp = secrets.token_hex(4)
    email = f"load-{stamp}@example.com"
    password = f"load-{stamp}-long-password"
    signup = client.post(
        "/v1/auth/signup",
        json={"email": email, "password": password, "organization_name": f"Load {stamp}"},
    ).json()
    token = signup.get("verification_token")
    if token:
        client.post("/v1/auth/verify-email", json={"token": token})
    login = client.post("/v1/auth/login", json={"email": email, "password": password}).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    api_key = client.post("/v1/api-keys", json={"name": "load"}, headers=headers).json()["api_key"]
    client.post(
        "/v1/billing/dev/simulate",
        json={
            "tenant_id": signup["tenant_id"],
            "event_type": "subscription.activated",
            "plan_id": "enterprise",
        },
        headers=headers,
    )
    with DEFAULT_PDF.open("rb") as handle:
        upload = client.post(
            "/v1/documents",
            headers={"X-API-Key": api_key},
            files={"file": (DEFAULT_PDF.name, handle.read(), "application/pdf")},
        )
    upload.raise_for_status()
    return api_key, upload.json()["doc_id"]


def _worker(
    base_url: str,
    api_key: str,
    document_id: str,
    deadline: float,
    stats: Stats,
    index: int,
) -> None:
    """Hammer ``/v1/route`` until the deadline."""
    headers = {"X-API-Key": api_key}
    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        counter = 0
        while time.perf_counter() < deadline:
            query = QUERIES[(index + counter) % len(QUERIES)]
            started = time.perf_counter()
            try:
                response = client.post(
                    "/v1/route", headers=headers, json={"document_id": document_id, "query": query}
                )
                elapsed = (time.perf_counter() - started) * 1000
                stats.record(response.status_code, elapsed)
            except Exception as exc:  # noqa: BLE001 - counted as an error
                stats.record(0, (time.perf_counter() - started) * 1000)
                stats.errors.append(f"{type(exc).__name__}: {exc}")
            counter += 1


def run(base_url: str, users: int, duration: float) -> dict[str, object]:
    """Run the load test.

    Args:
        base_url: API root.
        users: Concurrent workers.
        duration: Seconds to run.

    Returns:
        A report dict (also printed).
    """
    with httpx.Client(base_url=base_url, timeout=120.0) as client:
        api_key, document_id = _provision(client)
        # Warm the TOC cache so the measurement is steady-state.
        for _ in range(5):
            client.post(
                "/v1/route",
                headers={"X-API-Key": api_key},
                json={"document_id": document_id, "query": QUERIES[0]},
            )

    stats = Stats()
    deadline = time.perf_counter() + duration
    threads = [
        threading.Thread(
            target=_worker, args=(base_url, api_key, document_id, deadline, stats, index)
        )
        for index in range(users)
    ]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    wall = time.perf_counter() - started

    total = len(stats.latencies)
    failures = sum(count for status, count in stats.statuses.items() if status != 200)
    report = {
        "users": users,
        "duration_s": round(wall, 2),
        "requests": total,
        "throughput_rps": round(total / wall, 1) if wall else 0.0,
        "error_rate": round(failures / total, 4) if total else 0.0,
        "status_mix": dict(sorted(stats.statuses.items())),
        "p50_ms": round(_percentile(stats.latencies, 0.50), 1),
        "p95_ms": round(_percentile(stats.latencies, 0.95), 1),
        "p99_ms": round(_percentile(stats.latencies, 0.99), 1),
        "mean_ms": round(statistics.fmean(stats.latencies), 1) if stats.latencies else 0.0,
        "sample_errors": stats.errors[:3],
    }
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        0 when the run completed (error rate is reported, not enforced).
    """
    parser = argparse.ArgumentParser(description="Load test /v1/route")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--users", type=int, default=10)
    parser.add_argument("--duration", type=float, default=15.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = run(args.base_url, args.users, args.duration)
    print(json.dumps(report, indent=2))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
