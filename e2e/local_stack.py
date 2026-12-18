"""Zero-dependency local stack launcher (no Docker, no provider credentials).

Runs the API against SQLite (structure store) and embedded Qdrant (vector store)
with the deterministic offline LLM/embedding providers. This is the mode used for
local development, CI, and the end-to-end verification harness when no Docker
daemon or API keys are available.

What it does:
    1. points DATABASE_URL / DATABASE_SYNC_URL at a SQLite file
    2. points QDRANT_LOCAL_PATH at a local directory (in-process Qdrant)
    3. selects LLM_PROVIDER=offline and EMBEDDING_PROVIDER=offline
    4. creates the structure-store schema (documents/sections/erasure_outbox)
    5. bootstraps the Qdrant collection
    6. starts uvicorn and waits for /health

Usage:
    python e2e/local_stack.py start [--port 8000] [--data-dir e2e/.local]
    python e2e/local_stack.py stop  [--port 8000]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def configure_env(data_dir: Path) -> dict[str, str]:
    """Return the environment for a local, zero-dependency stack.

    Args:
        data_dir: Directory holding the SQLite file and embedded Qdrant storage.

    Returns:
        A dict of environment variables to apply for the local stack.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    sqlite_path = (data_dir / "rag.db").as_posix()
    return {
        "RAG_SETTINGS_ENV_FILE": "",  # ignore the developer's .env entirely
        "DATABASE_URL": f"sqlite+aiosqlite:///{sqlite_path}",
        "DATABASE_SYNC_URL": f"sqlite:///{sqlite_path}",
        "QDRANT_LOCAL_PATH": (data_dir / "qdrant").as_posix(),
        "LLM_PROVIDER": "offline",
        "EMBEDDING_PROVIDER": "offline",
        # Pin the Q&A generator too: with the default "auto" a GEMINI_API_KEY
        # inherited from the operator's shell would silently switch the
        # self-study dataset to the hosted generator (and, on an exhausted
        # free-tier key, silently produce zero pairs). The local stack must be
        # deterministic without credentials.
        "QA_GENERATOR_PROVIDER": "offline",
        "JWT_SECRET": "local-dev-only-jwt-secret-0123456789abcdef0123456789",
        "JWT_ISSUER": "https://issuer.local-stack.example",
        "JWT_AUDIENCE": "rag-refinement-api",
        "API_KEY_SALT": "local-dev-only-api-key-salt-0123456789abcdef0123",
        # Vite dev (5173) plus `vite preview` (4173) so the built SPA can be
        # exercised against this stack without editing configuration.
        "CORS_ALLOWED_ORIGINS": (
            '["http://localhost:5173","http://127.0.0.1:5173",'
            '"http://localhost:4173","http://127.0.0.1:4173"]'
        ),
        "RATE_LIMIT_DEFAULT_PER_MINUTE": "1000",
        "RATE_LIMIT_SENSITIVE_PER_MINUTE": "1000",
    }


def prepare_store(data_dir: Path) -> None:
    """Create the SQLite schema and bootstrap the embedded Qdrant collection."""
    import db.saas_models  # noqa: F401 - registers the SaaS tables (migration 010)
    from db.models import Base
    from db.qdrant_bootstrap import bootstrap_collection, get_client
    from sqlalchemy import create_engine, inspect, text

    sqlite_path = (data_dir / "rag.db").as_posix()
    engine = create_engine(f"sqlite:///{sqlite_path}")
    Base.metadata.create_all(engine)
    # create_all only adds MISSING TABLES, never columns to existing ones -
    # model changes like the quiz attempt score (migration 009) would leave a
    # persistent local database out of sync. Sync columns idempotently.
    inspector = inspect(engine)
    if inspector.has_table("quiz_sessions"):
        existing = {col["name"] for col in inspector.get_columns("quiz_sessions")}
        for column in ("score",):
            if column not in existing:
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE quiz_sessions ADD COLUMN {column} INTEGER"))
                print(f"sqlite schema sync: quiz_sessions.{column} added")
    engine.dispose()

    # The plan catalogue is seeded by migration 010 on PostgreSQL; the SQLite dev
    # stack never runs migrations, so seed the identical rows here.
    from backend.app.accounts.plans import seed_plans
    from backend.app.accounts.store import AccountsStore

    seeded = seed_plans(AccountsStore(engine))
    print(f"plan catalogue seeded ({seeded} plans)")

    client = get_client(path=(data_dir / "qdrant").as_posix())
    try:
        result = bootstrap_collection(client)
        state = "created" if result.created else "already existed"
        print(f"Qdrant (embedded) collection {state}; indexes: {result.indexed_fields}")
    finally:
        client.close()


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop"])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", default=str(HERE / ".local"))
    parser.add_argument(
        "--fresh",
        action="store_true",
        default=False,
        help="wipe the local data directory before starting (reproducible runs). "
        "Default false: a plain stop/start cycle PERSISTS documents, vectors and "
        "the generated Q&A dataset, which is what the durability checks assert.",
    )
    parser.add_argument(
        "--no-fresh",
        dest="fresh",
        action="store_false",
        help="keep the existing data directory (persist documents across restarts)",
    )
    args = parser.parse_args()

    import run_api

    data_dir = Path(args.data_dir).resolve()
    if args.action == "stop":
        run_api.stop(args.port)
        print(f"stopped listeners on port {args.port}")
        return 0

    # Stop any previous instance first: embedded Qdrant holds an exclusive lock on
    # the storage folder, so the data directory cannot be wiped (or reopened) while
    # an old server still holds it.
    run_api.stop(args.port)

    if args.fresh and data_dir.exists():
        import shutil

        shutil.rmtree(data_dir, ignore_errors=True)

    env = configure_env(data_dir)
    os.environ.update(env)
    # Persist the exact configuration so the E2E harness and token minter resolve
    # the same SQLite/Qdrant/secret values the server was started with.
    (data_dir / "stack.json").write_text(json.dumps(env, indent=2), encoding="utf-8")
    # run_api inherits os.environ when it spawns the server process.
    prepare_store(data_dir)
    print(f"local stack data dir: {data_dir}")
    return run_api.start(args.port)


if __name__ == "__main__":
    raise SystemExit(main())
