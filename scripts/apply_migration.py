"""Apply one SQL migration file to the sync database (used by compose and CI).

Exists so the container does not need ``psql`` installed: it reads the file and
executes it through SQLAlchemy. Each migration is wrapped in its own transaction and
the script is idempotent because every statement uses ``IF [NOT] EXISTS`` guards.

Usage:
    python -m scripts.apply_migration migrations/010_tenancy_identity_metering.sql
    python -m scripts.apply_migration --all
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text


def _engine_url() -> str:
    """Return the synchronous database URL, defaulting to local SQLite."""
    return (
        os.environ.get("DATABASE_SYNC_URL")
        or os.environ.get("DATABASE_URL")
        or "sqlite:///./.local/rag.db"
    )


def apply_file(path: Path) -> None:
    """Execute one migration file.

    Args:
        path: The `.sql` file to apply.
    """
    url = _engine_url()
    engine = create_engine(url, future=True)
    sql = path.read_text(encoding="utf-8")
    with engine.begin() as connection:
        # ``BEGIN``/``COMMIT`` inside the file would nest; strip them so SQLAlchemy
        # owns the transaction boundary.
        cleaned = "\n".join(
            line
            for line in sql.splitlines()
            if line.strip().upper() not in {"BEGIN;", "COMMIT;"}
        )
        for statement in [chunk.strip() for chunk in cleaned.split(";") if chunk.strip()]:
            try:
                connection.execute(text(statement))
            except Exception as exc:  # noqa: BLE001 - reported with the statement
                print(f"FAILED in {path.name}: {exc}\n{statement[:300]}", file=sys.stderr)
                raise
    engine.dispose()
    print(f"applied {path}")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser(description="Apply SQL migrations")
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--all", action="store_true", help="apply every forward migration")
    args = parser.parse_args(argv)
    targets = args.files
    if args.all:
        targets = sorted(
            path
            for path in Path("migrations").glob("*.sql")
            if not path.name.endswith(".down.sql")
        )
    if not targets:
        parser.error("give at least one file or --all")
    for path in targets:
        apply_file(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
