"""CLI — keep a local Postgres copy of Neon up to date, and replay to Neon
what the laptop wrote to it while Neon was unreachable (#201).

    python -m src.cli.mirror pull              # Neon -> $MIRROR_DATABASE_URL, changed rows only
    python -m src.cli.mirror pull --dry-run    # what would be read, and its size
    python -m src.cli.mirror pull --tables all_jobs
    python -m src.cli.mirror pull --prune      # also drop rows Neon no longer has
    python -m src.cli.mirror push [--dry-run]  # degraded-mode writes -> Neon (src.state.outbox)
    python -m src.cli.mirror sync              # push if needed, then pull; one line; never fails loudly
    python -m src.cli.mirror conflicts         # rows where Neon's newer change was kept

Set ``MIRROR_DATABASE_URL`` (in .env) to a local database that is not the one
``DATABASE_URL`` points at, migrated to the same head::

    DATABASE_URL=$MIRROR_DATABASE_URL alembic upgrade head

Seed it from the S3 backup so the first pull reads only hashes from Neon::

    python -m src.cli.dbbackup restore --to "$MIRROR_DATABASE_URL"

Neon's transfer guard (src.state.neon_budget) runs first; a read larger than
``--max-mb`` is refused before it starts. ``--tables ats_postings`` also
copies the postings table (not in the default set: ~55 MB once, then its new
and closed postings).

``pull`` refuses while the mirror holds writes not yet pushed to Neon: it
would overwrite them. ``sync`` (run every few hours by scripts/mirror-refresh.sh)
pushes them first when ``database.fallback.auto_push`` is on.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

import structlog
from dotenv import load_dotenv

# MIRROR_DATABASE_URL lives in .env; _target() reads it before anything else
# has loaded .env (2026-12-03: every sync was skipped as "not set").
load_dotenv()

log = structlog.get_logger(__name__)

#: `sync` exit codes: 0 done or skipped, 3 = writes still waiting for Neon (retry sooner).
PENDING = 3


class Skip(Exception):
    """Nothing to do now, for a reason worth one line."""


def _alembic_head(conn) -> str | None:
    try:
        return conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
    except Exception:  # noqa: BLE001
        return None


def _target() -> str:
    from src.state import neon_budget
    from src.state.snapshot import same_database

    target = os.environ.get("MIRROR_DATABASE_URL", "").strip()
    if not target:
        raise Skip("MIRROR_DATABASE_URL is not set (a local Postgres; see src/cli/mirror.py)")
    if neon_budget.is_neon(target) or same_database(target, os.environ.get("DATABASE_URL", "")):
        raise ValueError("MIRROR_DATABASE_URL must be a local database other than DATABASE_URL")
    return target


def _local_engine(target: str):
    from sqlalchemy import create_engine

    from src.state.snapshot import database_url

    return create_engine(database_url(target), connect_args={"connect_timeout": 5})


def _fallback_cfg() -> dict:
    from src.state.db import _db_cfg

    return dict(_db_cfg.get("fallback") or {})


def _tables(spec: str | None):
    from src.state.snapshot import DEFAULT_TABLES, OPTIONAL, resolve_all

    names = [n.strip() for n in spec.split(",") if n.strip()] if spec else None
    if names and "all" in names:
        names = [*DEFAULT_TABLES, *OPTIONAL]
    return resolve_all(names)


def do_pull(neon_engine, local_engine, tables, *, prune=False, dry_run=False, max_bytes=None):
    """Pull; raises Skip when the mirror can't take it now."""
    from src.state import outbox
    from src.state.mirror import pull
    from src.state.snapshot import PgSide

    with neon_engine.connect() as src_conn, src_conn.begin(), local_engine.connect() as dst_conn:
        # One snapshot for every table, so a child row never arrives
        # without the parent it references.
        src_conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        a, b = _alembic_head(src_conn), _alembic_head(dst_conn)
        if a != b:
            raise Skip(f"schema differs: Neon at {a}, mirror at {b}; run "
                       f"DATABASE_URL=$MIRROR_DATABASE_URL alembic upgrade head")
        left = outbox.pending(dst_conn)
        if left:
            raise Skip(f"the mirror holds {left} writes not yet on Neon; run `python -m src.cli.mirror push` first")
        dst_conn.commit()   # end the checks' implicit transaction
        trans = dst_conn.begin()
        try:
            done = pull(tables, PgSide(src_conn), PgSide(dst_conn), prune=prune,
                        dry_run=dry_run, max_bytes=max_bytes)
            if not dry_run:
                outbox.bump_sequences(dst_conn)
        except Exception:
            trans.rollback()
            raise
        if dry_run:
            trans.rollback()
        else:
            trans.commit()
    return done


