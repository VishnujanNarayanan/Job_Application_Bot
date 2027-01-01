"""One auto-apply run: inside the window, under the caps, one LinkedIn match.

    python -m src.cli.autoapply run           # one run now (respects hours / caps)
    python -m src.cli.autoapply loop          # on the day's rhythm (#252) while the laptop is on

State (what was tried today, and how) is kept in data/autoapply/state.json
(gitignored). Applied jobs are also marked ``applied`` in the database, exactly
as the Telegram "Mark applied" button does.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import structlog

from src.autoapply import rhythm
from src.config import settings
from urllib.parse import quote  # a job id may hold a space ("ashby-par technology-...", 2026-12-23)

from src.autofill.who_applies import asks_who_applies

log = structlog.get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data" / "autoapply" / "state.json"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def cfg():
    return settings.autoapply


def now_local() -> datetime:
    return datetime.now(ZoneInfo(str(cfg().timezone)))


def in_window(at: datetime | None = None) -> bool:
    at = at or now_local()
    start, end = (int(x) for x in cfg().hours)
    return DAYS[at.weekday()] in [str(d).lower()[:3] for d in cfg().days] and start <= at.hour < end


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"tried": {}, "days": {}}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(STATE)


def applied_today(state: dict, day: str) -> int:
    return int(state.get("days", {}).get(day, {}).get("applied", 0))


def _main_bot(method: str, **kw):
    """A call to the main bot (outcomes), tried again when the connection drops."""
    import os

    from src.autoapply.questions import post

    return post(os.environ.get("TELEGRAM_BOT_TOKEN", ""), method, **kw)


def notify(text: str) -> None:
    """A Telegram message, whatever the progress-message setting. Never raises, and never
    dropped for its formatting: a text Telegram can't read as Markdown (a "_" or "*" in a
    company name or link) is sent again as plain text."""
    import os

    from src.autoapply.questions import _redact

    chat = os.environ.get("TELEGRAM_CHAT_ID")
    try:
        body = _main_bot("sendMessage", json_body={"chat_id": chat, "text": text, "parse_mode": "Markdown"})
        if not body.get("ok") and "parse entities" in str(body.get("description", "")):
            body = _main_bot("sendMessage", json_body={"chat_id": chat, "text": text})
        if not body.get("ok"):
            log.warning("autoapply_notify_failed", error=str(body.get("description"))[:200])
    except Exception as exc:  # noqa: BLE001
        log.warning("autoapply_notify_failed", error=_redact(str(exc))[:200])


def notify_plain(text: str) -> None:
    """A Telegram message as it stands: role and company names may hold "_" or "*". Never raises."""
    import os

    from src.autoapply.questions import _redact

    try:
        body = _main_bot("sendMessage", json_body={"chat_id": os.environ.get("TELEGRAM_CHAT_ID"), "text": text[:4000]})
        if not body.get("ok"):
            log.warning("autoapply_notify_failed", error=str(body.get("description"))[:200])
    except Exception as exc:  # noqa: BLE001
        log.warning("autoapply_notify_failed", error=_redact(str(exc))[:200])


def pause(state: dict, why: str, until: datetime) -> None:
    """Stop all runs until ``until``: LinkedIn is limiting us. Saved, and the operator told."""
    state["paused_until"] = until.isoformat(timespec="minutes")
    save_state(state)
    log.warning("autoapply_paused", why=why, until=state["paused_until"])
    notify(f"⏸ Auto-apply paused until {until:%a %H:%M}: {why}. It resumes by itself.")


def _retry_note(record: dict) -> str:
    n = int(record.get("attempts") or 1)
    return f"\nTried {n} of {MAX_ATTEMPTS}; " + ("it will try again." if n < MAX_ATTEMPTS else "it won't try again.")


def post_review(title: str, shots: list[str], review_text: str) -> str | None:
    """The Review page that was sent, as a post in the operator's private review channel
    (TELEGRAM_REVIEW_CHAT_ID): the pictures as an album, then the whole text as readable
    messages. Returns a link to the post, or None when there's no channel or it failed."""
    import json as _json
    import os

    import requests

    from src.autoapply.questions import review_chat

    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), review_chat()
    if not (token and chat):
        return None
    api = f"https://api.telegram.org/bot{token}"
    first = None

    def send(url: str, **kw):
        """requests.post, tried again when the connection drops (up to 3 times)."""
        for attempt in range(3):
            try:
                for fh in (kw.get("files") or {}).values():
                    fh.seek(0)
                return requests.post(url, **kw)
            except requests.ConnectionError:
                if attempt == 2:
                    raise
                time.sleep(2 + 3 * attempt)

    paths = [p for p in shots if os.path.exists(p)][:10]
    if paths:
        files = {f"p{n}": open(p, "rb") for n, p in enumerate(paths)}
        media = [{"type": "photo", "media": f"attach://p{n}", **({"caption": f"📄 {title}"[:1024]} if n == 0 else {})}
                 for n in range(len(paths))]
        r = send(f"{api}/sendMediaGroup", data={"chat_id": chat, "media": _json.dumps(media)}, files=files, timeout=60)
        for fh in files.values():
            fh.close()
        if r.ok and r.json().get("ok"):
            first = r.json()["result"][0]["message_id"]
    # The operator reads the pictures; the text goes too only if asked (autoapply.review_text: true).
    if first is None or bool(cfg().get("review_text", False)):
        body = f"📄 {title}\n\n" + "\n".join(line for line in (review_text or "").splitlines() if line.strip())
        for n in range(0, min(len(body), 4000 * 6), 4000):
            r = send(f"{api}/sendMessage", json={"chat_id": chat, "text": body[n:n + 4000]}, timeout=30)
            if first is None and r.ok and r.json().get("ok"):
                first = r.json()["result"]["message_id"]
    if first is None:
        return None
    return _post_link(chat, first)


