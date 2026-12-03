"""CLI — back up the tables only we can rebuild, and restore them (#201).

    python -m src.cli.dbbackup run                     # Neon -> s3://<bucket>/backups/db/
    python -m src.cli.dbbackup run --dry-run           # what would be read, and its size
    python -m src.cli.dbbackup status                  # what the backup holds
    python -m src.cli.dbbackup restore --to URL        # backup -> an empty database
    python -m src.cli.dbbackup restore --to URL --at 2026-12-01T00:00:00+00:00

``--dir PATH`` uses a local directory instead of S3 (a laptop copy, or a
test). ``--tables a,b`` limits any command to those tables; the default set
and why is in src.state.snapshot.SPECS.

``run`` reads incrementally (src.state.backup): the first run of a table reads
it whole, later runs read hashes plus changed rows. It checks Neon's monthly
transfer first (src.state.neon_budget) and stops near the cap; a read larger
than ``--max-mb`` (a first full copy, or a mass update) is refused before it
starts.

``restore`` writes only to the database given with ``--to``; the schema must
be there (``DATABASE_URL=<target> alembic upgrade head``). A Neon URL is
refused unless ``--allow-neon``. Afterwards run ``python -m src.cli.reembed``
against it: JD embeddings are not backed up (recomputed locally).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

import structlog

log = structlog.get_logger(__name__)


def _configure_logging() -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stderr, level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    )


def _store(args):
    from src.state.backup import DirStore, S3Store

    return DirStore(args.dir) if args.dir else S3Store()


def _tables(args):
    from src.state.snapshot import resolve_all

    names = [n.strip() for n in args.tables.split(",") if n.strip()] if args.tables else None
    return resolve_all(names)


def cmd_run(args) -> int:
    from src.config import settings
    from src.state import egress, neon_budget
    from src.state.backup import backup_table
    from src.state.snapshot import PgSide, TooBig

    verdict, usage = neon_budget.check(settings, log=log)
    if verdict == neon_budget.STOP:
        log.info("db_backup_skipped", reason="neon_budget")
        return 0
    from src.state.db import engine

    store, failed = _store(args), False
    now = datetime.now(timezone.utc)   # one time for every table's file: --at sees one run
    max_bytes = int(args.max_mb * 1e6) if args.max_mb else None
    try:
        # One snapshot for every table: a restored child row (applied) never
        # lacks the all_jobs row it references.
        with engine.connect() as conn, conn.begin():
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            source = PgSide(conn)
            for t in _tables(args):
                try:
                    r = backup_table(t, source, store, now=now, dry_run=args.dry_run, max_bytes=max_bytes)
                except TooBig as exc:
                    log.error("db_backup_too_big", table=t.name, error=str(exc))
                    print(str(exc), file=sys.stderr)
                    failed = True
                    continue
                log.info("db_backup_table", **vars(r))
                est = "" if r.estimate_bytes is None else f", ~{r.estimate_bytes / 1e6:.1f} MB to read"
                print(f"{r.table}: {r.kind or 'unchanged'} +{r.upserts} -{r.deletes} "
                      f"(buckets {r.buckets_changed}/{r.buckets_total}{est})"
                      + (", compacted" if r.compacted else ""))
    finally:
        egress.report(log)
        neon_budget.log_run_transfer(usage, log=log)
    return 1 if failed else 0


def cmd_status(args) -> int:
    from src.state.backup import load_manifest

    store = _store(args)
    for t in _tables(args):
        m = load_manifest(store, t.name)
        if m is None:
            print(f"{t.name}: no backup")
            continue
        f = m.files
        size = sum(x["bytes"] for x in f)
        print(f"{t.name}: {len(m.rows)} rows; chain of {len(f)} files ({size / 1e6:.1f} MB), "
              f"{f[0]['at'][:16]} .. {f[-1]['at'][:16]}; {len(m.chains)} chains kept")
    return 0


def cmd_restore(args) -> int:
    from sqlalchemy import create_engine

    from src.state.backup import restore
    from src.state.neon_budget import is_neon
    from src.state.snapshot import PgSide, database_url

    if is_neon(args.to) and not args.allow_neon:
        print("refusing to restore into Neon without --allow-neon", file=sys.stderr)
        return 2
    at = datetime.fromisoformat(args.at) if args.at else None
    if at is not None and at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    eng = create_engine(database_url(args.to))
    with eng.connect() as conn, conn.begin():
        done = restore(_tables(args), _store(args), PgSide(conn), at=at, replace=args.replace)
    print(f"restored {sum(done.values())} rows in {len(done)} tables; "
          f"now run: DATABASE_URL=<target> python -m src.cli.reembed (JD embeddings are not backed up)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="src.cli.dbbackup")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--dir", help="a local directory instead of S3")
        sp.add_argument("--tables", help="comma-separated tables (default: every backed-up table)")

    r = sub.add_parser("run", help="back up Neon's tables (incremental)")
    common(r)
    r.add_argument("--dry-run", action="store_true", help="read hashes and size the change; write nothing")
    r.add_argument("--max-mb", type=float, default=float(os.environ.get("DB_BACKUP_MAX_MB", 250)),
                   help="refuse to read more than this from Neon for one table (default 250)")
    s = sub.add_parser("status", help="what the backup holds")
    common(s)
    x = sub.add_parser("restore", help="load the backup into a database")
    common(x)
    x.add_argument("--to", required=True, help="target DATABASE_URL (schema already migrated)")
    x.add_argument("--at", help="ISO time: restore the tables as they were then")
    x.add_argument("--replace", action="store_true", help="delete the target tables' rows first")
    x.add_argument("--allow-neon", action="store_true", help="allow a Neon target")
    args = p.parse_args(argv)

    _configure_logging()
    return {"run": cmd_run, "status": cmd_status, "restore": cmd_restore}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
