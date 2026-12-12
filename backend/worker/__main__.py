"""``python -m backend.worker`` — poll the job queue until interrupted."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys


def main(argv: list[str] | None = None) -> int:
    """Run the worker loop.

    Args:
        argv: Argument vector.

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser(description="RAG refinement ingestion worker")
    parser.add_argument(
        "--poll",
        type=float,
        default=float(os.environ.get("WORKER_POLL_SECONDS", "2")),
    )
    parser.add_argument(
        "--drain",
        action="store_true",
        help="process the current queue then exit (used by `make smoke` and CI)",
    )
    parser.add_argument("--log-level", default=os.environ.get("LOG_LEVEL", "INFO"))
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    from backend.app.jobs.worker import Worker, run_forever

    worker = Worker(poll_interval=args.poll)

    def _stop(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    for signal_name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, signal_name):
            signal.signal(getattr(signal, signal_name), _stop)

    try:
        processed = asyncio.run(run_forever(worker, idle_exit_after=1 if args.drain else None))
    except KeyboardInterrupt:
        return 0
    if args.drain:
        print(f"drained {processed} job(s)")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
