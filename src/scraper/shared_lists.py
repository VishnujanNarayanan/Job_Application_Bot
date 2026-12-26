"""One ATS's lists read by several machines (Workday, operator 2026-12-26).

Workday answers one machine for about a hundred boards in 40 minutes and refuses it often, so
its 183 busy boards took every slot and the other ~785 went unread for weeks. Workday agreed to
the polling being spread over several machines. Each machine reads its own share of the due
boards (:func:`mine`, one company always on the same machine), at the same pace and with the same
stop after refusals as before, and writes what it read to a file (:func:`save`). It writes
nothing to the database: the run that follows reads the files (:func:`load`) and records them
with every other ATS's lists, so there is still one writer.

Within a share, busy boards and the ones waiting longest take turns (:func:`fair_order`): a
machine that is stopped early has still read some of both.
"""
from __future__ import annotations

import dataclasses
import json
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import structlog

from src.scraper import ats, ats_poller

log = structlog.get_logger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
#: Each Workday board's India filter, kept between runs with the rest of data/cache.
FILTERS_PATH = _ROOT / "data" / "cache" / "workday_filters.json"
#: Read again after this long, in case a company rebuilds its site.
FILTER_DAYS = 7
#: Busy boards per turn, and others per turn: 60 % / 40 %.
BUSY_TURN, OTHER_TURN = 3, 2


def mine(boards: list, part: int, parts: int) -> list:
    """The boards machine ``part`` (0-based) of ``parts`` reads."""
    if not 0 <= part < parts:
        raise ValueError(f"part {part} of {parts}")
    return [b for b in boards if zlib.crc32(ats_poller._host_key(b).encode()) % parts == part]


def fair_order(boards: list) -> list:
    """Three busy (hot) boards, then the two others waiting longest, and so on; when one kind
    runs out the rest follows. Hot boards keep the order they come in (longest overdue first)."""
    never = datetime.min.replace(tzinfo=timezone.utc)
    busy = [b for b in boards if b.priority == "hot"]
    others = sorted((b for b in boards if b.priority != "hot"), key=lambda b: b.polled_at or never)
    out: list = []
    while busy or others:
        out += busy[:BUSY_TURN] + others[:OTHER_TURN]
        busy, others = busy[BUSY_TURN:], others[OTHER_TURN:]
    return out


# --- The files ---------------------------------------------------------------------------

def _plain(value):
    return value.isoformat() if isinstance(value, datetime) else value


def save(path: Path, name: str, results: list, *, skipped: bool, filters: dict | None = None,
         requests: int = 0, chars: int = 0) -> None:
    """Write one machine's lists. Only what the companies publish goes in: the file is a
    build artifact of a public repository."""
    data = {"ats": name, "skipped": skipped, "requests": requests, "bytes": chars, "filters": filters or {},
            "boards": [{"board_id": r.board.board_id, "complete": r.complete, "error": r.error,
                        "postings": [{k: _plain(v) for k, v in dataclasses.asdict(p).items() if v is not None}
                                     for p in r.postings]} for r in results]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _posting(d: dict) -> ats.Posting:
    d = dict(d)
    if d.get("posted_at"):
        d["posted_at"] = datetime.fromisoformat(d["posted_at"])
    return ats.Posting(**d)


def load(folder: Path, name: str, boards: list, stats=None) -> tuple[list, dict]:
    """(results, filters) of every machine's file for ATS ``name``. A board no file names stays
    due, so a machine that failed costs its share one run and nothing else. When no machine got
    through, the ATS counts as skipped for the run."""
    due = {b.board_id: b for b in boards if b.ats == name}
    results: dict[str, ats_poller.BoardResult] = {}
    filters: dict = {}
    files = answered = requests = chars = 0
    for path in sorted(folder.glob("**/*.json")):
        try:
            data = json.loads(path.read_text())
            if data["ats"] != name:
                continue
            read = [ats_poller.BoardResult(due[r["board_id"]], [_posting(p) for p in r["postings"]],
                                           complete=r["complete"], error=r["error"])
                    for r in data["boards"] if r["board_id"] in due]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.error("shared_lists_unreadable", file=path.name, error=f"{type(exc).__name__}: {exc}"[:200])
            continue
        files += 1
        answered += not data["skipped"]
        requests += data.get("requests") or 0
        chars += data.get("bytes") or 0
        filters.update(data.get("filters") or {})
        results.update({r.board.board_id: r for r in read})
    log.info("shared_lists_loaded", ats=name, files=files, answered=answered, boards=len(results), due=len(due))
    if stats is not None:
        stats.requests += requests
        stats.bytes += chars
        if due and not answered:
            stats.atses_skipped.append(name)
    return list(results.values()), filters


# --- Workday's India filters -------------------------------------------------------------

def load_filters(path: Path | None = None, *, now: datetime | None = None) -> dict:
    """{board id: {"facets": .., "at": ..}} still young enough to use."""
    path = path or FILTERS_PATH
    oldest = ((now or datetime.now(timezone.utc)) - timedelta(days=FILTER_DAYS)).isoformat()
    try:
        return {b: f for b, f in json.loads(path.read_text()).items() if f["at"] >= oldest}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.warning("workday_filters_unreadable", error=str(exc)[:200])
        return {}


def keep_filters(new: dict, path: Path | None = None) -> None:
    """Add the filters a run found to the ones kept."""
    if not new:
        return
    path = path or FILTERS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**load_filters(path), **new}))
