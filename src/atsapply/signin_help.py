"""A sign-in only the operator can finish: one Telegram message per company, with the link to sign in
and a button to press afterwards; the company's jobs then go back in the line (operator, 2026-12-31).

The companies waited for are kept in the ATS state under "signins":
{"acme.wd3": {"id": "s1", "url": ..., "why": ..., "jobs": {job_id: job}, "at": ...}}."""

from __future__ import annotations

import re
import urllib.parse
from datetime import datetime

import structlog

log = structlog.get_logger()

#: The button's callback: "sn:s1".
KIND = "sn"


def company_of(job: dict) -> str:
    """Whose account it is: Workday's company, else the site's address."""
    from src.atsapply import apply as A

    url = job.get("apply_url") or job.get("url") or ""
    host = urllib.parse.urlparse(url).hostname or ""
    return A._wd_company(url) if ".myworkday" in host else host or (job.get("company") or "").lower()


def link_of(job: dict) -> str:
    """The company's own sign-in page where its address is known (Workday), else the job's page."""
    url = job.get("apply_url") or job.get("url") or ""
    m = re.match(r"(https://[^/]*\.myworkday(?:jobs|site)\.com/[^?#]*?)/(?:job|details)/", url)
    return f"{m.group(1)}/login" if m else url


def note(state: dict, job: dict, detail: str) -> dict | None:
    """Put the job with its company's. The entry when the operator has not been told yet, else None."""
    waits = state.setdefault("signins", {})
    key = company_of(job)
    keep = {k: job.get(k) for k in ("job_id", "role", "company", "site", "url", "apply_url", "score")}
    if key in waits:
        waits[key]["jobs"][job["job_id"]] = keep
        return None
    n = state["signin_n"] = int(state.get("signin_n") or 0) + 1
    waits[key] = {"id": f"s{n}", "url": link_of(job), "why": detail, "jobs": {job["job_id"]: keep},
                  "at": datetime.now().astimezone().isoformat()}
    return waits[key]


def message(entry: dict) -> tuple[str, dict]:
    """What the operator reads, and its buttons."""
    job = next(iter(entry["jobs"].values()))
    google = "google" in entry["why"].lower()
    how = ("Sign in to Google once in the bot's own Edge window on the laptop: a sign-in on your phone does not reach it."
           if google else "Open the link and sign in, make the account or reset the password there, with your usual email "
           "and the usual password for job sites. If the company sent an email to confirm, press its link.")
    text = (f"🔑 {job['company']}: I couldn't sign in, so I haven't applied\n{job['role']}\n{job['url']}\n\n"
            f"Why: {entry['why']}\n\n{how}\nThen press the button and I'll carry on with every job there.")
    rows = [] if google or not entry["url"].startswith("https://") else [[{"text": "🔗 Open the sign-in page", "url": entry["url"]}]]
    return text, {"inline_keyboard": rows + [[{"text": "✅ Done, carry on", "callback_data": f"{KIND}:{entry['id']}"}]]}


def ask(entry: dict) -> bool:
    """Send it on the questions bot, which reads the button."""
    from src.autoapply import questions

    chat = questions._chat()
    text, markup = message(entry)
    return bool(chat and questions._call("sendMessage", chat_id=chat, text=text, reply_markup=markup, disable_web_page_preview=True))


def done(sid: str) -> int:
    """The operator signed in: the refused mark goes, and the company's jobs are first in line again.
    Returns how many. Takes the ATS state's lock: never call it holding the questions' lock."""
    from src.atsapply import apply as A
    from src.atsapply import run

    with run._state_locked():
        state = run.load_state()
        key = next((k for k, v in (state.get("signins") or {}).items() if v["id"] == sid), None)
        if key is None:
            return 0
        entry = state["signins"].pop(key)
        now, back = datetime.now().astimezone().isoformat(), 0
        for job_id, job in entry["jobs"].items():
            if (state.get("tried", {}).get(job_id) or {}).get("status") != "login":
                continue  # applied to since, or closed
            state["tried"].pop(job_id)
            # In "waiting" with no question left it is next, however old the match is by now.
            state.setdefault("waiting", {})[job_id] = {"job": job, "questions": [], "since": now}
            back += 1
        run.save_state(state)
    if ".myworkday" in (urllib.parse.urlparse(entry["url"]).hostname or ""):
        A._wd_clear_refused(key)
        if "google" not in entry["why"].lower():
            A._wd_remember(A._wd_tenant(entry["url"].removesuffix("/login")), "email")  # there is one now: signed in to, not made
    log.info("atsapply_signin_done", company=key, jobs=back)
    return back
