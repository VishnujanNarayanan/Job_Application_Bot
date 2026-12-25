"""The job's own match message carries what the bots did with it (#323).

The main bot's match message gets one status line under it, edited in place as
the job moves on: "🤖 Job Bot will apply" → "✅ Applied" / "❓ Waiting on your
answer" / "⏳ Will try again" / "✋ Apply by hand: <why>" / "🚫 Closed". A later
status replaces the earlier one. No new message: the operator reads the match
list and sees at once which jobs still need a hand application.

The match text, its other openings (#186) and its buttons are kept: the text
is ``applied.telegram_message`` ({"id", "text", "markup"}), the openings are
read again from the database, and the buttons are sent again (Telegram drops
them from an edited message otherwise). The status is kept there too
(``"status"``), so a late sibling's edit keeps it.

``set_status`` returns False when there is no stored message or the edit
failed: the caller then sends its message as before, so no outcome is lost.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone

import structlog

log = structlog.get_logger()

#: Telegram's limit on a message's text.
_LIMIT = 4096


def plain(text: object) -> str:
    """Safe inside Telegram's legacy Markdown: no * _ ` [ ]."""
    return re.sub(r"[*_`\[\]]", "", str(text or "")).strip()


def render(stored: dict, siblings: list[str] | None = None) -> str:
    """The match message: its text, its other openings, its status."""
    parts = [stored.get("text") or ""]
    if siblings:
        parts.append("\n".join(siblings))
    if stored.get("status"):
        parts.append(stored["status"])
    text = "\n\n".join(p for p in parts if p)
    if len(text) > _LIMIT:  # the status matters most: the openings give way
        text = "\n\n".join(p for p in (parts[0], stored.get("status")) if p)[:_LIMIT]
    return text


def _sibling_lines(session, job_id: str, head_location: str | None) -> list[str]:
    """The role's other openings, as the match message lists them (#186)."""
    from sqlalchemy import text

    from src.ats_dedupe import sibling_lines

    rows = session.execute(text("""
        SELECT a.location, coalesce(a.job_url_direct, a.job_url) AS url
        FROM not_applied n JOIN all_jobs a ON a.job_id = n.job_id
        WHERE n.reason_category = 'SIBLING' AND n.reason_detail = :parent
        ORDER BY n.job_id"""), {"parent": job_id}).all()
    return sibling_lines(head_location, [(r.location, r.url) for r in rows])


def edit(stored: dict, text: str) -> bool:
    """Edit the match message to ``text``, buttons kept. True when it shows ``text``."""
    from src.autoapply.questions import _redact, post

    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat and stored.get("id")):
        return False
    body = {"chat_id": chat, "message_id": stored["id"], "text": text, "parse_mode": "Markdown",
            "disable_web_page_preview": True}
    if stored.get("markup"):
        body["reply_markup"] = stored["markup"]
    try:
        reply = post(token, "editMessageText", json_body=body)
    except Exception as exc:  # noqa: BLE001 - the caller falls back to a new message
        log.warning("match_status_edit_failed", message_id=stored.get("id"), error=_redact(str(exc))[:200])
        return False
    if reply.get("ok") or "not modified" in str(reply.get("description", "")):
        return True
    log.warning("match_status_edit_failed", message_id=stored.get("id"),
                error=str(reply.get("description"))[:200])
    return False


def set_status(job_id: str, status: str, *, only_if_new: bool = False) -> bool:
    """Show ``status`` under the job's match message (replacing an earlier one) and keep it.
    ``only_if_new``: leave a message that already shows a status. False when the job has no
    stored match message or the edit failed."""
    from src.state.db import session_scope
    from src.state.models import AllJobs, Applied

    with session_scope() as s:
        row = s.get(Applied, job_id)
        stored = dict(row.telegram_message or {}) if row is not None else {}
        if not stored.get("id"):
            return False
        if only_if_new and stored.get("status"):
            return True
        if stored.get("status") == status:
            return True
        job = s.get(AllJobs, job_id)
        stored["status"] = status
        if not edit(stored, render(stored, _sibling_lines(s, job_id, job.location if job else None))):
            return False
        row.telegram_message = stored  # a new dict: the JSON column is written
    log.info("match_status_set", job_id=job_id, status=status.splitlines()[0][:80])
    return True


