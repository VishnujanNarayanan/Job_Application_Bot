"""A question about a saved fact in words the rules don't know (operator, 2026-12-25).

Salary, nationality, work rights, relatives, notice period: the AI never makes an answer up on
these (``drafts._NEVER``), so a new wording went to the operator though the answer was saved, and the
job stood still. Here the AI only says WHICH saved fact is asked for. The answer is the saved one:
worked out by the rules for this very box (salary units, options), or, in a list, the option that
states the fact, and that only when a second look, given nothing but the fact, finds it true.
Anything less than sure is asked, as before.

Never sent to the AI: what the salary is, and the facts in ``_KEPT_BACK`` (not even offered).
"""

from __future__ import annotations

import copy
import re
from typing import Any

import structlog
from pydantic import BaseModel, Field

from src.autofill.who_applies import FOR_THE_AI

log = structlog.get_logger()

#: Numbers of documents, health, family names: only their own rules answer these.
_KEPT_BACK = {"pan_number", "father_name", "disability", "accommodation", "medical_history", "marital_status", "gender",
              "pronouns", "name_on_pan", "name_on_aadhaar"}
#: Worked out by the rules from saved values; what each one asks for, as the AI is told.
_COMPUTED = {
    "current_ctc": "the salary / CTC / CCTC / compensation I earn NOW (current, present, last drawn, total fixed + variable)",
    "expected_ctc": "the salary / CTC / ECTC / pay I EXPECT or want (desired, target, minimum I would accept, tentative)",
    "notice_period": "my notice period, or how soon I can start",
    "sponsorship": "whether I need visa / work permit sponsorship for this job",
    "work_authorization": "my right to work in the country this job is in",
}
_PAY = {"current_ctc", "expected_ctc"}
#: Another amount than my own yearly pay, or both at once: asked. (The amount never goes to the AI, so its
#: second look can't judge it; these words do.)
_OTHER_AMOUNT = re.compile(r"\b(bonus|variable (pay|component|part)|allowances?|benefits?|stock|esops?|hike|increment|percent\w*|%|negotiable|"
                           r"currency|current (and|&) expected|expected (and|&) current|budget|billing|offer\w*|deferred)\b", re.I)
_WANTED = re.compile(r"\b(expect\w*|ectc|desired?|target\w*|minimum|accept|want|looking for|require\w*|ask(ing)?)\b", re.I)
#: An ID, a login or another person's details: never a saved fact, whatever the AI says.
_NOT_A_FACT = re.compile(r"\b(national id|employee id|passport (no|number)|ssn|social security|uan|user ?name|telegram|chess|"
                         r"(supervisor|manager|referee|reference)s?|emergency contact|next of kin|password|otp|bank|account number)\b", re.I)
_ELSEWHERE = re.compile(r"\b(competitors?|clients?|customers?|suppliers?|vendors?|partners?|government|public official|auditors?)\b", re.I)
_FOLLOW_UP = re.compile(r"^\W*if (yes|so)\b", re.I)

SYSTEM = ("You match a job application's question to facts the applicant has saved. You never answer from your own knowledge "
          "and never guess. The question may word a fact quite differently: match the meaning. When no fact answers it, say none. " + FOR_THE_AI)


class Which(BaseModel):
    """The saved fact a question asks for."""

    fact: str = Field(default="none", description="The id of the one fact that fully answers the question, or none.")
    option: str = Field(default="", description="With OPTIONS: the one option that states the fact, copied exactly. Else empty.")


class Check(BaseModel):
    """The second look."""

    true_answer: bool = Field(description="True only when the answer is a true, direct and complete answer to the question, given the facts.")


def _place(q: dict[str, Any], job: dict[str, Any]) -> str:
    """Where the job is: a queued job doesn't carry it, the database does."""
    if job.get("location"):
        return str(job["location"])
    ids = [i for i in (job.get("job_id"), *(q.get("jobs") or [])) if i]
    if not ids:
        return ""
    from src.state.db import session_scope
    from src.state.models import AllJobs

    try:
        with session_scope() as s:
            row = s.get(AllJobs, ids[0])
            return str(row.location or "") if row is not None else ""
    except Exception as exc:  # noqa: BLE001 - not known: work rights are asked, not guessed
        log.warning("known_facts_no_place", error=str(exc)[:160])
        return ""


def _rights(facts: Any, job: dict[str, Any]) -> str | None:
    """The right to work, for this job's country; None when it isn't known."""
    from src.autofill.matcher import _job_countries

    home = str(facts.values.get("citizenship") or "")
    places = _job_countries(job)
    if not home or not places:
        return None
    if {p.lower() for p in places} == {home.lower()}:
        return f"I am a citizen of {home}, where this job is: I may work there permanently and will never need sponsorship or a visa."
    return None


def _menu(facts: Any, job: dict[str, Any]) -> dict[str, tuple[str, str | None]]:
    """id -> (what it is about, its value in words; None: not told to the AI)."""
    out: dict[str, tuple[str, str | None]] = {}
    for a in facts.answers:
        key = str(a.get("key") or "")
        if str(a.get("source") or "").startswith("answers:") and key not in _KEPT_BACK and not a.get("company") \
                and a.get("answer") not in (None, "", []) and a.get("asks"):
            out[key] = ("; ".join(str(x) for x in a["asks"][:4]), str(a["answer"]))
    rights = _rights(facts, job)
    for key, about in _COMPUTED.items():
        value = None
        if key == "notice_period":
            days = facts.values.get("notice_days")
            if days is None:
                continue
            value = "no notice period: I can start immediately, today" if int(days) == 0 else f"{int(days)} days' notice, then I can start"
        elif key in ("sponsorship", "work_authorization"):
            if rights is None:
                continue
            value = rights
        out[key] = (about, value)
    return out


