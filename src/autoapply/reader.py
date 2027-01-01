"""A form question the rules can't answer, on either bot (#443): read once by the AI, answered by code from the facts.

* A saved fact decides it: that answer, worked out by code. Nothing is saved but the question's label.
* No fact does: the operator is asked once on Telegram, for the fact; this application goes on with an AI answer
  (:func:`src.autoapply.drafts.draft`) kept for this job alone. Where the AI must not make one up (a declaration,
  private matters), the job waits, as before.
* Anything else (an essay, a consent, a box of a job entry): None, handled as before.

Off unless ``autoapply.read_questions`` is true in config.yaml."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import structlog

from src.autofill import question_log

log = structlog.get_logger()

ROOT = Path(__file__).resolve().parents[2]
#: {job_id: {"at": seconds, "answers": [{"question", "value"}]}}: answers for one application, never for another.
JOB_ANSWERS = ROOT / "data" / "autoapply" / "job_answers.json"
KEEP_DAYS = 14


def on() -> bool:
    try:
        from src.config import read_config

        cfg = read_config()
        return bool((cfg.get("autoapply") or {}).get("read_questions", False))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- answers for one job

def _load() -> dict[str, Any]:
    try:
        return json.loads(JOB_ANSWERS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def job_answers(job_id: str) -> list[dict[str, Any]]:
    return (_load().get(job_id) or {}).get("answers") or []


def _save(state: dict[str, Any]) -> None:
    tmp = JOB_ANSWERS.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, JOB_ANSWERS)


def keep_for_job(job_id: str, question: str, value: Any, fact: str | None = None) -> None:
    from src.autofill.reading import _locked

    with _locked(JOB_ANSWERS):
        now = time.time()
        state = {k: v for k, v in _load().items() if now - float(v.get("at") or 0) < KEEP_DAYS * 86400}
        row = state.setdefault(job_id, {"answers": []})
        row["at"] = now
        row["answers"] = [a for a in row["answers"] if a["question"] != question] \
            + [{"question": question, "value": value, **({"fact": fact} if fact else {})}]
        _save(state)


def assume(job_id: str, fact: dict[str, Any], value: Any) -> None:
    """What the AI's answer took to be so, for the rest of this application: its other wordings must not say otherwise."""
    from src.autofill.reading import _locked

    held = value if fact["kind"] != "yes" else _held(fact, value)
    if held is None:
        return
    with _locked(JOB_ANSWERS):
        state = _load()
        row = state.setdefault(job_id, {"answers": []})
        row["at"] = time.time()
        row.setdefault("assumed", {}).setdefault(fact["name"], {"kind": fact["kind"], "says": fact["says"], "value": held})
        _save(state)


def _supersede(name: str) -> None:
    """The operator has said it: what the AI had answered about it, for a job still open or for later forms, goes."""
    from src.autofill import answering, learn, reading
    from src.autofill.facts import load_facts
    from src.autofill.matcher import norm

    with reading._locked(JOB_ANSWERS):
        state = _load()
        for row in state.values():
            row["answers"] = [a for a in row["answers"] if a.get("fact") != name]
            (row.get("assumed") or {}).pop(name, None)
        _save(state)
    facts, wrong = load_facts(), set()
    for r in learn.load_learned():
        if r.get("by") != "llm":
            continue
        options = [str(o) for o in r.get("options") or []]
        label = reading.kept_label(r.get("ask") or "", options)
        if label is None or label.fact != name:
            continue
        got = answering.answer(label, {"ref": "q", "label": r["ask"], "type": r.get("type") or "text", "options": options}, facts)
        if got.status == "answer" and norm(str(got.value)) != norm(str(r.get("answer"))):
            wrong.add(r["id"])
    if wrong:
        log.info("ai_answers_superseded", fact=name, dropped=learn.drop_rows(wrong))


def asked_as(question: str) -> str:
    return re.sub(r"\s+", " ", (question or "").lower()).strip(" *")


