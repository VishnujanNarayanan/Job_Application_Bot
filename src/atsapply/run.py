"""The ATS runner (#290): apply to recent company-site matches, one after another.

    python -m src.cli.atsapply run --force        # apply to the next jobs now (respects dry_run)
    python -m src.cli.atsapply run --job <job_id> # just this job
    python -m src.cli.atsapply loop               # non-stop while the laptop is on

Its own process, Edge (profile, ports) and state, apart from the LinkedIn bot:
both apply at once. The operator's rules: no gaps, no cap, no daily plan. It
applies while there is a recent match (``max_match_age_hours``) on a site it
knows (``sites``) and waits ``idle_minutes`` when there is none.

State (what was tried, and how) is in data/atsapply/state.json (gitignored).
Applied jobs are marked ``applied`` in the database, as the Telegram button does.
Telegram: the same bots as the LinkedIn runner for now (#289 splits them).
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import structlog

from src.atsapply import sites
from src.config import settings

log = structlog.get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data" / "atsapply" / "state.json"
LOCK = ROOT / "data" / "atsapply" / "loop.lock"
HOME = "about:blank"
MAX_ATTEMPTS = 3
#: Tried again (3 tries within a day). Every other outcome is final: closed, needs an
#: account, a CAPTCHA or an emailed code (a person must step in), applied, and
#: "unconfirmed" (Submit was pressed: never sent twice).
RETRY_STATUSES = ("skipped", "error")
LABELS = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workable": "Workable",
          "smartrecruiters": "SmartRecruiters", "keka": "Keka", "bamboohr": "BambooHR", "recruitee": "Recruitee",
          "rippling": "Rippling"}


def cfg():
    return settings.atsapply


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


def use_ats_edge() -> None:
    """Point the Edge driver at the ATS bot's own Edge (profile, ports), never LinkedIn's."""
    from src.autoapply import edge

    edge.use(cfg(), HOME)


def candidates(tried: dict, waiting: dict, *, now: datetime | None = None) -> list[dict]:
    """Pending matches on the known sites, built within ``max_match_age_hours``, newest first."""
    from sqlalchemy import select

    from src.state.db import session_scope
    from src.state.models import AllJobs, Applied

    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=float(cfg().get("max_match_age_hours", 48)))
    kinds = [f"ats:{s}" for s in cfg().get("sites") or []]
    if not kinds:
        return []
    with session_scope() as s:
        rows = s.execute(
            select(Applied.job_id, Applied.final_score, Applied.built_at, AllJobs.role, AllJobs.company,
                   AllJobs.job_url, AllJobs.job_url_direct, AllJobs.site)
            .join(AllJobs, AllJobs.job_id == Applied.job_id)
            .where(AllJobs.site.in_(kinds), Applied.user_status == "pending", Applied.built_at >= since)
            .order_by(Applied.built_at.desc(), Applied.final_score.desc().nullslast())
        ).all()
    return [job_of(r) for r in rows if r.job_id not in tried and r.job_id not in waiting and r.job_url]


def job_of(r) -> dict:
    return {"job_id": r.job_id, "role": r.role or "", "company": r.company or "", "site": r.site,
            "url": r.job_url, "apply_url": sites.apply_url(r.site, r.job_id, r.job_url, r.job_url_direct),
            "score": r.final_score}


def one_job(job_id: str) -> dict | None:
    from sqlalchemy import select

    from src.state.db import session_scope
    from src.state.models import AllJobs, Applied

    with session_scope() as s:
        r = s.execute(
            select(Applied.job_id, Applied.final_score, Applied.built_at, AllJobs.role, AllJobs.company,
                   AllJobs.job_url, AllJobs.job_url_direct, AllJobs.site)
            .join(AllJobs, AllJobs.job_id == Applied.job_id).where(Applied.job_id == job_id)).first()
    return job_of(r) if r else None


def retry_failed(tried: dict, now: datetime) -> list[str]:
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
        if now - first <= timedelta(hours=24):
            out.append(job_id)
    return out


def queue(state: dict, dry: bool) -> list[dict]:
    """What to apply to now: jobs whose questions are all answered, then retries, then new matches."""
    from src.autoapply import questions

    tried = {**state.get("tried", {}), **(state.get("dry_tried", {}) if dry else {})}
    waiting = state.setdefault("waiting", {})
    ready = [w["job"] for j, w in waiting.items() if not questions.unanswered(w["questions"]) and j not in tried]
    retry = [] if dry else [j for j in (one_job(i) for i in retry_failed(state.get("tried", {}), datetime.now().astimezone())) if j]
    first = ready + retry
    seen = {j["job_id"] for j in first}
    still = {j: w for j, w in waiting.items() if j not in seen}
    fresh_tried = {j: r for j, r in tried.items() if j not in seen}
    return first + [j for j in candidates(fresh_tried, still) if j["job_id"] not in seen]


def _title(job: dict) -> str:
    return f"{job['company']} — {job['role']}"


def _label(job: dict) -> str:
    k = sites.kind(job["site"])
    return LABELS.get(k, k.title())


def report(state: dict, job: dict, outcome, *, dry: bool) -> None:
    """Keep the outcome in the state and tell the operator on Telegram (the LinkedIn bots for now)."""
    from src.autoapply import questions
    from src.autoapply.run import _defaults_text, mark_applied, notify, notify_photo, notify_review

    now = datetime.now().astimezone()
    if outcome.status == "waiting":
        # Unapplied until answered: not "tried", so it is applied once every answer is in.
        qids = questions.ask(outcome.asks, job)
        notify_photo(f"⏳ Not applied yet ({_label(job)}): {_title(job)}\nWaiting for your answer on the questions bot:\n"
                     + "\n".join("• " + q[:120] for q in outcome.questions[:5]) + f"\n{job['url']}", outcome.screenshot)
        state.setdefault("waiting", {})[job["job_id"]] = {"job": job, "questions": qids, "since": now.isoformat()}
        save_state(state)
        return
    state.get("waiting", {}).pop(job["job_id"], None)
    key = "dry_tried" if dry else "tried"
    before = state.get(key, {}).get(job["job_id"], {})
    record = {"status": outcome.status, "detail": outcome.detail, "at": before.get("at") or now.isoformat(),
              "attempts": int(before.get("attempts") or 0) + 1, "last": now.isoformat(), "site": job["site"],
              "role": job["role"], "company": job["company"], "screenshot": outcome.screenshot,
              "questions": outcome.questions}
    state.setdefault(key, {})[job["job_id"]] = record
    title, label = _title(job), _label(job)
    retry = ""
    if outcome.status in RETRY_STATUSES:
        n = record["attempts"]
        retry = f"\nTried {n} of {MAX_ATTEMPTS}; " + ("it will try again." if n < MAX_ATTEMPTS else "it won't try again.")
    if outcome.status == "applied":
        mark_applied(job["job_id"])
        day = now.strftime("%Y-%m-%d")
        today = state.setdefault("days", {}).setdefault(day, {"applied": 0})
        today["applied"] = int(today.get("applied", 0)) + 1
        text = (f"✅ Applied ({label}): {title}\n{job['url']}\nApplied on company sites today: {today['applied']}"
                + _defaults_text(outcome.defaults))
        if outcome.review or outcome.review_text:
            notify_review(text, outcome.review, outcome.review_text, job["job_id"])
        else:
            notify(text)
    elif outcome.status == "dry_run":
        notify_photo(f"🧪 Dry run ({label}), ready to submit: {title}\n{job['url']}", outcome.screenshot)
    elif outcome.status == "closed":
        log.info("atsapply_closed", job_id=job["job_id"])  # nothing to tell: the job is gone
    elif outcome.status == "login":
        notify_photo(f"🔒 Not applied ({label}): {title}\nThe site wants an account first; apply by hand if you want it.\n"
                     f"{job['url']}", outcome.screenshot)
    elif outcome.status == "captcha":
        notify_photo(f"🧩 Not applied ({label}): {title}\nThe site showed a CAPTCHA; apply by hand if you want it.\n"
                     f"{job['url']}", outcome.screenshot)
    elif outcome.status == "email_code":
        notify_photo(f"✉️ Not finished ({label}): {title}\nThe site emailed a code to confirm the application; "
                     f"apply by hand if you want it.\n{job['url']}", outcome.screenshot)
    elif outcome.status == "unconfirmed":
        notify_photo(f"❓ Submitted? ({label}): {title}\nIt pressed Submit but saw no confirmation, so it won't try again. "
                     f"Check your email for the company's confirmation.\n{job['url']}", outcome.screenshot)
    elif outcome.status == "skipped":
        qs = "\n".join("• " + q for q in outcome.questions[:6])
        notify_photo(f"⏭ Not applied ({label}): {title}\nWhy: {outcome.detail}\n{qs}\n{job['url']}{retry}", outcome.screenshot)
    else:
        notify_photo(f"⚠ Not applied ({label}): {title}\nWhy: {outcome.detail}\n{job['url']}{retry}", outcome.screenshot)
    save_state(state)


def run_once(*, dry_run: bool | None = None, force: bool = False, job_id: str | None = None,
             limit: int = 0) -> dict:
    """Apply to every job in the queue now (or just ``job_id``), one after another.
    ``force`` ignores ``enabled``; ``limit`` stops after that many jobs (0: all)."""
    from src.atsapply.apply import apply, record_failure
    from src.autoapply import edge, questions
    from src.autoapply.linkedin import Outcome
    from src.autoapply.run import not_the_jobs_fault, prefetch_resumes

    c = cfg()
    dry = bool(c.dry_run) if dry_run is None else dry_run
    if not force and not bool(c.enabled):
        return {"ran": False, "why": "atsapply.enabled is false"}
    use_ats_edge()
    state = load_state()
    questions.resolve_known()  # waiting questions a newer rule or answer settles
    if job_id:
        one = one_job(job_id)
        jobs = [one] if one else []
    else:
        jobs = queue(state, dry)
    if limit:
        jobs = jobs[:limit]
    log.info("atsapply_queue", jobs=len(jobs), dry_run=dry)
    if not jobs:
        return {"ran": True, "applied": 0, "why": "no recent match on a known site"}
    done = []
    with edge.attached() as context:
        if not edge.healthy(context):
            log.warning("atsapply_edge_restart", why="the tab did not navigate")
            edge.restart()
    ready = prefetch_resumes([j["job_id"] for j in jobs])
    with edge.attached() as context:
        page = edge.new_tab(context)
        for job in jobs:
            ready[job["job_id"]].wait(timeout=180)  # its tailored PDF, rendered before the form opens
            try:
                outcome = apply(page, job, dry_run=dry, log=log)
            except Exception as exc:  # noqa: BLE001 - one job must not stop the run
                outcome = Outcome("error", str(exc)[:200])
                if not not_the_jobs_fault(outcome.detail):
                    try:
                        outcome.screenshot = record_failure(page, job["job_id"], "exception", str(exc)[:500], job_url=job["url"])
                    except Exception:  # noqa: BLE001
                        pass
            log.info("atsapply_outcome", job_id=job["job_id"], status=outcome.status, detail=outcome.detail)
            if outcome.status == "error" and not_the_jobs_fault(outcome.detail):
                # Offline, or Edge gone: every next job would fail the same way. Stop without using a try.
                log.warning("atsapply_stopped_offline", job_id=job["job_id"], detail=outcome.detail[:120])
                done.append({**job, "status": "offline", "detail": outcome.detail})
                break
            report(state, job, outcome, dry=dry)
            done.append({**job, "status": outcome.status, "detail": outcome.detail})
        try:
            page.goto(HOME, timeout=10000)
        except Exception:  # noqa: BLE001
            pass
    return {"ran": True, "dry_run": dry,
            "results": [{k: d[k] for k in ("job_id", "status", "detail")} for d in done]}


def loop() -> None:
    """Non-stop while the laptop is on: apply to the queue, then look again after ``idle_minutes``
    once it is empty. One copy at a time (a lock file)."""
    import fcntl

    LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock = LOCK.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.warning("atsapply_loop_already_running")
        return
    log.info("atsapply_loop_start", sites=list(cfg().get("sites") or []))
    while True:
        idle = float(cfg().get("idle_minutes", 5)) * 60
        try:
            result = run_once()
            log.info("atsapply_run", **{k: v for k, v in result.items() if k != "results"},
                     jobs=len(result.get("results") or []))
            offline = any(r["status"] == "offline" for r in result.get("results") or [])
            if result.get("results") and not offline:
                continue  # straight on: new matches may have come in meanwhile
        except Exception as exc:  # noqa: BLE001 - the loop never dies on one bad run
            log.warning("atsapply_run_failed", error=str(exc)[:300])
        time.sleep(idle)