def post_resume(job_id: str, title: str, seen: str = "") -> tuple[str, bool] | None:
    """The PDF a job was applied to with, as a file in the review channel: (link to it, whether its
    content was compared with what the form held). ``seen`` is the outcome's own check ("verified
    <fingerprint>"). None: no channel, the form held another file, or it couldn't be sent."""
    import os
    import urllib.request

    from src.autoapply.linkedin import ENDPOINT
    from src.autoapply.questions import _redact, review_chat
    from src.resume_fingerprint import fingerprint

    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), review_chat()
    if not (token and chat) or seen.startswith("wrong"):
        return None
    try:
        import requests

        with urllib.request.urlopen(f"{ENDPOINT}/resume/{quote(job_id, safe='')}.pdf", timeout=60) as r:
            pdf = r.read()
        for attempt in range(3):
            try:
                reply = requests.post(f"https://api.telegram.org/bot{token}/sendDocument", timeout=60,
                                      data={"chat_id": chat, "caption": f"📎 {title}"[:1024]},
                                      files={"document": (settings.resume_filename, pdf, "application/pdf")}).json()
                break
            except requests.ConnectionError:
                if attempt == 2:
                    raise
                time.sleep(2 + 3 * attempt)
        if not reply.get("ok"):
            log.warning("autoapply_resume_not_posted", job_id=job_id, error=str(reply.get("description"))[:200])
            return None
        return _post_link(chat, reply["result"]["message_id"]), fingerprint(pdf) in seen.split()
    except Exception as exc:  # noqa: BLE001 - the outcome is told without it
        log.warning("autoapply_resume_not_posted", job_id=job_id, error=_redact(str(exc))[:200])
        return None


def _post_link(chat: object, message_id: int) -> str:
    cid = str(chat)
    return f"https://t.me/c/{cid[4:] if cid.startswith('-100') else cid.lstrip('-')}/{message_id}"


def notify_review(text: str, shots: list[str], review_text: str, job_id: str) -> None:
    """The Applied message, with a link to its review post (what was sent). Without a review
    channel, the pictures go with the message as before."""
    import threading

    def send() -> None:
        try:
            title = re.sub(r"^✅ Applied \([^)]*\): ", "", text.splitlines()[0])  # Easy Apply or an ATS (#290)
            link = post_review(title, shots, review_text)
            if link:
                notify(text + f"\n\n🔎 See what was sent → {link}")
            else:
                notify_photo(text, shots[0] if shots else None)
        except Exception as exc:  # noqa: BLE001
            from src.autoapply.questions import _redact

            log.warning("autoapply_notify_failed", error=_redact(str(exc))[:200])
            notify(text)

    threading.Thread(target=send, daemon=True).start()


def notify_photo(text: str, path: str | None) -> None:
    """A failure on the main bot, with the screenshot taken just before the form was closed
    (what made it stop). Text only if there is no picture or it can't be sent."""
    import os
    import threading
    from pathlib import Path as _P

    def send() -> None:
        try:
            token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
            if token and chat and path and _P(path).exists():
                body = _main_bot("sendPhoto", timeout=30, photo=path, data={"chat_id": chat, "caption": text[:1024]})
                if body.get("ok"):
                    return
                log.warning("autoapply_photo_refused", error=str(body.get("description"))[:200])
            notify(text)
        except Exception as exc:  # noqa: BLE001
            from src.autoapply.questions import _redact

            log.warning("autoapply_notify_failed", error=_redact(str(exc))[:200])
            notify(text)

    threading.Thread(target=send, daemon=True).start()


def plain(text: object) -> str:
    from src.match_status import plain as _plain

    return _plain(text)


def when():
    from src.match_status import when as _when

    return _when()


#: After the résumé link when the form's own file could not be read back.
UNCHECKED = " (the file in the form could not be compared)"


def tell(job_id: str, status: str, fallback: str | None, *, title: str = "", shots: list[str] | None = None,
         review_text: str = "", photo: str | None = None, resume: str | None = None) -> None:
    """An outcome, shown on the job's own match message (#323): ``status`` replaces its status
    line. What was sent (``shots``, ``review_text``) or the failure's screenshot (``photo``) goes
    to the review channel, linked from the line. Only when the match message can't be edited is
    ``fallback`` sent as a new message, as before (None: nothing to send). Never raises.

    ``resume`` (the outcome's résumé check, "" when it said nothing): the job was applied to, and the
    PDF it went with is posted and linked too."""
    import threading

    from src import match_status

    def send() -> None:
        link = pdf = None
        sent = bool(shots or review_text)
        try:
            pics = list(shots or []) or ([photo] if photo else [])
            if pics or review_text:
                link = post_review(title, pics, review_text)
            pdf = post_resume(job_id, title, resume) if resume is not None else None
            word = "What was sent" if sent else "Screenshot"
            if match_status.set_status(job_id, status + (f"\n🔎 [{word}]({link})" if link else "")
                                       + (f"\n📎 [Résumé sent]({pdf[0]})" + ("" if pdf[1] else UNCHECKED) if pdf else "")):
                return
        except Exception as exc:  # noqa: BLE001
            from src.autoapply.questions import _redact

            log.warning("match_status_failed", job_id=job_id, error=_redact(str(exc))[:200])
        if fallback is None:
            return
        after = f"\n📎 Résumé sent → {pdf[0]}" + ("" if pdf[1] else UNCHECKED) if pdf else ""
        if link:
            notify(fallback + f"\n\n🔎 {'See what was sent' if sent else 'Screenshot'} → {link}" + after)
        elif photo or shots:
            _photo_now(fallback + after, photo or (shots or [None])[0])
        else:
            notify(fallback + after)

    threading.Thread(target=send, daemon=True).start()


def _photo_now(text: str, path: str | None) -> None:
    """``notify_photo`` without its own thread."""
    import os
    from pathlib import Path as _P

    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    try:
        if token and chat and path and _P(path).exists():
            body = _main_bot("sendPhoto", timeout=30, photo=path, data={"chat_id": chat, "caption": text[:1024]})
            if body.get("ok"):
                return
    except Exception:  # noqa: BLE001
        pass
    notify(text)


def done_ids(done: list[dict]) -> set[str]:
    return {d["job_id"] for d in done}


