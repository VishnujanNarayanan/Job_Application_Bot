"""One Telegram message a day: what was sent, what waits for the operator, what stopped and why (#472).

Sent by the loop's parent process once a day after ``daily_note_hour`` (config ``atsapply``, default 21). When the computer
was off then, yesterday's is sent at the next start; never more than one behind."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import structlog

log = structlog.get_logger()

#: Statuses that need nobody: the job was not for us, or is gone.
_NO_MATTER = {"applied", "already_applied", "closed", "not_target", "not_easy_apply", "skipped", "expired"}


def _of_day(state: dict[str, Any], day: str) -> list[dict[str, Any]]:
    return [r for r in (state.get("tried") or {}).values() if str(r.get("last") or r.get("at") or "").startswith(day)]


def _name(r: dict[str, Any]) -> str:
    return " at ".join(str(x) for x in (r.get("role"), r.get("company")) if x) or "a job"


def note(day: str, linkedin: dict[str, Any], sites: dict[str, Any]) -> str:
    """The message for ``day`` (YYYY-MM-DD)."""
    two = {"LinkedIn": linkedin, "company sites": sites}
    rows = {n: _of_day(s, day) for n, s in two.items()}
    sent = {n: sum(r.get("status") == "applied" for r in rs) for n, rs in rows.items()}
    waiting = {n: len(s.get("waiting") or {}) for n, s in two.items()}
    both = lambda c: ", ".join(f"{k} {v}" for k, v in c.items())
    out = [f"Applications on {day}", f"Sent: {sum(sent.values())} ({both(sent)})", f"Waiting for your answer: {sum(waiting.values())} ({both(waiting)})"]
    late = sum(r.get("status") == "waited_too_long" for rs in rows.values() for r in rs)
    if late:
        out.append(f"Given up, they waited too long: {late}")
    stuck = [r for rs in rows.values() for r in rs if r.get("status") not in _NO_MATTER | {"waited_too_long"}]
    out.append(f"Stopped: {len(stuck)}")
    why = Counter(" ".join(str(r.get("detail") or r.get("status") or "no reason given").split())[:90] for r in stuck)
    for reason, n in why.most_common(5):
        first = next(r for r in stuck if " ".join(str(r.get("detail") or r.get("status") or "no reason given").split())[:90] == reason)
        out.append(f"- {reason}: {_name(first)[:70]}" + (f" and {n - 1} more" if n > 1 else ""))
    return "\n".join(out)


def due(now: datetime, last: str | None, hour: int = 21) -> str | None:
    """The day a message is owed for, or None. ``last``: the day the last one was about."""
    day = (now if now.hour >= hour else now - timedelta(days=1)).date().isoformat()
    return day if last and day > last else None


def tell(now: datetime | None = None) -> str | None:
    """Sends the message that is owed. Never raises: a note never stops the bots."""
    from src.atsapply import run as ats
    from src.autoapply import run as easy

    try:
        now = now or datetime.now().astimezone()
        mark = ats.STATE.with_name("daily_note.json")
        last = json.loads(mark.read_text()).get("day") if mark.exists() else None
        hour = int(ats.cfg().get("daily_note_hour", 21))
        day = due(now, last, hour)
        if last and not day:
            return None
        mark.parent.mkdir(parents=True, exist_ok=True)
        # Written first: a message that fails is missed once, not sent again every 30 seconds.
        mark.write_text(json.dumps({"day": day or (now - timedelta(days=1)).date().isoformat()}))
        if not day:
            return None  # the first start: nothing is owed for the days before it
        text = note(day, easy.load_state(), ats.load_state())
        easy.notify_plain(text)
        log.info("daily_note_sent", day=day)
        return text
    except Exception as exc:  # noqa: BLE001
        log.warning("daily_note_failed", error=str(exc)[:200])
        return None
