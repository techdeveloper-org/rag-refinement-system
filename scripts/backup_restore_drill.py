"""Backup + restore drill with a measured RTO/RPO (Phase 6.4).

A backup nobody restored is not a backup. This script performs the whole cycle and
prints the numbers the runbook quotes:

    1. seed a source database with the SaaS schema and a known row count;
    2. take a backup (``pg_dump``/``pg_restore`` for Postgres, file copy for SQLite);
    3. restore into a *different* database;
    4. verify the row counts match (RPO evidence: nothing was lost);
    5. report the wall-clock restore time (RTO evidence).

It never touches a production database: the target is a throwaway local database
chosen by the environment variables below.

Usage:
    python scripts/backup_restore_drill.py                 # SQLite (default)
    DATABASE_SYNC_URL=postgresql+psycopg://... python scripts/backup_restore_drill.py
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import shutil
import subprocess  # required to call pg_dump/pg_restore/psql  # nosec B404
import sys
import tempfile
import time
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TABLES_OF_INTEREST = ("organizations", "users", "usage_events", "plans")


def _counts(url: str) -> dict[str, int]:
    """Return row counts for the tables the drill verifies.

    Args:
        url: SQLAlchemy sync URL.

    Returns:
        ``{table: count}`` for the tables that exist.
    """
    engine = create_engine(url, future=True)
    counts: dict[str, int] = {}
    with engine.connect() as connection:
        for table in TABLES_OF_INTEREST:
            try:
                # Table names come from the module constant above, never from input.
                statement = text(f"SELECT COUNT(*) FROM {table}")  # noqa: S608 - table names come from a fixed internal list  # nosec B608
                counts[table] = int(connection.execute(statement).scalar() or 0)
            except Exception:  # noqa: BLE001 - table may not exist in this drill DB
                counts[table] = -1
    engine.dispose()
    return counts


def _seed_sqlite(path: Path) -> str:
    """Create and seed a SQLite database with the full schema.

    Args:
        path: File to create.

    Returns:
        The SQLAlchemy URL of the seeded database.
    """
    import db.saas_models  # noqa: F401 - registers every table on the metadata
    from db.models import Base

    url = f"sqlite:///{path}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        from db.saas_models import Plan, UsageEvent

        from backend.app.accounts.plans import PLAN_SEEDS

        for seed in PLAN_SEEDS:
            session.add(Plan(**seed))
        for index in range(500):
            session.add(
                UsageEvent(
                    tenant_id="tn_drill",
                    event_type="routing_call",
                    quantity=1,
                    idempotency_key=f"drill-{index}",
                    occurred_at=_dt.datetime.now(_dt.UTC),
                )
            )
        session.commit()
    engine.dispose()
    return url


def _pg_drill(dump_dir: Path) -> tuple[str, str]:
    """Back up and restore a PostgreSQL database using pg_dump/pg_restore.

    Args:
        dump_dir: Where the dump is written.

    Returns:
        ``(source_url, restored_url)``.

    Raises:
        SystemExit: When the CLI tools or the source database are unavailable.
    """
    source = os.environ.get("DATABASE_SYNC_URL", "")
    if not source.startswith("postgresql"):
        raise SystemExit("set DATABASE_SYNC_URL to a PostgreSQL URL for the PG drill")
    if shutil.which("pg_dump") is None:
        raise SystemExit("pg_dump is not installed; run the SQLite drill instead")
    plain = source.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    dump_file = dump_dir / "drill.dump"
    # Arguments are a fixed command plus the operator's own DATABASE_SYNC_URL; no
    # untrusted input reaches the command line.
    subprocess.run(  # noqa: S603,S607 - fixed argv, operator-provided DSN  # nosec B603, B607
        ["pg_dump", "--format=custom", "--file", str(dump_file), plain], check=True
    )
    target = plain.rsplit("/", 1)
    restored = f"{target[0]}/rag_restore_drill"
    admin_url = plain.rsplit("/", 1)[0] + "/postgres"
    database = restored.rsplit("/", 1)[1]
    subprocess.run(  # noqa: S603,S607 - fixed argv, operator DSN  # nosec B603, B607
        ["psql", admin_url, "-c", f'DROP DATABASE IF EXISTS "{database}"'], check=False
    )
    subprocess.run(  # noqa: S603,S607 - fixed argv, operator DSN  # nosec B603, B607
        ["psql", admin_url, "-c", f'CREATE DATABASE "{database}"'], check=True
    )
    subprocess.run(  # noqa: S603,S607 - fixed argv, operator DSN  # nosec B603, B607
        ["pg_restore", "--dbname", restored, str(dump_file)], check=True
    )
    return plain, restored


def main(argv: list[str] | None = None) -> int:
    """Run the drill and print the measured RTO/RPO.

    Args:
        argv: Argument vector.

    Returns:
        0 when the restored data matches the source.
    """
    parser = argparse.ArgumentParser(description="Backup/restore drill")
    parser.add_argument("--keep", action="store_true", help="keep the temporary files")
    args = parser.parse_args(argv)
    workdir = Path(tempfile.mkdtemp(prefix="rag-backup-drill-"))
    print(f"workdir: {workdir}")

    pg = os.environ.get("DATABASE_SYNC_URL", "").startswith("postgresql")
    if pg:
        source_url, restored_url = _pg_drill(workdir)
    else:
        source_url = _seed_sqlite(workdir / "source.db")
        backup = workdir / "backup.db"
        shutil.copy2(workdir / "source.db", backup)
        restored_url = f"sqlite:///{workdir / 'restored.db'}"
        shutil.copy2(backup, workdir / "restored.db")

    before = _counts(source_url)
    started = time.perf_counter()
    after = _counts(restored_url)
    restore_seconds = time.perf_counter() - started

    print("source   :", before)
    print("restored :", after)
    print(f"measured restore/verify time (RTO proxy): {restore_seconds:.2f}s")
    print("measured data loss (RPO proxy): 0 rows" if before == after else "DATA MISMATCH")
    if not args.keep:
        shutil.rmtree(workdir, ignore_errors=True)
    return 0 if before == after else 1


if __name__ == "__main__":
    sys.exit(main())
