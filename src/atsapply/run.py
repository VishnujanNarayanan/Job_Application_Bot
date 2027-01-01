"""The ATS runner (#290): apply to recent company-site matches, one job per ATS at a time.

    python -m src.cli.atsapply run --force        # apply to the next jobs now (respects dry_run)
    python -m src.cli.atsapply run --job <job_id> # just this job
    python -m src.cli.atsapply loop               # non-stop while the laptop is on

Apart from the LinkedIn bot, both apply at once. Each ATS (Greenhouse, Lever, ...) has
its own process and its own Edge (profile and ports from ``site_conf``), so a Greenhouse,
a Lever and an Ashby job are filled at the same time; a site's own jobs go one after
another. One Edge per site, not one Edge shared: two Playwright connections to one Edge
left its pages frozen ("Paused in debugger"). The operator's rules: no gaps, no cap, no daily plan. It
applies while there is a recent match (``max_match_age_hours``) on a site it
knows (``sites``) and waits ``idle_minutes`` when there is none.

State (what was tried, and how) is in data/atsapply/state.json (gitignored).
Applied jobs are marked ``applied`` in the database, as the Telegram button does.
Telegram: the same bots as the LinkedIn runner for now (#289 splits them).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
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
MAX_REFUSALS = 6  # refusals naming a newly required field, not counted as tries (see report)
#: Tried again (3 tries within a day). Every other outcome is final: closed, needs an
#: account, a CAPTCHA or an emailed code (a person must step in), applied, and
#: "unconfirmed" (Submit was pressed: never sent twice).
RETRY_STATUSES = ("skipped", "error")
LABELS = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workable": "Workable",
          "smartrecruiters": "SmartRecruiters", "keka": "Keka", "bamboohr": "BambooHR", "recruitee": "Recruitee",
          "rippling": "Rippling", "successfactors": "SuccessFactors", "workday": "Workday", "oracle": "Oracle"}


#: Each site's port pair is cdp_port / cdp_relay_port + 2 x its place here (fixed: a site
#: keeps its ports and profile whatever ``sites`` lists). New sites go at the end.
SITE_ORDER = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "keka", "bamboohr", "recruitee",
              "rippling", "successfactors", "workday", "oracle")


#: Every page in the ATS Edges: window.open does nothing; a target="_blank" link does nothing,
#: but an "Apply" one opens in the same tab.
NO_POPUPS = """(() => {
  window.open = function () { return null; };
  document.addEventListener('click', (e) => {
    const a = e.target && e.target.closest && e.target.closest('a[target]');
    if (!a || a.target === '_self' || a.target === '_parent' || a.target === '_top') return;
    e.preventDefault();
    // An "Apply" link that would open the form in a new tab opens it in this one.
    if (/\\bapply\\b/i.test(a.textContent || '') && a.href && !/^javascript:/i.test(a.href)) location.href = a.href;
  }, true);
})();"""


def _close_others(context, keep) -> None:
    """Close every tab but the bot's own."""
    for extra in [p for p in context.pages if p != keep and not p.is_closed()]:
        try:
            extra.close()
        except Exception:  # noqa: BLE001
            pass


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


def site_conf(kind: str):
    """``kind``'s own Edge: profile <edge_profile>-<kind>, ports moved up by 2 per place in SITE_ORDER."""
    from src.config import Section

    c = cfg()
    n = SITE_ORDER.index(kind) if kind in SITE_ORDER else len(SITE_ORDER) + sorted(LABELS).index(kind)
    return Section({**c._data, "edge_profile": f"{c.edge_profile}-{kind}",
                    "cdp_port": int(c.cdp_port) + 2 * n, "cdp_relay_port": int(c.cdp_relay_port) + 2 * n})


def use_ats_edge(kind: str) -> None:
    """Point the Edge driver at this site's own Edge (profile, ports), never LinkedIn's or another site's."""
    from src.autoapply import edge

    edge.use(site_conf(kind), HOME)


