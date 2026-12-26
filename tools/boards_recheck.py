"""Read again the boards that are not polled, to find companies that hire in India by now (#162).

A board was checked once, when it was added, and never again when it had no India or remote job that
day. This reads such boards with the poller's own adapters, those with jobs elsewhere first, then the
empty ones, the longest unchecked first, one paced lane per ATS, until the minutes are up.

    python -m tools.boards_recheck measure --minutes 45     # reads; writes only the results file
    python -m tools.boards_recheck report                   # what would be switched on
    python -m tools.boards_recheck apply                    # writes the results to ats_boards

``apply`` sets poll = true where a board now has India or remote postings (the operator's rule,
2026-11-01), and the counts and check date of every board read, so the next run carries on after it.
Workday and Oracle are left out: they are read slowly, by the poll itself.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from tools.ats_measure import measure_one, worth_polling

OUT = Path("data/ats_probe/recheck.jsonl")
ATSES = ("greenhouse", "lever", "ashby", "smartrecruiters", "recruitee", "rippling", "workable", "bamboohr", "keka")
BATCH = 500

_CANDIDATES = """
    SELECT ats, board_id FROM ats_boards
    WHERE NOT poll AND NOT agency AND ats = ANY(:atses) AND state IN ('active_other', 'empty')
    ORDER BY (state = 'empty'), checked_at NULLS FIRST, board_id
"""
_APPLY = """
    UPDATE ats_boards b SET state = coalesce(r.state, b.state), job_count = coalesce(r.jobs, b.job_count),
           india_job_count = coalesce(r.india, b.india_job_count),
           remote_open_jobs = coalesce(r.remote_open, b.remote_open_jobs),
           remote_locked_jobs = coalesce(r.remote_locked, b.remote_locked_jobs),
           remote_job_count = coalesce(r.remote_open + r.remote_locked, b.remote_job_count),
           posted_7d = coalesce(r.posted_7d, b.posted_7d),
           checked_at = r.ts, measured_at = CASE WHEN r.state IS NULL THEN b.measured_at ELSE r.ts END,
           poll = b.poll OR r.poll,
           next_poll_at = CASE WHEN r.poll AND NOT b.poll THEN NULL ELSE b.next_poll_at END
    FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(ats text, board text, state text, jobs int, india int,
         remote_open int, remote_locked int, posted_7d int, ts timestamptz, poll boolean)
    WHERE b.ats = r.ats AND b.board_id = r.board
"""


def candidates(session: Any, atses: list[str]) -> dict[str, list[str]]:
    from sqlalchemy import text

    out: dict[str, list[str]] = defaultdict(list)
    for a, b in session.execute(text(_CANDIDATES), {"atses": atses}):
        out[a].append(b)
    return out


def measure(work: dict[str, list[str]], out: Path, minutes: float, delay: float = 1.0) -> None:
    from src.scraper import ats_poller

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("")
    lock, end = threading.Lock(), time.monotonic() + minutes * 60

    def run(a: str) -> None:
        lane = ats_poller.Lane(a, delay)
        if not ats_poller.canary_ok(lane):
            print(f"{a}: does not answer as expected, left out", flush=True)
            return
        for i, board in enumerate(work[a]):
            if time.monotonic() > end:
                print(f"{a}: time is up after {i} of {len(work[a])}", flush=True)
                return
            try:
                row = measure_one(lane, a, board)
            except ats_poller.LaneStopped:
                print(f"{a}: refused, stopped after {i} of {len(work[a])}", flush=True)
                return
            except Exception as exc:  # noqa: BLE001 - one odd board never ends the lane
                row = {"ats": a, "board": board, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
            with lock, out.open("a") as f:
                f.write(json.dumps(row) + "\n")
        print(f"{a}: all {len(work[a])} read", flush=True)

    threads = [threading.Thread(target=run, args=(a,)) for a in work if work[a]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def load(out: Path) -> list[dict]:
    return [json.loads(line) for line in out.read_text().splitlines()] if out.exists() else []


def report(rows: list[dict]) -> None:
    by: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        for c in (by[r["ats"]], by["TOTAL"]):
            c["read"] += 1
            c["error"] += bool(r.get("error"))
            c["india"] += bool(r.get("india"))
            c["remote_open_only"] += bool(r.get("remote_open") and not r.get("india"))
            c["remote_locked_only"] += bool(r.get("remote_locked") and not r.get("india") and not r.get("remote_open"))
            c["india_jobs"] += r.get("india") or 0
    keys = ("read", "error", "india", "remote_open_only", "remote_locked_only", "india_jobs")
    for a in sorted(by, key=lambda a: (a == "TOTAL", a)):
        print(f"{a:16} " + "  ".join(f"{k} {by[a][k]}" for k in keys))
    for r in sorted((r for r in rows if r.get("india")), key=lambda r: -r["india"])[:60]:
        print(f"  {r['ats']}/{r['board']}: {r['india']} India jobs of {r['jobs']}, {r.get('posted_7d') or 0} posted in 7 days")


def apply(session: Any, rows: list[dict]) -> int:
    """Writes every board that was read, and returns how many are switched on. A board that is gone (HTTP
    404 / 410) only gets the check date, so it isn't first in line every week; any other failure is
    left as it was, to be tried again."""
    from sqlalchemy import text

    good = [{"ats": r["ats"], "board": r["board"], "ts": r["ts"], "jobs": r["jobs"], "poll": worth_polling(r),
             "state": ("active_india" if r["india"] else "active_remote" if worth_polling(r)
                       else "active_other" if r["jobs"] else "empty"),
             **{k: r.get(k) or 0 for k in ("india", "remote_open", "remote_locked", "posted_7d")}}
            for r in rows if not r.get("error")]
    good += [{"ats": r["ats"], "board": r["board"], "ts": r["ts"], "poll": False}
             for r in rows if r.get("error") in ("HTTP 404", "HTTP 410") and r.get("ts")]
    for i in range(0, len(good), BATCH):
        session.execute(text(_APPLY), {"rows": json.dumps(good[i:i + BATCH])})
        session.commit()
    return sum(r["poll"] for r in good)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("do", choices=("measure", "report", "apply"))
    ap.add_argument("--ats", nargs="+", choices=ATSES, default=list(ATSES))
    ap.add_argument("--minutes", type=float, default=45)
    ap.add_argument("--limit", type=int, help="boards per ATS")
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    from src.state.db import session_scope

    if a.do == "measure":
        with session_scope() as s:
            work = candidates(s, a.ats)
        work = {k: v[:a.limit] for k, v in work.items()}
        print({k: len(v) for k, v in work.items()}, flush=True)
        measure(work, a.out, a.minutes)
        report(load(a.out))
    elif a.do == "report":
        report(load(a.out))
    else:
        with session_scope() as s:
            print(f"switched on: {apply(s, load(a.out))}")


if __name__ == "__main__":
    main()