def fit(answers: list[dict[str, Any]], question: str, f: dict[str, Any]) -> Any:
    """The answer to the question among ``answers``, as this field takes it; None when there is none."""
    from src.autofill.matcher import norm

    ftype, options = (f.get("type") or ""), [str(o) for o in f.get("options") or []]
    if ftype == "file" or not (question or "").strip():
        return None
    for a in reversed(answers):
        if asked_as(a["question"]) != asked_as(question) or (ftype == "checkbox") != isinstance(a["value"], bool):
            continue
        if ftype == "checkbox":
            return a["value"]
        picks = a["value"] if isinstance(a["value"], list) else [a["value"]]
        if options:
            picks = [next((o for o in options if norm(o) == norm(str(p))), None) for p in picks]
        if not picks or None in picks:
            continue
        if ftype in ("checkbox_group", "multiselect"):
            return picks
        value = str(picks[0]) if len(picks) == 1 else None if options else ", ".join(map(str, picks))
        # A number box, or one part of a split date, takes digits only.
        digits = ftype == "number" or "dateSection" in f"{f.get('automation_id') or ''} {f.get('id') or ''}"
        if value and not (digits and not re.fullmatch(r"\s*\d+(\.\d+)?\s*", value)):
            return value
    return None


#: (job, follow-up) -> the question whose Yes it is about.
_FOLLOWS: dict[tuple[str, str], str] = {}


def heard(page_request: dict[str, Any], reply: dict[str, Any]) -> None:
    """The endpoint's reply to a match request: which question each "If yes, ..." is about."""
    try:
        job_id = json.loads(page_request["data"]).get("job_id") or ""
        for d in json.loads(reply.get("text") or "{}").get("decisions") or []:
            if d.get("follows"):
                _FOLLOWS[(job_id, asked_as(d.get("question") or ""))] = d["follows"]
    except (ValueError, AttributeError, KeyError):
        return  # not the endpoint's JSON


def follows(question: str, job_id: str) -> str | None:
    """The question answered Yes that this "If yes, ..." is about; None when it isn't known."""
    return _FOLLOWS.get((job_id, asked_as(question))) or question_log.yes_above(job_id, question)


def fill_unknown(page_request: dict[str, Any], reply: dict[str, Any], answers: list[dict[str, Any]]) -> dict[str, Any]:
    """The endpoint's reply to a match request, its unknown boxes filled from ``answers``."""
    from src.autofill.facts import load_facts
    from src.autofill.matcher import years_too

    try:
        asked = json.loads(page_request["data"])
        site = "www.linkedin.com" if "linkedin." in str(asked.get("url") or "") else ""
        fields, given = {f.get("ref"): f for f in asked.get("fields") or []}, []
        out = json.loads(reply.get("text") or "{}")
        for d in out.get("decisions") or []:
            f = fields.get(d.get("ref")) or {}
            value = fit(answers, d.get("question") or f.get("label") or "", f) if d.get("action") == "unknown" else None
            if value is not None:
                d.update(action="fill", value=value, source="run:llm")
                d.pop("reason", None)
                if site:
                    d.update(years_too(d, f, load_facts(), site))
                given.append(d)
    except (ValueError, AttributeError) as exc:  # not the endpoint's JSON (an error page): passed on as it is
        log.info("run_answers_skipped", error=str(exc)[:120])
        return reply
    if given:
        question_log.record(list(fields.values()), given, asked.get("url") or "", job_id=asked.get("job_id"), bot=True, times=0)
    return dict(reply, text=json.dumps(out))


# ---------------------------------------------------------------- one question