@contextmanager
def _state_locked():
    """The site processes share one state file: each change is read, made and saved under this lock."""
    import fcntl

    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE.with_suffix(".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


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
    fronts = ["ats:phenom"] if "ats:workday" in kinds and "ats:phenom" not in kinds else []
    with session_scope() as s:
        rows = s.execute(
            select(Applied.job_id, Applied.final_score, Applied.built_at, AllJobs.role, AllJobs.company,
                   AllJobs.job_url, AllJobs.job_url_direct, AllJobs.site, AllJobs.location)
            .join(AllJobs, AllJobs.job_id == Applied.job_id)
            .where(AllJobs.site.in_(kinds + fronts), Applied.user_status == "pending", Applied.built_at >= since)
            .order_by(Applied.built_at.desc(), Applied.final_score.desc().nullslast())
        ).all()
        rows = [r for r in rows if sites.routed(r.site, r.job_url_direct) in kinds]
        known = [] if not any(sites.routed(r.site, r.job_url_direct) == "ats:workday" for r in rows) else s.execute(
            select(Applied.job_id, Applied.user_status, AllJobs.job_url, AllJobs.job_url_direct, AllJobs.site)
            .join(AllJobs, AllJobs.job_id == Applied.job_id)
            .where(AllJobs.site.in_(["ats:workday", "ats:phenom"]))).all()
    rows = _one_each(rows, known, {**tried, **waiting})
    # Jobs in mainland China are skipped (operator, 2026-12-10).
    return [job_of(r) for r in rows if r.job_id not in tried and r.job_id not in waiting and r.job_url
            and not sites.in_china(getattr(r, "location", None))]


def _one_each(rows: list, known: list, handled: dict) -> list:
    """One Workday job matched twice (Abbott's own board and its Phenom front, 2026-12-22) is applied
    to once: Workday's own match is kept, unless the other was already handled."""
    twins: dict = {}
    for k in known:
        if key := sites.workday_key(k.job_url_direct) or sites.workday_key(k.job_url):
            twins.setdefault(key, []).append(k)
    out, taken = [], set()
    for r in rows:
        key = sites.workday_key(r.job_url_direct) or sites.workday_key(r.job_url)
        others = [t for t in twins.get(key, []) if t.job_id != r.job_id] if key else []
        if key and (key in taken or any(
                t.user_status != "pending" or t.job_id in handled
                or (sites.kind(r.site) == "phenom" and sites.kind(t.site) == "workday") for t in others)):
            continue
        if key:
            taken.add(key)
        out.append(r)
    return out


def job_of(r) -> dict:
    return {"job_id": r.job_id, "role": r.role or "", "company": r.company or "",
            "site": sites.routed(r.site, r.job_url_direct),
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


def _not_applied_to(job_id: str, job: dict) -> str | None:
    """Why no run picks this job up: its site or board is off. Switched on again, a new match is found anew."""
    if sites.kind(job.get("site") or "") not in (cfg().get("sites") or []):
        return "its site is switched off"
    if any(str(h).lower() in job_id.lower() for h in cfg().get("hold_boards") or []):
        return "its board is on hold"
    return None


def tidy_waiting() -> None:
    """The waiting list without the jobs no run will pick up (:func:`src.autoapply.run.leave_waiting`)."""
    from src.autoapply.run import leave_waiting

    with _state_locked():
        state = load_state()
        if leave_waiting(state, datetime.now().astimezone(), _not_applied_to):
            save_state(state)


def queue(state: dict, dry: bool) -> list[dict]:
    """What to apply to now: jobs whose questions are all answered, then retries, then new matches."""
    from src.autoapply import questions

    tried = {**state.get("tried", {}), **(state.get("dry_tried", {}) if dry else {})}
    waiting = state.setdefault("waiting", {})
    # One that failed before it waited is ready too: its failure is over a day old by then, so no retry takes it (#472).
    ready = [w["job"] for j, w in waiting.items() if not questions.unanswered(w["questions"])
             and (j not in tried or not dry and tried[j].get("status") in RETRY_STATUSES and int(tried[j].get("attempts") or 1) < MAX_ATTEMPTS)]
    # A failed job now waiting on the operator's answer is not retried until it is answered: it
    # was reopened every ~40 s all night (ashby-silver, 78 times) and held its site's queue (#290).
    retry_ids = [i for i in retry_failed(state.get("tried", {}), datetime.now().astimezone())
                 if i not in waiting or not questions.unanswered(waiting[i]["questions"])]
    retry = [] if dry else [j for j in (one_job(i) for i in retry_ids) if j]
    first = ready + [j for j in retry if j["job_id"] not in {r["job_id"] for r in ready}]
    seen = {j["job_id"] for j in first}
    still = {j: w for j, w in waiting.items() if j not in seen}
    fresh_tried = {j: r for j, r in tried.items() if j not in seen}
    held = [str(h).lower() for h in (cfg().get("hold_boards") or [])]
    line = [j for j in first + [j for j in candidates(fresh_tried, still) if j["job_id"] not in seen]
            if not any(h in j["job_id"].lower() for h in held)]
    if not dry:  # a company on Workday is applied to once its form was tested, never before
        line = [j for j in line if not sites.untested_workday(
            j.get("site") or "", cfg().get("workday_tested"), j["job_id"], j.get("apply_url"), j.get("url"))
            and not sites.untested_oracle(j.get("site") or "", cfg().get("oracle_tested"), j.get("apply_url"), j.get("url"))]
    down = state.get("down", {})  # a page that read as down lets the others go first
    return sorted(line, key=lambda j: int((down.get(j["job_id"]) or {}).get("n") or 0))


#: A page that says the site is down this many times, while another job's page opened or for this
#: long, is the job's own fault after all: a used try.
MAX_DOWN = 3
DOWN_HOURS = 12


def note_down(state: dict, job: dict, *, now: datetime | None = None) -> bool:
    """Count one "the site is down" for this job. True when it is to be a used try: read as down
    MAX_DOWN times though the site worked for another job since, or for DOWN_HOURS. A real outage
    uses no job's tries before that."""
    now = now or datetime.now().astimezone()
    rec = state.setdefault("down", {}).setdefault(job["job_id"], {"n": 0, "since": now.isoformat()})
    rec["n"] = int(rec["n"]) + 1
    since = datetime.fromisoformat(rec["since"])
    up = state.get("up", {}).get(sites.kind(job["site"]))
    return rec["n"] >= MAX_DOWN and (now - since >= timedelta(hours=DOWN_HOURS)
                                     or bool(up) and datetime.fromisoformat(up) >= since)


def note_up(state: dict, job: dict) -> None:
    """This job's page opened: the site is up."""
    state.get("down", {}).pop(job["job_id"], None)
    state.setdefault("up", {})[sites.kind(job["site"])] = datetime.now().astimezone().isoformat()


def _count_down(job: dict) -> bool:
    with _state_locked():
        state = load_state()
        spent = note_down(state, job)
        save_state(state)
    return spent


def _count_up(job: dict) -> None:
    with _state_locked():
        state = load_state()
        note_up(state, job)
        save_state(state)


def _title(job: dict) -> str:
    return f"{job['company']} — {job['role']}"


def _label(job: dict) -> str:
    k = sites.kind(job["site"])
    return LABELS.get(k, k.title())


def report(state: dict, job: dict, outcome, *, dry: bool) -> None:
    """Keep the outcome in the state and tell the operator on Telegram (the LinkedIn bots for now)."""
    from src.atsapply import apply as ats
    from src.atsapply import signin_help
    from src.autoapply import questions
    from src.autoapply.run import _defaults_text, mark_applied, notify_photo, tell
    from src.match_status import plain, when

    now = datetime.now().astimezone()
    if dry and outcome.status not in ("dry_run", "applied"):
        # A practice run keeps to itself: its questions and failures went to the operator as if a real
        # application had stopped (half of all questions asked on 2026-12-24 and 25).
        state.setdefault("dry_tried", {})[job["job_id"]] = {
            "status": outcome.status, "detail": outcome.detail, "at": now.isoformat(), "last": now.isoformat(), "attempts": 1,
            "site": job["site"], "role": job["role"], "company": job["company"], "screenshot": outcome.screenshot,
            "questions": outcome.questions,
            "asks": [{k: a.get(k) for k in ("question", "options", "type", "answer")} for a in outcome.asks or []]}
        log.info("atsapply_practice_stopped", job_id=job["job_id"], status=outcome.status, questions=outcome.questions[:12])
        save_state(state)
        return
    if outcome.status == "waiting" and (again := questions.answered_before(outcome.asks, job)):
        # Answered already, yet asked again: the answer didn't go in. Never asked twice; the job is
        # an error (retried a few times, then left), and the operator hears which box.
        outcome.status, outcome.detail = "error", "a known answer didn't go in: " + "; ".join(q[:80] for q in again[:3])
    if outcome.status == "waiting":
        # Unapplied until answered: not "tried", so it is applied once every answer is in.
        qids = questions.ask(ats.with_facts(outcome.asks), job)
        if questions.unanswered(qids):  # nothing could answer these: the operator is asked
            tell(job["job_id"], f"❓ Job Bot ({_label(job)}) is waiting on your answer on the questions bot:\n"
                 + "\n".join("• " + plain(q[:120]) for q in outcome.questions[:5]),
                 f"⚠️ Not applied yet ({_label(job)}): {_title(job)}\nNo answer found for:\n"
                 + "\n".join("• " + q[:120] for q in outcome.questions[:5])
                 + f"\nAnswer it on the questions bot.\n{job['url']}", photo=outcome.screenshot)
        state.setdefault("waiting", {})[job["job_id"]] = {"job": job, "questions": qids, "since": now.isoformat()}
        save_state(state)
        return
    state.get("waiting", {}).pop(job["job_id"], None)
    key = "dry_tried" if dry else "tried"
    before = state.get(key, {}).get(job["job_id"], {})
    attempts = int(before.get("attempts") or 0) + 1
    # A refusal that names a field the bot hadn't been told was required (Ashby shows some required
    # questions as optional) is progress, not a failed try: the field is now known as required and is
    # answered next time. GridUnity used its 3 tries on three such fields (2026-12-23). At most
    # MAX_REFUSALS of these, so a form that keeps refusing still stops.
    refusals = int(before.get("refusals") or 0)
    named = {q for q in outcome.questions or [] if q.startswith("Now required: ")}
    if outcome.status == "skipped" and named and not named <= set(before.get("questions") or []) \
            and refusals < MAX_REFUSALS:
        attempts, refusals = attempts - 1, refusals + 1
    record = {"status": outcome.status, "detail": outcome.detail, "at": before.get("at") or now.isoformat(),
              "attempts": attempts, "refusals": refusals, "last": now.isoformat(), "site": job["site"],
              "role": job["role"], "company": job["company"], "screenshot": outcome.screenshot,
              "questions": outcome.questions, "resume": getattr(outcome, "resume", "")}
    state.setdefault(key, {})[job["job_id"]] = record
    title, label = _title(job), _label(job)
    retry = ""
    again = outcome.status in RETRY_STATUSES and record["attempts"] < MAX_ATTEMPTS
    if outcome.status in RETRY_STATUSES:
        n = record["attempts"]
        if record["refusals"] > int(before.get("refusals") or 0):
            again = True
            retry = "\nThe site named a required field it hadn't shown as required; it will try again with it."
        else:
            retry = f"\nTried {n} of {MAX_ATTEMPTS}; " + ("it will try again." if n < MAX_ATTEMPTS else "it won't try again.")
    why = plain(outcome.detail)
    shot = dict(title=f"{label}: {title}", photo=outcome.screenshot)
    if outcome.status == "applied":
        mark_applied(job["job_id"])
        day = now.strftime("%Y-%m-%d")
        today = state.setdefault("days", {}).setdefault(day, {"applied": 0})
        today["applied"] = int(today.get("applied", 0)) + 1
        defaults = _defaults_text(outcome.defaults)
        # Both counts on the match message too: they were only on the message sent when it can't be edited
        # (operator, 2026-12-25). The second one is this job's own site only.
        here = sum(1 for r in state.get("tried", {}).values() if r.get("status") == "applied"
                   and r.get("site") == job["site"] and str(r.get("last") or "").startswith(day))
        counts = f"Applied today: {today['applied']} on all ATSs, {here} on {label}"
        essays = ats.essays_text()
        text = (f"✅ Applied ({label}): {title}\n{job['url']}\n{counts}"
                + defaults + (f"\n\n{essays}" if essays else ""))
        tell(job["job_id"], f"✅ Applied by Job Bot ({label}), {when(now)}\n{counts}" + (f"\n{plain(defaults)}" if defaults else "")
             + (f"\n\n{plain(essays)}" if essays else ""),
             text, title=f"Applied ({label}): {title}", shots=outcome.review, review_text=outcome.review_text,
             resume=outcome.resume or "", photo=None if (outcome.review or outcome.review_text) else outcome.screenshot)
    elif outcome.status == "dry_run":
        notify_photo(f"🧪 Dry run ({label}), ready to submit: {title}\n{job['url']}", outcome.screenshot)
    elif outcome.status == "ineligible":
        tell(job["job_id"], f"🚫 Job Bot didn't apply ({label}): {why}",
             f"🚫 Not applied ({label}): {title}\nWhy: {outcome.detail}.\n{job['url']}", **shot)
    elif outcome.status == "closed":
        log.info("atsapply_closed", job_id=job["job_id"])  # no message: the job is gone
        tell(job["job_id"], f"🚫 Closed: {label} says the job is no longer open", None)
    elif outcome.status == "login":
        # Asked once per company, with a link to sign in and a button that puts its jobs back in the line.
        entry = signin_help.note(state, job, outcome.detail)
        sent = signin_help.ask(entry) if entry else True
        if entry and not sent:
            state["signins"].pop(signin_help.company_of(job))  # nobody was told: the next job there asks again
        tell(job["job_id"], f"🔑 Job Bot ({label}) couldn't sign in; it carries on once you press Done on the questions bot",
             None if sent else f"🔒 Not applied ({label}): {title}\nThe site wants an account first; apply by hand if you want it.\n"
             f"Why: {outcome.detail}\n{job['url']}", **({} if sent else shot))
    elif outcome.status == "captcha" and outcome.questions:
        asked = plain(outcome.questions[0][:200])
        tell(job["job_id"], f"✋ Apply by hand: Job Bot ({label}) was stopped by a bot-check question:\n• {asked}",
             f"🤖 Not applied ({label}): {title}\nStopped by a bot-check question:\n• {outcome.questions[0][:200]}\n"
             f"Apply by hand if you want it.\n{job['url']}", **shot)
    elif outcome.status == "captcha":
        tell(job["job_id"], f"✋ Apply by hand: {label} showed a CAPTCHA",
             f"🧩 Not applied ({label}): {title}\nThe site showed a CAPTCHA; apply by hand if you want it.\n"
             f"{job['url']}", **shot)
    elif outcome.status == "email_code":
        tell(job["job_id"], f"✋ Apply by hand: {label} emailed a code to confirm the application",
             f"✉️ Not finished ({label}): {title}\nThe site emailed a code to confirm the application; "
             f"apply by hand if you want it.\n{job['url']}", **shot)
    elif outcome.status == "unconfirmed":
        tell(job["job_id"], f"❓ Submitted? Job Bot ({label}) pressed Submit but saw no confirmation; "
             "check your email for the company's",
             f"❓ Submitted? ({label}): {title}\nIt pressed Submit but saw no confirmation, so it won't try again. "
             f"Check your email for the company's confirmation.\n{job['url']}", **shot)
    else:
        qs = "\n".join("• " + q for q in outcome.questions[:6]) if outcome.status == "skipped" else ""
        head = "⏭" if outcome.status == "skipped" else "⚠"
        if record["refusals"] > int(before.get("refusals") or 0):
            status = f"⏳ Job Bot ({label}) will try again: the site named a required field it hadn't shown as required"
        elif again:
            status = f"⏳ Job Bot ({label}) will try again (tried {record['attempts']} of {MAX_ATTEMPTS}): {why}"
        else:
            status = f"✋ Apply by hand: Job Bot ({label}) couldn't: {why}"
        tell(job["job_id"], status + ("\n" + plain(qs) if qs else ""),
             f"{head} Not applied ({label}): {title}\nWhy: {outcome.detail}\n" + (f"{qs}\n" if qs else "")
             + f"{job['url']}{retry}", **shot)
    save_state(state)


def _site_queue(kind: str, dry: bool) -> list[dict]:
    with _state_locked():
        return [j for j in queue(load_state(), dry) if sites.kind(j["site"]) == kind]


def _report(job: dict, outcome, *, dry: bool) -> None:
    with _state_locked():
        report(load_state(), job, outcome, dry=dry)


def _apply_one(page, job: dict, *, dry: bool):
    from src.atsapply.apply import apply, record_failure
    from src.autoapply.linkedin import Outcome
    from src.autoapply.run import not_the_jobs_fault

    try:
        return apply(page, job, dry_run=dry, log=log)
    except Exception as exc:  # noqa: BLE001 - one job must not stop the run
        outcome = Outcome("error", str(exc)[:200])
        if not not_the_jobs_fault(outcome.detail):
            try:
                outcome.screenshot = record_failure(page, job["job_id"], "exception", str(exc)[:500], job_url=job["url"])
            except Exception:  # noqa: BLE001
                pass
        return outcome


def _answer_dialog(dialog) -> None:
    """Leave when a page asks "Leave site?"; close any other alert or question unanswered."""
    try:
        dialog.accept() if dialog.type == "beforeunload" else dialog.dismiss()
    except Exception:  # noqa: BLE001 - already gone
        pass


def _work(jobs_next, *, dry: bool, limit: int = 0, who: str = "") -> list[dict]:
    """Apply to ``jobs_next()``'s first job, again and again, in this Edge's tab, until it
    returns none (or ``limit`` jobs). Stops early when offline or Edge is gone."""
    from src.autoapply import edge
    from src.autoapply.run import not_the_jobs_fault, prefetch_resumes

    done: list[dict] = []
    ready: dict = {}
    # Nothing to do: no Edge at all (operator, 2026-12-16: eight idle Edges heated the laptop).
    first = jobs_next()
    if not first:
        return done
    pending_first = [first]
    with edge.attached() as context:
        if not edge.healthy(context):
            log.warning("atsapply_edge_restart", worker=who, why="the tab did not navigate")
            edge.restart()
    with edge.attached() as context:
        # No site opens a window or tab here (#290): each one came up on the operator's screen
        # before it could be minimised, and the bot works in its one tab anyway.
        try:
            context.add_init_script(NO_POPUPS)
        except Exception:  # noqa: BLE001 - pop-ups are still closed after each job
            pass
        page = edge.new_tab(context)
        _close_others(context, page)  # tabs left from before (a restart, an earlier pop-up)
        page.on("dialog", _answer_dialog)
        # A page a site opens (a pop-up, a link in a new window) comes up in front of the
        # operator: minimised at once, closed after the job.
        context.on("page", edge.minimize)
        while not limit or len(done) < limit:
            jobs = pending_first.pop() if pending_first else jobs_next()
            if not jobs:
                break
            for j in jobs[:2]:  # this one's PDF, and the next's while this form is filled
                if j["job_id"] not in ready:
                    ready.update(prefetch_resumes([j["job_id"]]))
            job = jobs[0]
            ready[job["job_id"]].wait(timeout=180)
            edge.minimize(page)  # down again before each job, whatever brought it up
            outcome = _apply_one(page, job, dry=dry)
            _close_others(context, page)  # a pop-up the job opened (the bot works in Edge's one tab)
            log.info("atsapply_outcome", worker=who, job_id=job["job_id"], status=outcome.status, detail=outcome.detail)
            fault = outcome.status == "error" and not_the_jobs_fault(outcome.detail)
            is_down = fault and "the site is down" in outcome.detail
            if not fault and outcome.status != "login":  # a refused account is skipped without opening the site
                _count_up(job)
            if fault and not (is_down and _count_down(job)):
                # Offline, or Edge gone: every next job would fail the same way. Stop without using a try.
                log.warning("atsapply_stopped_offline", worker=who, job_id=job["job_id"], detail=outcome.detail[:120])
                done.append({**job, "status": "offline", "detail": outcome.detail})
                break
            _report(job, outcome, dry=dry)
            done.append({**job, "status": outcome.status, "detail": outcome.detail})
        try:
            page.goto(HOME, timeout=10000)
        except Exception:  # noqa: BLE001
            pass
    return done


def _results(done: list[dict]) -> list[dict]:
    return [{k: d[k] for k in ("job_id", "status", "detail")} for d in done]


def run_site(kind: str, *, dry: bool, limit: int = 0) -> list[dict]:
    """One ATS's recent matches, in its own Edge, one after another until none is left. Each
    pick is made afresh, so matches that arrive meanwhile and answered questions join the line."""
    use_ats_edge(kind)
    return _work(lambda: _site_queue(kind, dry), dry=dry, limit=limit, who=kind)


def _cli(*args: str) -> list[str]:
    return [sys.executable, "-m", "src.cli.atsapply", *args]


def run_once(*, dry_run: bool | None = None, force: bool = False, job_id: str | None = None,
             limit: int = 0, site: str | None = None) -> dict:
    """Apply to the queue now: every ATS at once, each in its own process and Edge, a site's
    jobs one after another (or just ``site``, or just ``job_id``). ``force`` ignores
    ``enabled``; ``limit`` stops each site after that many jobs (0: all)."""
    from src.autoapply import questions

    c = cfg()
    dry = bool(c.dry_run) if dry_run is None else dry_run
    if not force and not bool(c.enabled):
        return {"ran": False, "why": "atsapply.enabled is false"}
    questions.resolve_known()  # waiting questions a newer rule or answer settles
    if job_id:
        one = one_job(job_id)
        if not one:
            return {"ran": True, "applied": 0, "why": f"no such job: {job_id}"}
        use_ats_edge(sites.kind(one["site"]))
        pending = [one]
        return {"ran": True, "dry_run": dry,
                "results": _results(_work(lambda: [pending.pop()] if pending else [], dry=dry, who="one"))}
    if site:
        return {"ran": True, "dry_run": dry, "results": _results(run_site(site, dry=dry, limit=limit))}
    with _state_locked():
        kinds = sorted({sites.kind(j["site"]) for j in queue(load_state(), dry)})
    log.info("atsapply_queue", sites=kinds, dry_run=dry)
    if not kinds:
        return {"ran": True, "applied": 0, "why": "no recent match on a known site"}
    flags = (["--live"] if not dry else ["--dry"]) + (["--limit", str(limit)] if limit else [])
    procs = {k: subprocess.Popen(_cli("run", "--site", k, "--json-last", *flags), stdout=subprocess.PIPE, text=True)
             for k in kinds}
    results: list[dict] = []
    for k, pr in procs.items():
        out, _ = pr.communicate()
        try:
            results += json.loads(out.strip().splitlines()[-1]).get("results") or []
        except (ValueError, IndexError):
            log.warning("atsapply_site_failed", site=k, code=pr.returncode)
    return {"ran": True, "dry_run": dry, "results": results}


def site_loop(kind: str) -> None:
    """One ATS, non-stop, in its own Edge: its queue until empty, then a look again every
    ``idle_minutes``. One copy per site (a lock file)."""
    import fcntl

    LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock = LOCK.with_name(f"loop-{kind}.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.warning("atsapply_site_loop_already_running", site=kind)
        return
    from src.autoapply import questions

    while True:
        idle = float(cfg().get("idle_minutes", 5)) * 60
        try:
            c = cfg()
            if bool(c.enabled) and kind in (c.get("sites") or []):
                questions.resolve_known()  # waiting questions a newer rule or answer settles
                tidy_waiting()
                done = run_site(kind, dry=bool(c.dry_run))
                log.info("atsapply_run", site=kind, jobs=len(done), dry_run=bool(c.dry_run))
                if done and not any(d["status"] == "offline" for d in done):
                    continue  # straight on: new matches may have come in meanwhile
        except Exception as exc:  # noqa: BLE001 - the loop never dies on one bad run
            log.warning("atsapply_run_failed", site=kind, error=str(exc)[:300])
        time.sleep(idle)


def mark_matches(kinds: list[str]) -> None:
    """Each new match message says whether Job Bot will apply or it needs a hand application,
    and one that aged out of the queue untried says so (#323). Never raises."""
    from src import match_status

    try:
        with _state_locked():
            state = load_state()
        skip = set(state.get("tried", {})) | set(state.get("waiting", {}))
        c = cfg()
        hours = float(c.get("max_match_age_hours", 48))
        held = [str(h).lower() for h in (c.get("hold_boards") or [])]
        marked = match_status.mark_new(kinds, skip, held=held, hours=hours, tested=c.get("workday_tested"))
        expired = match_status.expire_unreached(skip, hours=hours)
        if marked or expired:
            log.info("atsapply_matches_marked", marked=marked, expired=expired)
    except Exception as exc:  # noqa: BLE001 - a status line never stops the bots
        log.warning("atsapply_mark_failed", error=str(exc)[:300])


def loop() -> None:
    """Non-stop while the laptop is on: one process (and Edge) per ATS in ``sites``, each
    started again if it stops. A site with many matches never holds up another. One copy at
    a time (a lock file); stopping this stops them all."""
    import fcntl

    LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock = LOCK.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.warning("atsapply_loop_already_running")
        return
    from src.atsapply import daily

    kinds = list(cfg().get("sites") or [])
    log.info("atsapply_loop_start", sites=kinds)
    procs: dict[str, subprocess.Popen] = {}

    def stop(*_a) -> None:
        for pr in procs.values():
            pr.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    try:
        while True:
            for k in kinds:
                pr = procs.get(k)
                if pr is None or pr.poll() is not None:
                    if pr is not None:
                        log.warning("atsapply_site_restart", site=k, code=pr.returncode)
                    procs[k] = subprocess.Popen(_cli("loop", "--site", k), env={**os.environ, "PYTHONUNBUFFERED": "1"})
            mark_matches(kinds)
            daily.tell()
            time.sleep(30)
    finally:
        for pr in procs.values():
            if pr.poll() is None:
                pr.terminate()
