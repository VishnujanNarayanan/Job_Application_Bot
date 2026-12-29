"""Who answers a question first (#443, step 2; the operator's choice, 2026-12-28), on every page the bots fill:

1. the operator's own answer to that wording, or one they gave on a form to a wording close to it;
2. the reading: the AI says which saved fact is asked for, code works the answer out;
3. a rule's or another saved answer, unless it is about something else than the question asks. Then it is taken back, and
   the question goes the way of an unanswered one.

A page's new wordings are read together, once. No AI, or none in time: the rules' answers stand. In the operator's own
browser nothing changes: the endpoint answers by rule, at once."""

from __future__ import annotations

import json
import time
from functools import lru_cache
from typing import Any

import structlog

from src.autofill import question_log

log = structlog.get_logger(__name__)

#: The time a page waits for its new wordings to be read.
WAIT_S = 25.0
#: A rule's typed answer that is one of the operator's own details: right only where that detail is asked.
DETAILS = {"full_name", "first_name", "last_name", "email", "phone", "current_company", "current_title", "location", "city", "state",
           "address", "address_line1", "postal_code", "degree", "university"}
ALIKE = {"location": {"city", "state", "country", "lives_in", "address", "preferred_location"}, "city": {"location", "lives_in"},
         "state": {"location", "lives_in"}, "full_name": {"preferred_name", "consent"}, "postal_code": {"address"},
         "address": {"address_line2"}}
#: Rules about the form itself, or that know more of it than the question's words: never read over.
_RULES_KEEP = {"consent_box", "preferred_place", "current_job_start", "today_fact", "employed_here_followup", "phone_country_code",
               "address_line1", "address_line2", "resume"}
#: Worked out from the citizenship and the job's country: a reading picked "European Union citizen" from such a list.
_PERMITS = {"work_authorization", "sponsorship", "permit_fact", "permit_needed"}
_NO_ANSWER = (None, "", [])


def on() -> bool:
    from src.autoapply import reader
    from src.config import settings

    return reader.on() and bool(settings.autoapply.get("read_first", False))


def about_something_else(source: str | None, box: str, fact: str) -> bool:
    """"Which email platforms have you used?" answered with the email address: the rule read a word, not the question."""
    key = (source or "").removeprefix("fact:")
    return (source or "").startswith("fact:") and key in DETAILS and box in ("text", "textarea", "") \
        and fact != key and fact not in ALIKE.get(key, ())


def own_words(facts: Any) -> set[tuple[str, str]]:
    """(source, wording) of every answer the operator gave, not the AI."""
    from src.autofill.matcher import norm

    return {(str(e.get("source")), norm(q)) for e in facts.answers if e.get("by") not in ("llm", "bullet") for q in e.get("asks") or []}


def may_change(d: dict[str, Any], f: dict[str, Any], own: set[tuple[str, str]]) -> bool:
    from src.autofill.matcher import bare_date_box, norm

    source, question = str(d.get("source") or ""), d.get("question") or f.get("label") or ""
    if d.get("value") not in _NO_ANSWER and (d.get("key") in _PERMITS or source.startswith("learned:") and source in {s for s, _ in own}):
        return False
    return bool(question.strip()) and d.get("action") in ("fill", "review", "unknown") and d.get("key") not in _RULES_KEEP \
        and source != "fact:profile" and not source.startswith(("rule:", "run:")) and (f.get("type") or "") not in ("file", "password", "date") \
        and not bare_date_box(question) and (source, norm(question)) not in own