def do_push(neon_engine, local_engine, *, dry_run=False, max_rows=None):
    from src.state import outbox

    with local_engine.connect() as lc:
        left = outbox.pending(lc)
    if not left:
        return None, 0
    if max_rows is not None and left > max_rows:
        raise Skip(f"{left} writes waiting, more than the {max_rows} allowed in one push; "
                   f"run `python -m src.cli.mirror push --max-rows {left}`")
    with neon_engine.connect() as rc, local_engine.connect() as lc:
        rt, lt = rc.begin(), lc.begin()
        try:
            res = outbox.push(lc, rc, log=log)
        except Exception:
            rt.rollback()
            lt.rollback()
            raise
        if dry_run:
            rt.rollback()
            lt.rollback()
        else:
            rt.commit()      # Neon first: if the mirror's commit fails, the push runs again (idempotent)
            lt.commit()
    with local_engine.connect() as lc:
        return res, (left if dry_run else outbox.pending(lc))


def _guard():
    """Raise Skip unless Neon may be read now."""
    from src.config import settings
    from src.state import neon_budget

    verdict, usage = neon_budget.check(settings, log=log)
    if verdict == neon_budget.STOP:
        raise Skip("Neon transfer guard says stop")
    return usage


def _report(usage):
    from src.state import egress, neon_budget

    total = egress.report(log)
    neon_budget.log_run_transfer(usage, log=log)
    return total


