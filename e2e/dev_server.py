"""Dev-server launcher with a Windows-safe asyncio event loop.

On Windows, uvicorn's default ProactorEventLoop can have its accept loop
kill the whole server when a client aborts a connection during accept
(WinError 64 "The specified network name is no longer available" escaping
``accept_coro`` as "Accept failed on a socket"). Streaming endpoints (SSE)
make this easy to hit: abort an answer stream at the wrong moment and the
API dies mid-test.

The selector event loop does not share that failure mode (accept resets are
handled as ordinary ConnectionResetError), at the cost of subprocess
support, which these dev stacks do not use. Linux deployments keep
uvloop/default asyncio and are unaffected - this launcher exists purely so
local Windows stacks survive client disconnects.

Usage: python e2e/dev_server.py --port 8000
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

# Running as a script makes sys.path[0] this file's dir, not the repo root;
# uvicorn's app import ("backend.app.main:app") needs the repo root on path.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main() -> int:
    """Run the API under uvicorn with the selector loop on Windows."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if sys.platform == "win32" and hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    import uvicorn

    uvicorn.run(
        "backend.app.main:app",
        host="127.0.0.1",
        port=args.port,
        log_level="info",
        # The selector loop cannot spawn subprocesses; a single process is
        # exactly what the local stacks run.
        workers=1,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