def decide(d: dict[str, Any], f: dict[str, Any], label: Any, facts: Any, job: dict[str, Any]) -> tuple[Any, str]:
    """(answer, who): "read", "rule" (left as it is) or "stopped" (nobody's: the rule's was about something else)."""
    from src.autofill import answering, reading

    rule = d.get("value")
    if label is None:
        return rule, "rule"
    kind = reading.kind_of(label.fact)
    if rule not in _NO_ANSWER and kind == "value" and label.fact != "how_heard" and answering._KEYS.get(label.fact) == d.get("key"):
        return rule, "rule"  # both say the same detail is asked: the rule knows the box's shape (a country code beside the phone)
    said = answering.answer(label, {**f, "ref": "q", "label": d.get("question") or f.get("label") or ""}, facts, job)
    if said.status == "answer" and said.value not in _NO_ANSWER:
        return said.value, "read"
    if rule not in _NO_ANSWER and about_something_else(d.get("source"), f.get("type") or "", label.fact):
        return None, "stopped"
    return rule, "rule"


@lru_cache(maxsize=64)
def _where(job_id: str) -> str:
    from src.autoapply.known_facts import _place

    return _place({}, {"job_id": job_id})


def _labels(asked: list[tuple[str, str, list[str]]]) -> dict[int, Any]:
    from src.autofill import reading
    from src.llm.client import _with_deadline

    got = {i: reading.kept_label(q, o) for i, (q, _b, o) in enumerate(asked)}
    new = [i for i, x in got.items() if x is None]
    if new:
        rows, began = [asked[i] for i in new], time.monotonic()
        try:
            labels = _with_deadline(lambda: reading.read_well(rows), WAIT_S)
            reading.keep(rows, labels)
            got.update(zip(new, labels, strict=True))
        except Exception as exc:  # noqa: BLE001 - the free AIs are used up, or slow: the rules' answers stand
            log.warning("page_not_read", questions=len(new), error=str(exc)[:160])
        log.info("page_read", questions=len(new), seconds=round(time.monotonic() - began, 1))
    return got


def put_first(page_request: dict[str, Any], reply: dict[str, Any]) -> dict[str, Any]:
    """The endpoint's reply to a match request, in the order above."""
    if not on():
        return reply
    try:
        from src.autoapply.reader import _load
        from src.autofill import reading
        from src.autofill.facts import load_facts
        from src.autofill.who_applies import asks_who_applies

        asked, out = json.loads(page_request["data"]), json.loads(reply.get("text") or "{}")
        fields = {f.get("ref"): f for f in asked.get("fields") or []}
        facts, job_id = load_facts(), asked.get("job_id") or ""
        own = own_words(facts)
        todo = [(d, fields.get(d.get("ref")) or {}) for d in out.get("decisions") or []]
        todo = [(d, f) for d, f in todo if may_change(d, f, own) and not asks_who_applies(d.get("question") or f.get("label") or "", ask_ai=False)]
        if not todo:
            return reply
        labels = _labels([((d.get("question") or f.get("label") or "").strip(), f.get("type") or "", [str(o) for o in f.get("options") or []]) for d, f in todo])
        job = {**(out.get("job") or {}), "job_id": job_id, "location": _where(job_id) if job_id else ""}
        changed = []
        with reading.assuming((_load().get(job_id) or {}).get("assumed") or {}):
            for i, (d, f) in enumerate(todo):
                value, who = decide(d, f, labels.get(i), facts, job)
                if who == "rule" or who == "read" and value == d.get("value") and d.get("action") == "fill":
                    continue
                log.info("order_changed", job_id=job_id, question=str(d.get("question"))[:120], who=who, was=str(d.get("value"))[:60],
                         by=d.get("source"), now=str(value)[:60], fact=labels[i].fact)
                d.pop("reason", None)
                d.update(value=value, action="fill" if who == "read" else "unknown", source=f"run:read:{labels[i].fact}" if who == "read" else None)
                if who == "stopped":
                    d.pop("value", None)
                changed.append(d)
        if not changed:
            return reply
        question_log.record(list(fields.values()), changed, asked.get("url") or "", job_id=job_id or None, bot=True, times=0)
        return dict(reply, text=json.dumps(out))
    except Exception as exc:  # noqa: BLE001 - never costs the form the answers it had
        log.warning("order_failed", error=str(exc)[:200])
        return reply