def cmd_pull(args) -> int:
    from src.state.snapshot import TooBig

    try:
        target = _target()
    except (Skip, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        usage = _guard()
    except Skip as exc:
        log.info("mirror_skipped", reason=str(exc))
        return 0
    from src.state.db import engine

    max_bytes = int(args.max_mb * 1e6) if args.max_mb else None
    try:
        done = do_pull(engine, _local_engine(target), _tables(args.tables), prune=args.prune,
                       dry_run=args.dry_run, max_bytes=max_bytes)
    except (Skip, TooBig) as exc:
        print(str(exc), file=sys.stderr)
        return 2 if isinstance(exc, Skip) else 1
    finally:
        _report(usage)
    for p in done:
        log.info("mirror_table", **vars(p))
        est = "" if p.estimate_bytes is None else f", ~{p.estimate_bytes / 1e6:.1f} MB to read"
        extra = f", {p.local_only} only in the mirror" + (" (deleted)" if p.deleted else "") if p.local_only else ""
        print(f"{p.table}: {'would read' if args.dry_run else 'pulled'} {p.upserts} rows "
              f"(buckets {p.buckets_changed}/{p.buckets_total}{est}){extra}")
    return 0


def cmd_push(args) -> int:
    try:
        target = _target()
        usage = _guard()
    except (Skip, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    from src.state.db import engine

    max_rows = args.max_rows or int(_fallback_cfg().get("push_max_rows", 20000))
    try:
        res, left = do_push(engine, _local_engine(target), dry_run=args.dry_run, max_rows=max_rows)
    except Skip as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        _report(usage)
    if res is None:
        print("nothing to push")
        return 0
    print(f"{'would push' if args.dry_run else 'pushed'}: {res.inserted} inserted, {res.updated} updated, "
          f"{res.deleted} deleted, {res.unchanged} unchanged, {res.conflicts} conflicts (Neon kept; "
          f"see `python -m src.cli.mirror conflicts`); {left} left")
    return 0


def cmd_conflicts(args) -> int:
    from sqlalchemy import text

    from src.state import outbox

    try:
        target = _target()
    except (Skip, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    with _local_engine(target).connect() as c:
        if c.execute(text("SELECT to_regclass(:n)"), {"n": outbox.CONFLICTS}).scalar() is None:
            print("no conflicts recorded")
            return 0
        rows = c.execute(text(f"SELECT at, tbl, k, kind, columns, local, remote FROM {outbox.CONFLICTS} "
                              f"ORDER BY id DESC LIMIT :n"), {"n": args.limit}).all()
    for at, tbl, k, kind, cols, lo, re in rows:
        print(f"{at:%Y-%m-%d %H:%M} {tbl} {k!r}: {kind} {cols or ''}")
        for c in cols or []:
            print(f"    {c}: mirror={(lo or {}).get(c)!r}  neon={(re or {}).get(c)!r}")
    return 0


def cmd_sync(args) -> int:
    """The scheduled refresh: one line, never a traceback for an expected state."""
    from src.state.snapshot import TooBig

    stamp = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
    usage, waiting = None, 0
    try:
        target = _target()
        local = _local_engine(target)
        try:
            with local.connect() as c:
                seeded = c.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM all_jobs)").scalar()
                from src.state import outbox

                waiting = outbox.pending(c)
        except Exception as exc:  # noqa: BLE001
            raise Skip(f"mirror unreachable or not migrated ({type(exc).__name__})") from None
        if not seeded:
            raise Skip("mirror not seeded yet (python -m src.cli.dbbackup restore --to \"$MIRROR_DATABASE_URL\")")
        usage = _guard()
        from src.state.db import engine

        try:
            with engine.connect() as c:
                c.exec_driver_sql("SELECT 1")
        except Exception as exc:  # noqa: BLE001
            raise Skip(f"Neon unreachable ({(str(exc).splitlines() or [''])[0][:120]})") from None
        cfg = _fallback_cfg()
        pushed = ""
        if cfg.get("auto_push", True):
            res, left = do_push(engine, local, max_rows=int(cfg.get("push_max_rows", 20000)))
            if res is not None:
                pushed = (f"pushed {res.inserted} new, {res.updated} updated, {res.deleted} deleted "
                          f"({res.conflicts} conflicts, Neon's version kept), ")
            if left:
                print(f"{stamp} mirror sync: {pushed}{left} writes still waiting for Neon")
                return PENDING
        done = do_pull(engine, local, _tables(None), max_bytes=int(args.max_mb * 1e6))
        rows = sum(p.upserts for p in done)
        mb = _report(usage) / 1e6
        usage = None
        print(f"{stamp} mirror sync: {pushed}pulled {rows} rows in "
              f"{sum(1 for p in done if p.upserts)} tables, {mb:.1f} MB from Neon")
        return 0
    except (Skip, TooBig, ValueError) as exc:
        print(f"{stamp} mirror sync skipped: {exc}")
        return PENDING if waiting else 0
    except Exception as exc:  # noqa: BLE001 - the loop goes on; the line says why
        print(f"{stamp} mirror sync failed: {type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}")
        return PENDING if waiting else 1
    finally:
        if usage is not None:
            _report(usage)


def main(argv: list[str] | None = None) -> int:
    import logging

    from src.cli.dbbackup import _configure_logging

    p = argparse.ArgumentParser(prog="src.cli.mirror")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("pull", help="copy what changed on Neon into the mirror")
    r.add_argument("--tables", help="comma-separated tables, or 'all' for the backup set plus ats_postings (default: the backup set)")
    r.add_argument("--prune", action="store_true", help="delete mirror rows Neon no longer has")
    r.add_argument("--dry-run", action="store_true", help="read hashes and size the change; write nothing")
    r.add_argument("--max-mb", type=float, default=float(os.environ.get("MIRROR_MAX_MB", 250)),
                   help="refuse to read more than this from Neon for one table (default 250)")
    u = sub.add_parser("push", help="replay writes made on the mirror (degraded mode) to Neon")
    u.add_argument("--dry-run", action="store_true", help="work it out, then roll back both sides")
    u.add_argument("--max-rows", type=int, help="allow a push this large (default database.fallback.push_max_rows)")
    s = sub.add_parser("sync", help="push if needed, then pull; one line (scripts/mirror-refresh.sh)")
    s.add_argument("--max-mb", type=float, default=float(os.environ.get("MIRROR_SYNC_MAX_MB", 25)),
                   help="incremental only: refuse a table read larger than this (default 25)")
    c = sub.add_parser("conflicts", help="rows where a push kept Neon's newer change")
    c.add_argument("--limit", type=int, default=50)
    args = p.parse_args(argv)
    _configure_logging()
    if args.cmd == "sync":
        # One line per refresh: the structured log stays for warnings only.
        structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))
    return {"pull": cmd_pull, "push": cmd_push, "sync": cmd_sync, "conflicts": cmd_conflicts}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
