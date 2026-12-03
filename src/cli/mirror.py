"""CLI — keep a local Postgres copy of Neon up to date (#201).

    python -m src.cli.mirror pull              # Neon -> $MIRROR_DATABASE_URL, changed rows only
    python -m src.cli.mirror pull --dry-run    # what would be read, and its size
    python -m src.cli.mirror pull --tables all_jobs
    python -m src.cli.mirror pull --prune      # also drop rows Neon no longer has

Set ``MIRROR_DATABASE_URL`` (in .env) to a local database that is not the one
``DATABASE_URL`` points at, migrated to the same head::

    DATABASE_URL=$MIRROR_DATABASE_URL alembic upgrade head

Seed it from the S3 backup so the first pull reads only hashes from Neon::

    python -m src.cli.dbbackup restore --to "$MIRROR_DATABASE_URL"

Neon's transfer guard (src.state.neon_budget) runs first; a read larger than
``--max-mb`` is refused before it starts. ``--tables ats_postings`` also
copies the postings table (not in the default set: ~55 MB once, then its new
and closed postings).
"""

from __future__ import annotations

import argparse
import os
import sys

import structlog

log = structlog.get_logger(__name__)


def _alembic_head(conn) -> str | None:
    try:
        return conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
    except Exception:  # noqa: BLE001
        return None


def cmd_pull(args) -> int:
    from sqlalchemy import create_engine

    from src.config import settings
    from src.state import egress, neon_budget
    from src.state.mirror import pull
    from src.state.snapshot import DEFAULT_TABLES, OPTIONAL, PgSide, TooBig, database_url, resolve_all, same_database

    target = os.environ.get("MIRROR_DATABASE_URL", "").strip()
    if not target:
        print("MIRROR_DATABASE_URL is not set (a local Postgres; see this module's docstring)", file=sys.stderr)
        return 2
    if neon_budget.is_neon(target) or same_database(target, os.environ.get("DATABASE_URL", "")):
        print("MIRROR_DATABASE_URL must be a local database other than DATABASE_URL", file=sys.stderr)
        return 2

    verdict, usage = neon_budget.check(settings, log=log)
    if verdict == neon_budget.STOP:
        log.info("mirror_skipped", reason="neon_budget")
        return 0
    from src.state.db import engine

    names = [n.strip() for n in args.tables.split(",") if n.strip()] if args.tables else None
    if names and "all" in names:
        names = [*DEFAULT_TABLES, *OPTIONAL]
    tables = resolve_all(names)
    local_engine = create_engine(database_url(target))
    max_bytes = int(args.max_mb * 1e6) if args.max_mb else None
    try:
        with engine.connect() as src_conn, src_conn.begin(), local_engine.connect() as dst_conn:
            # One snapshot for every table, so a child row never arrives
            # without the parent it references.
            src_conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            a, b = _alembic_head(src_conn), _alembic_head(dst_conn)
            if a != b:
                print(f"schema differs: Neon at {a}, mirror at {b}; run "
                      f"DATABASE_URL=$MIRROR_DATABASE_URL alembic upgrade head", file=sys.stderr)
                return 2
            dst_conn.commit()   # end the check's implicit transaction
            trans = dst_conn.begin()
            try:
                done = pull(tables, PgSide(src_conn), PgSide(dst_conn), prune=args.prune,
                            dry_run=args.dry_run, max_bytes=max_bytes)
            except TooBig as exc:
                trans.rollback()
                print(str(exc), file=sys.stderr)
                return 1
            except Exception:
                trans.rollback()
                raise
            if args.dry_run:
                trans.rollback()
            else:
                trans.commit()
    finally:
        egress.report(log)
        neon_budget.log_run_transfer(usage, log=log)
    for p in done:
        log.info("mirror_table", **vars(p))
        est = "" if p.estimate_bytes is None else f", ~{p.estimate_bytes / 1e6:.1f} MB to read"
        extra = f", {p.local_only} only in the mirror" + (" (deleted)" if p.deleted else "") if p.local_only else ""
        print(f"{p.table}: {'would read' if args.dry_run else 'pulled'} {p.upserts} rows "
              f"(buckets {p.buckets_changed}/{p.buckets_total}{est}){extra}")
    return 0


def main(argv: list[str] | None = None) -> int:
    from src.cli.dbbackup import _configure_logging

    p = argparse.ArgumentParser(prog="src.cli.mirror")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("pull", help="copy what changed on Neon into the mirror")
    r.add_argument("--tables", help="comma-separated tables, or 'all' for the backup set plus ats_postings (default: the backup set)")
    r.add_argument("--prune", action="store_true", help="delete mirror rows Neon no longer has")
    r.add_argument("--dry-run", action="store_true", help="read hashes and size the change; write nothing")
    r.add_argument("--max-mb", type=float, default=float(os.environ.get("MIRROR_MAX_MB", 250)),
                   help="refuse to read more than this from Neon for one table (default 250)")
    args = p.parse_args(argv)
    _configure_logging()
    return {"pull": cmd_pull}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