def solve(q: dict[str, Any], job: dict[str, Any]) -> dict[str, Any] | None:
    """{"answer", "source", "by": "fact", "fact"}; {"ask": {...}} for a fact the operator must give, asked already or not
    (questions.ask joins it to the open question); None: not this module's. ``q`` as :func:`src.autoapply.drafts.draft` takes it."""
    from src.autoapply import drafts
    from src.autoapply.known_facts import _place
    from src.autofill import answering, reading
    from src.autofill.facts import load_facts
    from src.autofill.kinds import too_short
    from src.autofill.who_applies import asks_who_applies

    question, kind = (q.get("question") or "").strip(), q.get("type") or ""
    options = [str(o) for o in q.get("options") or [] if o]
    if not on() or q.get("note") or kind == "file" or len(question) < 4 or asks_who_applies(question):
        return None
    if kind in ("combobox", "select", "radio") and not options:
        return None  # a list whose options weren't read: nothing to check an answer against
    try:
        label = reading.label_of(question, kind, options)
        assumed = (_load().get(job.get("job_id") or "") or {}).get("assumed") or {}
        with reading.assuming(assumed):
            got = answering.answer(label, {"ref": "q", "label": question, "type": kind or ("radio" if options else "text"),
                                           "options": options, "required": True}, load_facts(), {**job, "location": _place(q, job)})
    except Exception as exc:  # noqa: BLE001 - no AI, or no label: as before
        log.warning("question_not_read", question=question[:120], error=str(exc)[:200])
        return None
    log.info("question_read", question=question[:120], fact=got.fact, status=got.status)
    if got.status != "answer" and drafts.kind(q) == "essay":
        return None  # a long one, or a box for several lines: a plain fact is given, anything else is an essay as before
    if got.status == "answer" and too_short(q, got.value):
        return None  # a fact is part of it at most: the AI writes the whole answer
    if got.status == "answer":
        return {"answer": got.value, "source": f"your saved fact: {got.fact}", "by": "fact", "fact": got.fact}
    fact = None
    if got.status == "pending":
        own = reading.own_facts().get(got.fact) or {}
        fact = {"name": got.fact, "says": own.get("says") or got.fact, "kind": own.get("kind") or "value"}
    elif got.status == "no_fact":
        fact = reading.missing_fact(label)
    if fact:
        return {"ask": {**fact, "opposite": label.opposite,
                        "yes": [options[n - 1] for n in label.yes_options if 0 < n <= len(options)],
                        "no": [options[n - 1] for n in label.no_options if 0 < n <= len(options)]}}
    return None


def _held(fact: dict[str, Any], answer: Any) -> bool | None:
    """Whether the fact is so, from an answer to the question it was asked with. None: it says neither."""
    said = answer[0] if isinstance(answer, list) and len(answer) == 1 else answer
    if isinstance(said, bool):
        return said != bool(fact.get("opposite"))
    word = re.match(r"\s*(yes|no)\b", str(said), re.I)
    yes = True if said in fact.get("yes", ()) else False if said in fact.get("no", ()) else word.group(1).lower() == "yes" if word else None
    return None if yes is None else yes != bool(fact.get("opposite"))


def settle(q: dict[str, Any], answer: Any) -> bool:
    """The operator's reply to a question asked for a fact, saved as that fact. False: it says neither Yes nor No."""
    from src.autofill import reading
    from src.autofill.facts import LEAVE_EMPTY

    fact = q["fact"]
    if answer in (None, "", [], LEAVE_EMPTY):
        return False
    reading.add_fact(fact)
    held = answer if fact["kind"] != "yes" else _held(fact, answer)
    if held is None or not reading.settle_fact(fact["name"], held):
        return False
    _supersede(fact["name"])
    return True


def handle(asks: list[dict[str, Any]], job: dict[str, Any]) -> list[dict[str, Any]]:
    """The asks still to be put to the operator as before, the job waiting. The others got their answer for this job
    (:func:`job_answers`); a missing fact was asked for on the way."""
    from src.autoapply import drafts, questions

    left = []
    for a in asks:
        question = (a.get("question") or "").strip()
        q = {"id": "new", "question": question, "options": [str(o) for o in a.get("all_options") or a.get("options") or []],
             "type": a.get("type") or "", "note": a.get("note"), "section": a.get("section") or "", "company": job.get("company"),
             "jobs": [job["job_id"]] if job.get("job_id") else []}
        got = solve(q, job) if question and job.get("job_id") and not a.get("doubt") else None
        if got is None and question and job.get("job_id") and drafts.about_a_yes(q, job) and (made := drafts.draft(q, job)):
            keep_for_job(job["job_id"], question, made["answer"], None)
            continue
        if got is None:
            left.append(a)
            continue
        value = got.get("answer")
        if value in (None, "", []):
            made = drafts.draft(q, job)
            value = (made or {}).get("answer")
        goes_on = value not in (None, "", [])
        if goes_on:
            keep_for_job(job["job_id"], question, value, (got.get("ask") or {}).get("name") or got.get("fact"))
            if got.get("ask"):
                assume(job["job_id"], got["ask"], value)
        if got.get("ask"):  # always so when nothing answered it
            asked = {**a, "options": q["options"], "fact": got["ask"], "goes_on": goes_on, "answer": value}
            if goes_on:
                questions.ask([asked], job)
            else:
                left.append(asked)
    return left
