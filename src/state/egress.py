"""Per-statement count of the bytes the database sends back (#201).

Neon bills network transfer out of the database (egress). The project's
monthly counter says how much, never which query, so this counts the result
rows each statement returns, as they travel: every DataRow message (7 bytes
of header + 4 per column + the values). TLS framing adds about 0.2% on top.
psycopg's client-side cursors hold the whole result after ``execute``, so the
count is exact for them.

``install(engine)`` once; ``report(log)`` at the end of a run logs the total
and the statements that cost the most, grouped by their SQL's first words.
"""

from __future__ import annotations

import re
import threading
from collections import defaultdict

_lock = threading.Lock()
_bytes: dict[str, int] = defaultdict(int)
_rows: dict[str, int] = defaultdict(int)
_calls: dict[str, int] = defaultdict(int)
_installed = False


def _key(statement: str) -> str:
    """A stable label: the statement's start, whitespace collapsed, with
    literal lists and numbers folded so repeats group together."""
    s = re.sub(r"\s+", " ", statement).strip()
    s = re.sub(r"\(%\(\w+\)s(?:, %\(\w+\)s)+\)", "(...)", s)
    s = re.sub(r"\b\d+\b", "N", s)
    # The SELECT list says WHAT is read; the FROM says from where.
    m = re.match(r"(SELECT .{0,90}?)( FROM \S+)", s, re.I)
    return (m.group(1) + m.group(2)) if m else s[:120]


def result_bytes(pgresult) -> tuple[int, int]:
    """(bytes on the wire, rows) of a libpq result."""
    if pgresult is None:
        return 0, 0
    rows, cols = pgresult.ntuples, pgresult.nfields
    if not rows:
        return 0, 0
    total = rows * (7 + 4 * cols)
    for r in range(rows):
        for c in range(cols):
            v = pgresult.get_value(r, c)   # bytes, or None for NULL
            if v is not None:
                total += len(v)
    return total, rows


def _after(conn, cursor, statement, parameters, context, executemany):  # noqa: ARG001
    try:
        n, rows = result_bytes(getattr(cursor, "pgresult", None))
    except Exception:  # noqa: BLE001 - measuring must never break a query
        return
    k = _key(statement)
    with _lock:
        _bytes[k] += n
        _rows[k] += rows
        _calls[k] += 1


def install(engine) -> None:
    global _installed
    if _installed:
        return
    from sqlalchemy import event

    event.listen(engine, "after_cursor_execute", _after)
    _installed = True


def snapshot() -> dict[str, tuple[int, int, int]]:
    with _lock:
        return {k: (_bytes[k], _rows[k], _calls[k]) for k in _bytes}


def reset() -> None:
    with _lock:
        _bytes.clear()
        _rows.clear()
        _calls.clear()


def report(log, *, top: int = 15) -> int:
    """Log the run's total and its costliest statements; returns the total."""
    snap = snapshot()
    total = sum(b for b, _r, _c in snap.values())
    worst = sorted(snap.items(), key=lambda kv: -kv[1][0])[:top]
    log.info("db_egress", total_mb=round(total / 1e6, 2), statements=len(snap),
             top=[{"mb": round(b / 1e6, 3), "rows": r, "calls": c, "sql": k} for k, (b, r, c) in worst])
    return total