def next_fresh_start(now: float | None = None) -> float | None:
    """When the next fresh (hourly) slot begins, as a timestamp; None without fresh runs."""
    import time as _time

    every = int(cfg().every_minutes) * 60
    t = (now if now is not None else _time.time())
    start = (int(t // every) + 1) * every
    for k in range(len(cfg().get("schedule") or ["fresh"]) + 1):
        if mode_now(start + k * every + 1) == "fresh":
            return float(start + k * every)
    return None


def mode_now(at: float | None = None) -> str:
    """Which run this half-hour slot is: ``autoapply.schedule`` in turn ("fresh": posted in
    the last hour; "backlog": any age, the same search and filters). [fresh, backlog] runs
    fresh every hour and backlog in the half-hours between."""
    import time as _time

    order = [str(m) for m in (cfg().get("schedule") or ["fresh"])] or ["fresh"]
    slot = int((at if at is not None else _time.time()) // (int(cfg().every_minutes) * 60))
    return order[slot % len(order)]


def find_jobs(context, mode: str = "fresh", seconds: int | None = None,
              also: tuple[str, int] | None = None, known: set[str] | None = None) -> Path | None:
    """The search term's Easy Apply postings, read in the Job Bot Edge: the last hour for a
    fresh run, any age for a backlog run.

    LinkedIn throttles the pipeline's plain-Python scrape (429) but not a real
    browser, so the bot finds its jobs here and hands them to the pipeline.

    ``also``: a second term of this fresh run and how far back it looks (``rhythm.next_term``); jobs in
    ``known`` or already found are not opened again for it.
    """
    from src.autoapply import edge
    from src.autoapply.discover import discover, write

    c = cfg()
    if mode == "backlog":
        return find_backlog(context)
    page = edge.new_tab(context)
    try:
        rows = discover(page, str(c.search_term), c.get("location"),
                        seconds or int(c.get("posted_within_minutes", 60)) * 60,
                        max_jobs=int(c.get("max_found_per_run", 40)), log=log.info)
        if also:
            seen = {linkedin_id(str(r["id"])) for r in rows} | (known or set())
            more = discover(page, also[0], c.get("location"), also[1],
                            max_jobs=int(c.get("max_found_per_run", 40)), log=log.info, skip=seen)
            log.info("autoapply_found_also", term=also[0], hours=round(also[1] / 3600, 1), jobs=len(more))
            rows += more
    finally:
        edge.release(page)
    log.info("autoapply_found", jobs=len(rows))
    return write(rows, ROOT / "data" / "autoapply" / "found.json")


#: LinkedIn ids the pipeline has seen, held for the life of the loop process,
#: and the newest scraped_at among them (_known_linkedin).
_seen_memo: dict = {}


def _known_linkedin() -> tuple[set[str], set[str]]:
    """(every LinkedIn job id the pipeline has seen, those of them that are matches still
    pending) as bare LinkedIn ids."""
    from sqlalchemy import select

    from src.state.db import session_scope
    from src.state.models import AllJobs, Applied

    from datetime import timedelta

    with session_scope() as s:
        # Every LinkedIn id ever seen only grows, and the loop process lives
        # all day: keep it in memory and read only rows scraped since the
        # newest held, less an overlap for runs still committing (#201).
        since = _seen_memo.get("newest")
        q = select(AllJobs.job_id, AllJobs.scraped_at).where(AllJobs.site == "linkedin")
        if since is not None:
            q = q.where(AllJobs.scraped_at >= since - timedelta(hours=3))
        held = _seen_memo.setdefault("ids", set())
        for job_id, scraped in s.execute(q):
            held.add(linkedin_id(job_id))
            if scraped and (_seen_memo.get("newest") is None or scraped > _seen_memo["newest"]):
                _seen_memo["newest"] = scraped
        seen = set(held)
        pending = {linkedin_id(j) for (j,) in s.execute(
            select(Applied.job_id).join(AllJobs, AllJobs.job_id == Applied.job_id)
            .where(AllJobs.site == "linkedin", Applied.user_status == "pending"))}
    return seen - {""}, pending - {""}


def find_backlog(context) -> Path:
    """The backlog run: older Easy Apply postings for the main search terms.

    Jobs already seen are dropped from LinkedIn's list before any is opened; the list is
    paged deeper until ``backlog_new_per_run`` new ones are found. A term whose list runs
    out rests until tomorrow and the next main term (``backlog_terms``) takes over. Matches
    the pipeline already scored but the bot never tried (pending, seen in these lists) are
    kept too, without being scored again. Writes found.json and found_known.json.
    """
    from src.autoapply import edge
    from src.autoapply.discover import discover_unseen, write

    c = cfg()
    terms = [str(t) for t in (c.get("backlog_terms") or [c.search_term])]
    want = int(c.get("backlog_new_per_run", 20))
    state = load_state()
    bk = state.setdefault("backlog", {"term": 0, "rested": {}})
    today = now_local().strftime("%Y-%m-%d")
    seen, pending = _known_linkedin()
    tried = {linkedin_id(j) for j in state.get("tried", {})}
    skip = seen | tried
    rows: list[dict] = []
    known: set[str] = set()
    page = edge.new_tab(context)
    try:
        first = int(bk.get("term", 0)) % len(terms)
        for k in range(len(terms)):
            i = (first + k) % len(terms)
            term = terms[i]
            if bk.get("rested", {}).get(term) == today:
                continue  # ran out today: new postings tomorrow
            got = discover_unseen(page, term, c.get("location"), skip=skip | {r["id"].removeprefix("li-") for r in rows},
                                  want=want - len(rows), max_pages=int(c.get("backlog_max_pages", 30)), log=log.info,
                                  seconds=int(float(c.get("backlog_max_age_days") or 0) * 86400) or None)
            rows += got["rows"]
            known |= (set(got["listed"]) & pending) - tried
            bk["term"] = i
            if got["exhausted"]:
                bk.setdefault("rested", {})[term] = today
                bk["term"] = (i + 1) % len(terms)
                log.info("autoapply_backlog_term_done", term=term)
            if len(rows) >= want:
                break
    finally:
        edge.release(page)
        save_state({**load_state(), "backlog": bk})
    log.info("autoapply_found", jobs=len(rows), known_matches=len(known), mode="backlog")
    write([{"id": f"li-{j}"} for j in sorted(known)], ROOT / "data" / "autoapply" / "found_known.json")
    return write(rows, ROOT / "data" / "autoapply" / "found.json")


def run_pipeline(jobs_file: Path | None = None, mode: str = "fresh") -> None:
    """Score and tailor this run's jobs, as a normal pipeline run would.

    With ``jobs_file`` (found in Edge) nothing is scraped; without it the pipeline
    scrapes the term itself (LinkedIn, Easy Apply, last hour).
    """
    out = ROOT / "data" / "logs" / "autoapply-pipeline.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a") as fh:
        fh.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M} =====\n")
        fh.flush()
        hours = 24 * 30 if mode == "backlog" else max(1, -(-int(cfg().get("posted_within_minutes", 60)) // 60))
        args = [sys.executable, "-m", "src.main", "--term", str(cfg().search_term), "--hours-old", str(hours)]
        if bool(cfg().get("ignore_applicants", True)):
            args.append("--ignore-applicants")  # applying costs nothing: a crowded posting still counts
        if jobs_file is not None:
            args += ["--jobs-file", str(jobs_file)]
        elif bool(cfg().get("easy_apply_only", True)):
            args.append("--easy-apply")  # LinkedIn's Easy Apply postings only: for this bot, never other runs
        import os

        # Its matches' PDFs go into the endpoint's cache: the upload reuses them, no re-render.
        env = {**os.environ, "JOBBOT_CACHE_RENDERS": "1"}
        subprocess.run(args, env=env,
                       cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, timeout=40 * 60, check=False)


RETRY_STATUSES = ("skipped", "error")

#: Errors that say nothing about the job: the laptop is offline, or Edge has closed.
_NOT_THE_JOB = re.compile(r"net::ERR_(NAME_NOT_RESOLVED|INTERNET_DISCONNECTED|NETWORK_CHANGED|NETWORK_IO_SUSPENDED|"
                          r"ADDRESS_UNREACHABLE|CONNECTION_\w+|TIMED_OUT|PROXY_\w+)|has been closed|Connection closed|"
                          r"the site is down")


def not_the_jobs_fault(detail: str | None) -> bool:
    """True for an error from the laptop or browser, not the job's form."""
    return bool(_NOT_THE_JOB.search(detail or ""))
MAX_ATTEMPTS = 3


#: A job waits for an answer this long; an advert is mostly closed by then.
WAIT_DAYS = 21


def leave_waiting(state: dict, now: datetime, gone=lambda job_id, job: None) -> dict[str, str]:
    """Take off the waiting list what no run will ever pick up (#472): jobs that have their final result, those that
    waited ``WAIT_DAYS``, and those ``gone(job_id, job)`` gives a reason for. Returns {job: reason}; kept in ``left_waiting``."""
    waiting, tried, out = state.setdefault("waiting", {}), state.setdefault("tried", {}), {}
    for job_id, w in list(waiting.items()):
        try:
            since = datetime.fromisoformat(w.get("since") or "")
            since = since if since.tzinfo else since.replace(tzinfo=now.tzinfo)
        except ValueError:
            since = now
        rec = tried.get(job_id) or {}
        if rec and (rec.get("status") not in RETRY_STATUSES or int(rec.get("attempts") or 1) >= MAX_ATTEMPTS):
            why = f"finished already: {rec.get('status')}"
        elif now - since > timedelta(days=WAIT_DAYS):
            why = f"waited more than {WAIT_DAYS} days"
            tried.setdefault(job_id, {"status": "waited_too_long", "at": now.isoformat(), "last": now.isoformat(),
                                      "role": w["job"].get("role"), "company": w["job"].get("company")})
        else:
            why = gone(job_id, w["job"])
        if why:
            waiting.pop(job_id)
            state.setdefault("left_waiting", {})[job_id] = {"why": why, "at": now.isoformat()}
            out[job_id] = why
    if out:
        log.info("waiting_list_left", jobs=len(out), why=sorted(set(out.values())))
    return out


def answered_waiting(waiting: dict, tried: dict) -> tuple[list[dict], set[str]]:
    """The waiting jobs whose every question is answered, and the ids :func:`retry_failed` leaves
    alone: those jobs, and the ones still waiting. One that failed first and waits since was tried
    again on every run, 5-6 times a day, with its question still open (2026-12-26)."""
    from src.autoapply import questions

    held = {j for j, w in waiting.items() if questions.unanswered(w["questions"])}
    ready = [w["job"] for j, w in waiting.items()
             if j not in held and (j not in tried or tried[j].get("status") in RETRY_STATUSES)]
    return ready, held | {j["job_id"] for j in ready}


def retry_failed(tried: dict, now: datetime) -> list[dict]:
    """Jobs a failure stopped, to try again: fewer than 3 tries, first tried under a day ago."""
    out = []
    for job_id, rec in tried.items():
        if rec.get("status") not in RETRY_STATUSES or int(rec.get("attempts") or 1) >= MAX_ATTEMPTS:
            continue
        try:
            first = datetime.fromisoformat(rec.get("at") or "")
        except ValueError:
            continue
        if first.tzinfo is None:
            first = first.replace(tzinfo=now.tzinfo)
        if now - first > timedelta(hours=24):
            continue
        out.append({"job_id": job_id, "url": f"https://www.linkedin.com/jobs/view/{linkedin_id(job_id)}/",
                    "role": rec.get("role") or "", "company": rec.get("company") or ""})
    return out


def prefetch_resumes(job_ids: list[str]) -> dict:
    """Render each job's tailored PDF in the background, in order; an Event per job is set
    when its PDF is in the endpoint's cache (or the attempt failed: the upload retries)."""
    import threading

    from src.autoapply.linkedin import ENDPOINT, _forward

    ready = {j: threading.Event() for j in job_ids}

    def work() -> None:
        for j in job_ids:
            try:
                started = datetime.now()
                r = _forward({"url": f"{ENDPOINT}/resume/{quote(j, safe='')}.pdf", "blob": True})
                log.info("autoapply_resume_ready", job_id=j, status=r.get("status"),
                         seconds=round((datetime.now() - started).total_seconds(), 1))
            except Exception as exc:  # noqa: BLE001
                log.warning("autoapply_resume_prefetch_failed", job_id=j, error=str(exc)[:200])
            finally:
                ready[j].set()

    threading.Thread(target=work, daemon=True).start()
    return ready


def posted_time(posted_at: datetime | None, scraped_at: datetime | None, built_at: datetime | None) -> datetime | None:
    """When a match was posted, as near as known. LinkedIn gives a date only (stored as midnight,
    2026-12-18: every one "9-11 h old" when found): then when the bot first saw it, which a fresh
    search does within its window of the posting."""
    if posted_at is not None and (posted_at.hour, posted_at.minute, posted_at.second) != (0, 0, 0):
        return posted_at
    return scraped_at or built_at or posted_at


def fresh_queue_hours() -> float:
    """``autoapply.fresh_queue_hours``: fresh matches wait in one queue, newest posting first, until
    applied or this old (operator, 2026-12-18: 30 fresh applications a day, the newest first). 0: off,
    each fresh run applies only its own matches."""
    return float(cfg().get("fresh_queue_hours") or 0)


def merge_fresh_queue(queue: list[dict], new: list[dict], skip: set[str], now: datetime,
                      hours: float) -> list[dict]:
    """The fresh queue with this search's matches added: none tried or waiting, none posted more than
    ``hours`` ago, newest posting first (score breaks a tie)."""
    seen: dict[str, dict] = {}
    for j in [*queue, *new]:
        if j["job_id"] in skip:
            continue
        seen[j["job_id"]] = {**seen.get(j["job_id"], {}), **j}
    keep = []
    for j in seen.values():
        try:
            posted = datetime.fromisoformat(j.get("posted") or "")
        except ValueError:
            posted = None
        if posted is not None and posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        if posted is not None and now - posted > timedelta(hours=hours):
            continue  # too old now: newer postings are the better chance
        keep.append((posted or now, float(j.get("score") or 0), j))
    keep.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [j for *_k, j in keep]


def candidates(tried: dict, since: datetime | None = None, ids: set[str] | None = None) -> list[dict]:
    """LinkedIn matches built since ``since`` (this run's scrape of the search term), or --
    a backlog run -- the matches among ``ids`` (what its search found) whenever built;
    not tried before, best first. Easy Apply is checked on each job's page."""
    from sqlalchemy import select

    from src.state.db import session_scope
    from src.state.models import AllJobs, Applied

    since = since or datetime.now(timezone.utc) - timedelta(hours=float(cfg().max_match_age_hours))
    musts = [str(m).lower() for m in cfg().title_must_contain]
    with session_scope() as s:
        rows = s.execute(
            select(Applied.job_id, Applied.final_score, Applied.built_at, AllJobs.role, AllJobs.company,
                   AllJobs.job_url, AllJobs.site, AllJobs.location, AllJobs.posted_at, AllJobs.scraped_at)
            .join(AllJobs, AllJobs.job_id == Applied.job_id)
            .where(AllJobs.site == "linkedin", Applied.user_status == "pending",
                   Applied.job_id.in_(sorted(ids)) if ids is not None else Applied.built_at >= since)
            .order_by(Applied.final_score.desc().nullslast(), Applied.built_at.desc())
        ).all()
    out = []
    for r in rows:
        if r.job_id in tried or not r.job_url:
            continue
        if musts and not any(m in (r.role or "").lower() for m in musts):
            continue
        from src.atsapply.sites import in_china

        if in_china(getattr(r, "location", None)):
            continue  # jobs in mainland China are skipped (operator, 2026-12-10)
        posted = posted_time(r.posted_at, r.scraped_at, r.built_at)
        out.append({"job_id": r.job_id, "role": r.role, "company": r.company, "url": r.job_url,
                    "score": r.final_score, "posted": posted.isoformat() if posted else None})
    return out


def advert_prints(job_ids: list[str]) -> dict[str, tuple[str, str]]:
    """job_id -> (company, fingerprint of the advert's words). The database makes the fingerprints, so no
    advert is sent here."""
    from sqlalchemy import func, select

    from src.state.db import session_scope
    from src.state.models import AllJobs

    if not job_ids:
        return {}
    words = func.md5(func.lower(func.regexp_replace(AllJobs.jd_text, r"\W+", "", "g")))
    with session_scope() as s:
        rows = s.execute(select(AllJobs.job_id, AllJobs.company, words)
                         .where(AllJobs.job_id.in_(job_ids), func.length(AllJobs.jd_text) > 300)).all()
    return {j: ((c or "").strip().lower(), p) for j, c, p in rows if p}


def without_repeats(jobs: list[dict], tried: dict, days: int = 30) -> list[dict]:
    """One application per advert: a company posts the same text again under other ids and titles, and
    eight of them were applied to (#434). The first in line is kept, or none when one was sent within
    ``days``."""
    since = (now_local() - timedelta(days=days)).isoformat()
    sent = [j for j, r in tried.items() if r.get("status") == "applied" and (r.get("at") or "") >= since]
    try:
        prints = advert_prints([j["job_id"] for j in jobs] + sent if jobs else [])
    except Exception as exc:  # noqa: BLE001 - a check that fails holds no job back
        log.warning("autoapply_repeats_unchecked", error=type(exc).__name__)
        return jobs
    seen = {prints[j] for j in sent if j in prints}
    keep = []
    for j in jobs:
        mark = prints.get(j["job_id"])
        if mark is not None and mark in seen:
            log.info("autoapply_same_advert", job_id=j["job_id"], company=j.get("company"), role=j.get("role"))
            continue
        if mark is not None:
            seen.add(mark)
        keep.append(j)
    return keep


def only_targets(jobs: list[dict], state: dict, *, dry: bool = False) -> list[dict]:
    """The jobs of the kinds the operator is after (``src.target_jobs``, #434). The others are recorded, so
    each is judged once, and their match message says why. ``autoapply.targets_only: false``: all of them."""
    if not jobs or not bool(cfg().get("targets_only", False)):
        return jobs
    from sqlalchemy import select

    from src.state.db import session_scope
    from src.state.models import AllJobs
    from src.target_jobs import kind, near

    rules = settings.target_jobs
    with session_scope() as s:
        text = dict(s.execute(select(AllJobs.job_id, AllJobs.jd_text)
                              .where(AllJobs.job_id.in_([j["job_id"] for j in jobs]))).tuples().all())
    keep = []
    for j in jobs:
        advert = text.get(j["job_id"])
        found = kind(j.get("role"), advert, rules) or ("near" if near(j.get("role"), advert, rules) else None)
        if found:
            keep.append({**j, "kind": found})
            continue
        log.info("autoapply_not_target", job_id=j["job_id"], company=j.get("company"), role=j.get("role"))
        if dry:
            continue
        at = now_local().isoformat()
        state.setdefault("tried", {})[j["job_id"]] = {"status": "not_target", "at": at, "last": at, "role": j.get("role"),
                                                      "company": j.get("company"), "detail": "not a target role"}
        tell(j["job_id"], "🚫 Job Bot didn't apply: not a data, DevOps, cloud, AI, Python or full stack job", None)
    if len(keep) < len(jobs) and not dry:
        save_state(state)
    return keep


def matched_before(tried: dict, found: Path, have: set[str]) -> list[dict]:
    """Jobs a fresh search showed that another run (the cloud's, usually) had already matched: the
    pipeline calls them duplicates and builds nothing, so they were never applied to (#434). They count
    as posted now, as any job this search finds with a date only."""
    ids = {f"linkedin-{r['id']}" for r in json.loads(found.read_text())} - have
    now = datetime.now(timezone.utc).isoformat()
    jobs = [{**j, "posted": now} for j in candidates(tried, ids=ids)] if ids else []
    if jobs:
        log.info("autoapply_matched_before", jobs=len(jobs))
    return jobs


def linkedin_id(job_id: str, url: str | None = "") -> str:
    import re

    m = re.search(r"(\d{8,12})", f"{job_id} {url or ''}")
    return m.group(1) if m else ""


def _defaults_text(defaults: list[str]) -> str:
    if not defaults:
        return ""
    return ("\n\nAnswered by default (no stored answer; tell me if any is wrong):\n"
            + "\n".join("• " + d for d in defaults[:10]))


def mark_applied(job_id: str) -> None:
    from src.state.db import session_scope
    from src.state.job_status import set_job_status

    with session_scope() as s:
        set_job_status(s, job_id, "applied")


def run_once(*, dry_run: bool | None = None, force: bool = False, pipeline: bool | None = None,
             mode: str | None = None) -> dict:
    """One run. ``force`` ignores the window and ``enabled`` (for a manual try)."""
    from src.autoapply import edge
    from src.autoapply.linkedin import easy_apply

    c = cfg()
    dry = bool(c.dry_run) if dry_run is None else dry_run
    local = now_local()
    day = local.strftime("%Y-%m-%d")
    if not force and not (bool(c.enabled) or dry):
        return {"ran": False, "why": "autoapply.enabled is false"}
    if not force and not in_window(local):
        return {"ran": False, "why": "outside working hours"}
    state = load_state()
    cap = int(c.get("max_per_day") or 0)  # 0: no cap
    if rhythm.enabled(c):
        # Today's plan (#252): its own hours, breaks and cap, different every day.
        known = bool(state.get("plans", {}).get(day))
        plan = rhythm.todays_plan(state, local, c)
        if not known:
            save_state(state)
            log.info("autoapply_plan", **plan)
        if not force:
            ok, why = rhythm.allowed(plan, local)
            if not ok:
                return {"ran": False, "why": why}
        if plan.get("cap"):
            cap = min(cap, int(plan["cap"])) if cap else int(plan["cap"])
    if not dry and cap and applied_today(state, day) >= cap:
        return {"ran": False, "why": "daily cap reached"}
    paused = state.get("paused_until")
    if not force and paused and local < datetime.fromisoformat(paused):
        return {"ran": False, "why": f"paused (LinkedIn rate limit) until {paused[11:16]}"}
    if mode is None:
        if rhythm.enabled(c):
            # The newest-postings search when it is due (about hourly, varied), else the backlog.
            order = [str(m) for m in (c.get("schedule") or ["fresh"])]
            mode = "fresh" if "backlog" not in order or rhythm.fresh_due(state, local, c) else "backlog"
            if mode == "backlog" and local.strftime("%H:%M") < str(c.get("backlog_from") or "00:00"):
                mode = "fresh"  # older postings only fill what the day's new ones left of the cap
        else:
            mode = mode_now()
    # A backlog that yielded to the hourly run picks up where it stopped (no new search).
    if mode == "backlog" and state.get("backlog_queue"):
        mode = "resume"
    deadline = None
    queued = mode == "fresh" and fresh_queue_hours() > 0
    yielded = False
    if mode in ("backlog", "resume"):
        deadline = rhythm.next_fresh_at(state, c) if rhythm.enabled(c) else next_fresh_start()

    try:
        # A Job Bot Edge that stopped navigating (it happens after long sessions) is restarted first.
        with edge.attached() as context:
            stuck = not edge.healthy(context)
        if stuck:
            log.warning("autoapply_edge_restart", why="a new tab did not navigate")
            edge.restart()

        since, found = None, None
        if mode != "resume" and (bool(c.run_pipeline_first) if pipeline is None else pipeline):
            log.info("autoapply_pipeline_start", term=str(c.search_term), mode=mode)
            since = datetime.now(timezone.utc) - timedelta(minutes=1)
            found = None
            if str(c.get("find_jobs_in", "edge")) == "edge":
                with edge.attached() as context:
                    try:
                        window = None
                        if mode == "fresh" and rhythm.enabled(c):
                            # Back to the last fresh search: a break or a long gap misses no posting.
                            window = rhythm.fresh_window_seconds(state, local, c)
                        also = rhythm.next_term(state, local, c) if mode == "fresh" and rhythm.enabled(c) else None
                        found = find_jobs(context, mode, window, also,
                                          {linkedin_id(j) for j in [*state.get("tried", {}), *state.get("waiting", {})]})
                        if mode == "fresh" and rhythm.enabled(c):
                            rhythm.fresh_started(state, local, c)
                            if also:
                                rhythm.term_searched(state, also[0], local)
                            save_state(state)
                    except Exception as exc:  # noqa: BLE001
                        from src.autoapply.discover import RateLimited

                        if isinstance(exc, RateLimited):
                            pause(state, str(exc), local + timedelta(hours=2))
                            return {"ran": False, "why": f"paused: {exc}"}
                        raise
            run_pipeline(found, mode)  # this run's jobs, scored and tailored
            state["backlog"] = load_state().get("backlog", state.get("backlog", {}))  # where the backlog got to

        # Answers given on the questions bot since the last run (the endpoint polls too).
        from src.autoapply import questions, reader

        questions.resolve_known()  # waiting questions a newer rule or answer settles
        questions.answer_later()  # and those asked while the free AIs were used up
        # Dry runs keep their own list: each one moves to a new job, and none blocks a real apply later.
        tried = {**state.get("tried", {}), **(state.get("dry_tried", {}) if dry else {})}
        done = []
        with edge.attached() as context:
            page = edge.new_tab(context)
            try:
                # This run's scrape of the search term (last hour), matched and tailored by the
                # pipeline: every one with an Easy Apply button is applied to, up to the daily cap.
                found_ids = None
                if mode == "backlog" and found is not None:
                    found_ids = {f"linkedin-{r['id']}" for r in json.loads(found.read_text())}
                    known = ROOT / "data" / "autoapply" / "found_known.json"
                    if known.exists():  # earlier matches these searches showed, never tried
                        found_ids |= {f"linkedin-{r['id']}" for r in json.loads(known.read_text())}
                if mode == "resume":
                    jobs = [j for j in state.get("backlog_queue", []) if j["job_id"] not in tried]
                    state["backlog_queue"] = []
                    save_state(state)
                else:
                    jobs = candidates(tried, since=since, ids=found_ids)
                    if mode == "fresh" and found is not None:
                        jobs += matched_before(tried, found, {j["job_id"] for j in jobs})
                    jobs = only_targets(jobs, state, dry=dry)
                # Jobs that waited for answers come first once every question of theirs is answered.
                waiting = state.setdefault("waiting", {})
                if queued:
                    # One queue across fresh searches, newest posting first: a search's matches not
                    # reached before the next search wait, instead of being dropped (2026-12-18).
                    jobs = merge_fresh_queue(state.get("fresh_queue", []), jobs, set(tried) | set(waiting),
                                             datetime.now(timezone.utc), fresh_queue_hours())
                    state["fresh_queue"] = jobs
                    save_state(state)
                    if rhythm.enabled(c):
                        deadline = rhythm.next_fresh_at(state, c)
                if not dry:
                    leave_waiting(state, local)
                ready_again, held = answered_waiting(waiting, tried)
                # Jobs a bot failure stopped (since fixed, often) are tried again: 3 tries, within a day.
                retry = [] if dry else [j for j in retry_failed(state.get("tried", {}), local) if j["job_id"] not in held]
                first = ready_again + retry
                jobs = first + [j for j in jobs if j["job_id"] not in {r["job_id"] for r in first}
                                and j["job_id"] not in waiting]
                if rhythm.enabled(c) and mode != "resume" and not queued:
                    # Best first, but close scores in random order: not the same order every time.
                    jobs = first + rhythm.shuffle_close_scores(jobs[len(first):], c)
                jobs = first + without_repeats(jobs[len(first):], state.get("tried", {}))
                log.info("autoapply_candidates", matched=len(jobs), answered_waiting=len(ready_again),
                         retrying=len(retry))
                if not jobs:
                    return {"ran": True, "applied": 0, "why": "no LinkedIn match in this run's scrape"}
                ready = prefetch_resumes([j["job_id"] for j in jobs])
                answered_now: set[str] = set()  # jobs whose questions were answered on the spot: tried again this run
                for n, job in enumerate(jobs):
                    if n and rhythm.enabled(c) and not dry:
                        # A pause between applications, not back to back; cut short when the
                        # fresh search is due (the backlog then yields just below).
                        wait = rhythm.pause_between_seconds(c)
                        if deadline:
                            wait = min(wait, max(0.0, deadline - datetime.now().timestamp()))
                        time.sleep(wait)
                    if deadline and datetime.now().timestamp() >= deadline:
                        # The hourly (fresh) run is due: the backlog yields between applications,
                        # never inside one, and keeps the rest for right after it. A queued fresh
                        # run yields too: the next search's newer postings go ahead of the rest.
                        left = [j for j in jobs[n:] if j["job_id"] not in done_ids(done)]
                        if queued:
                            state["fresh_queue"] = left
                            yielded = True
                            save_state(state)
                            log.info("autoapply_fresh_yields", left=len(left))
                            break
                        state["backlog_queue"] = left
                        save_state(state)
                        log.info("autoapply_backlog_yields", left=len(state["backlog_queue"]))
                        break
                    # Its tailored PDF is rendered before LinkedIn is opened, never while the
                    # resume step waits (a render takes ~30 s); the next job's renders meanwhile.
                    ready[job["job_id"]].wait(timeout=180)
                    filled = len([d for d in done if d["status"] in ("applied", "dry_run")])
                    if int(c.per_run) and filled >= int(c.per_run):
                        break
                    if not dry and cap and applied_today(state, day) >= cap:
                        break
                    try:
                        outcome = easy_apply(page, job["job_id"], job["url"], dry_run=dry, log=log, job=job)
                    except Exception as exc:  # noqa: BLE001 - one job must not stop the run
                        from src.autoapply.linkedin import Outcome, other_job, submitted
                        outcome = Outcome("error", str(exc)[:200])
                        # An error after Submit (LinkedIn redrawing the page) is still a sent application.
                        if not dry and not other_job(page, job["url"]) and submitted(page):
                            outcome = Outcome("applied", "Easy Apply submitted (confirmed on the job page)")
                        else:
                            from src.autoapply.linkedin import record_failure
                            try:
                                outcome.screenshot = record_failure(page, job["job_id"], "exception", str(exc)[:500],
                                                                    job_url=job["url"])
                            except Exception:  # noqa: BLE001
                                pass
                    log.info("autoapply_outcome", job_id=job["job_id"], status=outcome.status, detail=outcome.detail)
                    if outcome.status == "error" and not_the_jobs_fault(outcome.detail):
                        # No internet, or Edge gone: every job after this one would fail the
                        # same way. Stop the run without using up a try; the next run (with a
                        # fresh Edge) starts again from here (2026-12-03: a one-hour outage
                        # used up all three tries of 24 matched jobs).
                        log.warning("autoapply_stopped_offline", job_id=job["job_id"], detail=outcome.detail[:120])
                        done.append({**job, "status": "offline", "detail": outcome.detail})
                        break
                    if outcome.status == "rate_limited":
                        tomorrow = (local + timedelta(days=1)).replace(hour=int(c.hours[0]), minute=0, second=0, microsecond=0)
                        pause(state, outcome.detail, tomorrow)
                        break
                    if outcome.status == "waiting" and (bot := next((x for x in outcome.questions if asks_who_applies(x)), None)):
                        outcome.status, outcome.detail = "bot_check", bot[:200]  # theirs to finish by hand, never asked
                    if outcome.status == "waiting" and (again := questions.answered_before(outcome.asks, job)):
                        # Answered already, asked again: the answer didn't go in; never asked twice.
                        outcome.status = "error"
                        outcome.detail = "a known answer didn't go in: " + "; ".join(q[:80] for q in again[:3])
                    if outcome.status == "waiting" and reader.on():
                        # Answered from the facts, or for this job alone; what is left holds it (#443).
                        asked_all, outcome.asks = outcome.asks, reader.handle(outcome.asks, job)
                        outcome.questions = [a.get("question") or "" for a in outcome.asks]
                        if asked_all and not outcome.asks:
                            log.info("autoapply_all_read", job_id=job["job_id"], questions=len(asked_all))
                    if outcome.status == "waiting" and outcome.asks and not any((a.get("question") or "").strip() for a in outcome.asks):
                        # Nothing to ask: waiting would count as answered and try it for ever.
                        outcome.status, outcome.detail = "error", "a question without its text couldn't be asked"
                    if outcome.status == "waiting":
                        # Unapplied until answered: not "tried", so a later run applies it.
                        qids = questions.ask(outcome.asks, job)
                        if questions.unanswered(qids):  # nothing could answer these: the operator is asked
                            tell(job["job_id"], "❓ Job Bot (Easy Apply) is waiting on your answer on the questions bot:\n"
                                 + "\n".join("• " + plain(q[:120]) for q in outcome.questions[:5]),
                                 f"⚠️ Not applied yet: {job['company']} — {job['role']}\nNo answer found for:\n"
                                 + "\n".join("• " + q[:120] for q in outcome.questions[:5])
                                 + f"\nAnswer it on the questions bot.\n{job['url']}", photo=outcome.screenshot)
                        state.setdefault("waiting", {})[job["job_id"]] = {"job": job, "questions": qids,
                                                                         "since": local.isoformat()}
                        done.append({**job, "status": "waiting", "detail": outcome.detail})
                        save_state(state)
                        if not questions.unanswered(qids) and job["job_id"] not in answered_now:
                            # Every question answered on the spot: applied again before this run ends,
                            # not left for the next run (once; a repeat ask is an error above).
                            answered_now.add(job["job_id"])
                            jobs.append(job)
                        continue
                    state.get("waiting", {}).pop(job["job_id"], None)
                    before = state.get("dry_tried" if dry else "tried", {}).get(job["job_id"], {})
                    record = {"status": outcome.status, "detail": outcome.detail, "at": before.get("at") or local.isoformat(),
                              "attempts": int(before.get("attempts") or 0) + 1, "last": local.isoformat(),
                              "role": job["role"], "company": job["company"], "screenshot": outcome.screenshot,
                              "questions": outcome.questions, "resume": getattr(outcome, "resume", "")}
                    state.setdefault("dry_tried" if dry else "tried", {})[job["job_id"]] = record
                    done.append({**job, **record})
                    title = f"{job['company']} — {job['role']}"
                    why = plain(outcome.detail)
                    again = outcome.status in RETRY_STATUSES and record["attempts"] < MAX_ATTEMPTS
                    shot = dict(title=f"Easy Apply: {title}", photo=outcome.screenshot)
                    if outcome.status == "applied":
                        mark_applied(job["job_id"])
                        today = state.setdefault("days", {}).setdefault(day, {"applied": 0})
                        today["applied"] = int(today.get("applied", 0)) + 1
                        defaults = _defaults_text(outcome.defaults)
                        text = (f"✅ Applied (Easy Apply): {title}\n{job['url']}"
                                + (f"\nPosted {outcome.posted}" if outcome.posted else "")
                                + f"\nApplied today: {today['applied']}"
                                + (f"/{cap}" if cap else "")
                                + defaults)
                        wrong = "\n⚠️ The résumé LinkedIn holds for it is not this job's tailored one" \
                            if (outcome.resume or "").startswith("wrong") else ""
                        text += wrong
                        tell(job["job_id"], f"✅ Applied by Job Bot (Easy Apply), {when()}" + wrong
                             + (f"\n{plain(defaults)}" if defaults else ""),
                             text, title=f"Applied (Easy Apply): {title}", shots=outcome.review,
                             review_text=outcome.review_text, resume=outcome.resume or "",
                             photo=None if (outcome.review or outcome.review_text) else outcome.screenshot)
                    elif outcome.status == "dry_run":
                        notify(f"🧪 Dry run, ready to submit: {title}\n{job['url']}\nScreenshot: {outcome.screenshot}"
                               + _defaults_text(outcome.defaults))
                    elif outcome.status == "login":
                        notify("🔒 LinkedIn wants you to log in again in the Job Bot Edge:\n"
                               "python -m src.cli.autoapply login")
                        break
                    elif outcome.status == "not_easy_apply":
                        tell(job["job_id"], "✋ Apply by hand: no Easy Apply on LinkedIn", None)
                    elif outcome.status == "bot_check":
                        tell(job["job_id"], f"✋ Apply by hand: Job Bot (Easy Apply) was stopped by a bot-check question:\n• {why}",
                             f"🤖 Not applied: {title}\nStopped by a bot-check question:\n• {outcome.detail}\n"
                             f"Apply by hand if you want it.\n{job['url']}", **shot)
                    elif outcome.status == "closed":
                        tell(job["job_id"], "🚫 Closed: LinkedIn says the job is no longer accepting applications", None)
                    elif outcome.status == "already_applied":
                        tell(job["job_id"], "✅ Already applied on LinkedIn", None)
                    elif outcome.status in RETRY_STATUSES:
                        qs = "\n".join("• " + q for q in outcome.questions[:6]) if outcome.status == "skipped" else ""
                        status = (f"⏳ Job Bot (Easy Apply) will try again (tried {record['attempts']} of {MAX_ATTEMPTS}): {why}"
                                  if again else f"✋ Apply by hand: Job Bot (Easy Apply) couldn't: {why}")
                        head = "⏭" if outcome.status == "skipped" else "⚠"
                        tell(job["job_id"], status + ("\n" + plain(qs) if qs else ""),
                             f"{head} Not applied: {title}\nWhy: {outcome.detail}\n" + (f"{qs}\n" if qs else "")
                             + f"{job['url']}" + _retry_note(record), **shot)
                    save_state(state)
            finally:
                edge.release(page)
                if queued:
                    # Whatever this run reached leaves the queue (an offline stop keeps its job).
                    gone = {d["job_id"] for d in done if d.get("status") != "offline"}
                    state["fresh_queue"] = [j for j in state.get("fresh_queue", []) if j["job_id"] not in gone]
                    save_state(state)
        return {"ran": True, "mode": mode, "dry_run": dry, "yielded": yielded,
                "results": [{k: d[k] for k in ("job_id", "status", "detail")} for d in done]}
    finally:
        if bool(c.get("close_edge_after_run", False)):
            edge.close()
        else:
            edge.rest()  # between runs: one tab, on the LinkedIn home page