def _by_rule(q: dict[str, Any], key: str, facts: Any, job: dict[str, Any]) -> Any:
    """What the rules answer when the question's wording is known to ask for ``key``."""
    from src.autofill.matcher import match_form, salary_option, salary_text

    if key in _PAY:
        lpa = facts.salary.current if key == "current_ctc" else facts.salary.expected(None, None)
        if lpa is None:
            return None
        opts = [str(o) for o in q.get("options") or [] if o]
        if opts:
            return salary_option(opts, lpa, "current" if key == "current_ctc" else "expected")
        return salary_text(lpa, q["question"], q.get("type") or "text")[0]
    if key == "notice_period":
        days = int(facts.values.get("notice_days") or 0)
        if (q.get("type") or "") == "number" or re.search(r"\b(in|number of|no of) days\b", q["question"], re.I):
            return str(days)
        return "Immediately" if days == 0 else f"{days} days"

    mine = copy.copy(facts)
    own = next((a for a in facts.answers if a.get("key") == key and str(a.get("source") or "").startswith("answers:")), None)
    entry = {**(own or {"answer": None, "choose": [], "trusted": True, "source": f"fact:{key}"}), "key": key, "asks": [q["question"]], "not": []}
    mine.answers = [a for a in facts.answers if a is not own] + [entry]
    d = match_form([{"ref": "q", "label": q["question"], "type": q.get("type") or "text", "options": q.get("options") or [],
                     "required": True}], mine, {**job, "company": job.get("company") or q.get("company") or ""}, auto=True)[0]
    return d.get("value") if d.get("action") == "fill" and str(d.get("source") or "").split(":")[-1] == key else None


def answer(q: dict[str, Any], job: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """{"answer", "source", "by"} from a saved fact, or None: the operator is asked."""
    from src.autoapply.drafts import FREE, _one_of
    from src.autofill.facts import load_facts
    from src.llm.client import complete, only_providers

    job = job or {}
    text = (q.get("question") or "").strip()
    kind = q.get("type") or ""
    opts = [str(o) for o in q.get("options") or [] if o]
    follow = bool(_FOLLOW_UP.search(text))
    if q.get("note") or kind in ("file", "checkbox") or len(text) < 8 or _NOT_A_FACT.search(text) or len(set(opts)) < len(opts) \
            or (kind in ("combobox", "select", "radio") and not opts) or (follow and opts):
        return None
    facts = load_facts()
    job = {**job, "location": _place(q, job)}
    menu = _menu(facts, job)
    lines = "\n".join(f"- {k}: {about}" + (f" = {value}" if value is not None else "") for k, (about, value) in menu.items())
    ask = f"QUESTION: {text[:1500]}\n" + (f"OPTIONS:\n" + "\n".join(f"- {o}" for o in opts[:80]) + "\n" if opts else "")
    where = f"JOB: {job.get('role') or ''} at {job.get('company') or q.get('company') or ''}, {job.get('location') or 'place not known'}\n"
    with only_providers(FREE):
        got = complete(Which, f"SAVED FACTS (id: about = value)\n{lines}\n\n{where}{ask}\nWhich one fact is asked for?", system=SYSTEM)
    key = (got.fact or "").strip()
    if key not in menu:
        log.info("known_fact_none", question=text[:120], said=key[:40])
        return None
    if key == "relatives" and _ELSEWHERE.search(text):
        return None  # the saved fact is about the company applied to, no other
    about, value = menu[key]
    if follow:
        # "If yes, please give their name": nothing to add after a saved No.
        if str(value).strip().lower() not in ("no", "none", "n/a", "0"):
            return None
        chosen: Any = "N/A"
        claim = f"My fact is: {about} = {value}. The question is a follow-up to a Yes; I answered No, so I write N/A."
    elif key in _PAY:
        if _OTHER_AMOUNT.search(text) or (key == "current_ctc" and _WANTED.search(text)):
            return None
        chosen = _by_rule(q, key, facts, job)
        if chosen in (None, "", []):
            return None
        log.info("known_fact_answered", question=text[:120], fact=key)
        return {"answer": chosen, "source": f"your saved answer: {key}", "by": "llm"}
    elif opts:
        chosen = _one_of(got.option, opts)
        claim = f"My fact is: {about} = {value}. My answer is the option {chosen!r}."
    else:
        chosen = _by_rule(q, key, facts, job)
        claim = f"My fact is: {about} = {value}. My answer is: {chosen!r}."
    if chosen in (None, "", []):
        log.info("known_fact_no_answer", question=text[:120], fact=key)
        return None
    with only_providers(FREE):
        sure = complete(Check, f"{where}{ask}\n{claim}\nIs that a true, direct and complete answer to the question? "
                        "Mind questions put the other way round, about someone else, or asking for more than the fact says.", system=SYSTEM)
    if not sure.true_answer:
        log.info("known_fact_not_sure", question=text[:120], fact=key)
        return None
    log.info("known_fact_answered", question=text[:120], fact=key)
    return {"answer": chosen, "source": f"your saved answer: {key}", "by": "llm"}
