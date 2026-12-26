"""CLI — move old adverts of jobs that never matched out of the database.

    python -m src.cli.adverts report             # what would be cleared; changes nothing
    python -m src.cli.adverts clear              # archive (laptop + S3), then clear
    python -m src.cli.adverts restore FILE ...   # put archived texts back

``clear`` needs the laptop's mirror (``MIRROR_DATABASE_URL``): the texts are read there, not from
Neon. See src/state/advert_archive.py.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="src.cli.adverts", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("report", "clear"):
        sub.add_parser(name).add_argument("--days", type=int, default=None, help="keep this many days (default 14)")
    sub.add_parser("restore").add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)

    from sqlalchemy import create_engine

    from src.state import advert_archive as aa
    from src.state.snapshot import database_url, same_database

    main_url, mirror_url = os.environ["DATABASE_URL"], os.environ.get("MIRROR_DATABASE_URL", "").strip()
    engine = create_engine(database_url(main_url))
    if args.cmd == "restore":
        with engine.begin() as conn:
            print(f"put back {aa.restore(conn, args.files)} adverts")
        return 0
    now, days = datetime.now(timezone.utc), args.days or aa.KEEP_DAYS
    if not mirror_url or same_database(main_url, mirror_url):
        print("MIRROR_DATABASE_URL must be a second database: the texts are read there", file=sys.stderr)
        return 2
    with engine.connect() as conn:
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        rows = aa.sizes(conn, now=now, days=days)
        wanted = aa.old_adverts(conn, now=now, days=days)
    with create_engine(database_url(mirror_url)).connect() as mirror:
        texts = aa.texts_from(mirror, wanted)
    print(f"Turned down, never matched, older than {days} days: {len(wanted)} jobs, "
          f"{sum(float(r[2] or 0) for r in rows):.1f} MB")
    for reason, n, mb in rows:
        print(f"  {reason:<24}{n:>7}{float(mb or 0):>8.1f} MB")
    print(f"Safe copy possible for {len(texts)}; {len(wanted) - len(texts)} are left "
          "(the mirror has no text for them, or another version)")
    if args.cmd == "report" or not texts:
        print("Nothing was changed.")
        return 0
    from src.state.backup import S3Store

    path = aa.archive(texts, now=now, store=S3Store(prefix=aa.PREFIX))
    print(f"archived {len(texts)} adverts: {path} ({path.stat().st_size / 1e6:.1f} MB) and S3")
    with engine.begin() as conn:
        print(f"cleared {aa.clear(conn, texts, now=now, days=days)} adverts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