def when(now: datetime | None = None) -> str:
    """"14:05, 24 Dec": when an outcome happened, in the laptop's time."""
    now = now or datetime.now().astimezone()
    return f"{now:%H:%M}, {now.day} {now:%b}"


# The opening status of a new match, set by the ATS loop (it knows which sites it applies on).

def opening_status(site: str, enabled: list[str], location: str | None = None,
                   held: list[str] | None = None, job_id: str = "") -> str | None:
    """"🤖 Job Bot will apply (Greenhouse)" for a site the ATS bot applies on, "✋ Apply by hand"
    for any other site. None for LinkedIn: whether it has Easy Apply shows only on its page, so
    the Easy Apply bot sets the status when it gets there."""
    from src.atsapply import sites
    from src.atsapply.run import LABELS

    if not site or site == "linkedin":
        return None
    if site.startswith("ats:"):
        kind = site[4:]
        label = LABELS.get(kind, kind.title())
        if kind in enabled and not sites.in_china(location) \
                and not any(h in job_id.lower() for h in held or []):
            return f"🤖 Job Bot will apply ({label})"
        if kind in enabled:
            return f"✋ Apply by hand: Job Bot leaves this {label} job out"
        return f"✋ Apply by hand: Job Bot doesn't apply on {label}"
    return f"✋ Apply by hand: Job Bot doesn't apply on {plain(site)}"


def mark_new(enabled: list[str], skip: set[str], *, held: list[str] | None = None,
             hours: float = 48, limit: int = 20, tested: list[str] | None = None) -> int:
    """Give each recent match without a status its opening one (at most ``limit`` a call,
    a second apart: Telegram's pace for one chat). ``skip``: jobs a bot already has (tried or
    waiting), whose own outcome sets their status. Returns how many were marked."""
    from sqlalchemy import select

    from src.atsapply import sites
    from src.state.db import session_scope
    from src.state.models import AllJobs, Applied

    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    with session_scope() as s:
        rows = s.execute(
            select(Applied.job_id, AllJobs.site, AllJobs.location, AllJobs.job_url_direct, AllJobs.job_url)
            .join(AllJobs, AllJobs.job_id == Applied.job_id)
            .where(Applied.built_at >= since, Applied.user_status == "pending",
                   Applied.telegram_message.isnot(None), AllJobs.site != "linkedin",
                   Applied.telegram_message["status"].astext.is_(None))
            .order_by(Applied.built_at.desc())
        ).all()
    marked = 0
    for r in rows:
        if marked >= limit:
            break
        if r.job_id in skip:
            continue
        # A Phenom front is applied to on the company's Workday, as the runner's own queue has it.
        site = sites.routed(r.site, r.job_url_direct)
        # A Workday company not tested yet reads as a held one: by hand.
        shut = [r.job_id.lower()] if sites.untested_workday(site, tested, r.job_id, r.job_url_direct, getattr(r, "job_url", None)) else []
        status = opening_status(site, enabled, r.location, [*(held or []), *shut], r.job_id)
        if status and set_status(r.job_id, status, only_if_new=True):
            marked += 1
            time.sleep(1)
    return marked


def expire_unreached(skip: set[str], *, hours: float = 48, limit: int = 20) -> int:
    """A match still showing "🤖 Job Bot will apply" when it ages out of the bot's window
    (``max_match_age_hours``) without being tried: "✋ Apply by hand", so the message never
    promises an application that won't come. ``skip``: jobs a bot has (tried or waiting)."""
    from sqlalchemy import select

    from src.state.db import session_scope
    from src.state.models import Applied

    edge = datetime.now(timezone.utc) - timedelta(hours=hours)
    with session_scope() as s:
        rows = s.execute(
            select(Applied.job_id, Applied.telegram_message)
            .where(Applied.built_at < edge, Applied.built_at >= edge - timedelta(days=7),
                   Applied.user_status == "pending", Applied.telegram_message.isnot(None),
                   Applied.telegram_message["status"].astext.like("🤖%"))
        ).all()
    done = 0
    for r in rows:
        if done >= limit:
            break
        if r.job_id in skip:
            continue
        if set_status(r.job_id, "✋ Apply by hand: Job Bot didn't reach it in time"):
            done += 1
            time.sleep(1)
    return done
