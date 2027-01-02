"""Two sources answer one question and contradict each other: the AI says which one fits (operator, 2027-01-01).

A rule worked out from the facts and a saved answer can both seem to fit a question ("Are you comfortable working from
the Hyderabad office and relocating?": "Yes" by the rule, "Hyderabad" by a saved answer). Which one went in was decided
by their order, and now and then it was the wrong one. Here a real contradiction, never another way of writing the same
("15" and "15 days"), goes to the AI with the applicant's facts and standing rules. It only chooses; it writes nothing.
Its choice is kept, so one question always gets one answer. Neither fits: the question is open, as one no rule knows.
No AI to be reached: the answer stays as it was, and the application goes on.

Never asked about (:data:`_KEPT_BACK`): pay, contact details and private matters, which the AI is not told, and how the job
was found, whose answers all name the company's own site.
"""

from __future__ import annotations

import copy
import json
import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from datetime import date
from pathlib import Path
from typing import Any

import structlog
from pydantic import BaseModel, Field

log = structlog.get_logger()

KEPT = Path("data/autoapply/settled.json")
WAIT_S = 20  # a form waits this long for the choice, no longer
#: Set while the saved answers alone are asked: no rule's key is looked for.
SAVED_ONLY: ContextVar[bool] = ContextVar("saved_only", default=False)

_KEPT_BACK = frozenset({
    "email", "email_confirm", "phone", "phone_full", "phone_country_code", "address", "address_line1", "address_line2", "postal_code",
    "date_of_birth", "age", "first_name", "last_name", "middle_name", "full_name", "preferred_name", "gender_fact", "pronouns",
    "how_heard", "current_ctc", "expected_ctc", "ctc_both", "pay_basis", "salary_currency", "salutation_fact"})
#: Of the operator's own facts, those no AI is told.
_PRIVATE_FACTS = re.compile(r"race|ethnic|hispanic|tribe|religio|caste|disab|veteran|orientation|gender|marital|health|medical", re.I)

_YES = re.compile(r"^\W*(yes\b|true$|i (?:agree|consent|acknowledge|accept|confirm|am|have|do|will)\b(?! not)|acknowledged?\b|agreed?\b|accept\b|confirm\b)", re.I)
_NO = re.compile(r"^\W*(no\b(?! (?:notice|preference))|false$|i (?:do not|don.t|am not|have not|will not|disagree|decline)\b|never\b)", re.I)


def _said(value: Any) -> str:
    return " / ".join(map(str, value)) if isinstance(value, list) else str(value)


def _side(text: str) -> bool | None:
    return True if _YES.search(text) else False if _NO.search(text) else None


def contradict(a: Any, b: Any) -> bool:
    """They say different things, not the same thing in other words."""
    from src.autofill.matcher import norm

    a, b = _said(a), _said(b)
    x, y = norm(a), norm(b)
    if not x or not y or f" {x} " in f" {y} " or f" {y} " in f" {x} ":
        return False
    one, two = _side(a), _side(b)
    if one is not None and two is not None:
        return one != two
    n, m = (set(re.findall(r"\d+(?:\.\d+)?", t)) for t in (x, y))
    if n and m:
        return not n & m
    return True


def opposite(a: Any, b: Any) -> bool:
    """One says Yes, the other No."""
    one, two = _side(_said(a)), _side(_said(b))
    return one is not None and two is not None and one != two


def standing(facts: Any) -> list[str]:
    """What the applicant has settled once for every form, in plain words: what any AI that answers for them is told."""
    v = facts.values
    out = []
    if v.get("years_experience") is not None:
        years = max(2, round(float(v["years_experience"])))
        out.append(f"Years of experience, in anything that is asked about: {years}. When every choice offered is above that, the lowest one. Never 0, never none, "
                   "also for a tool the facts do not show.")
    out.append("Experience with a skill, tool or kind of work, asked as Yes / No: Yes. A licence, credential, degree or employer: Yes only when the facts show it.")
    if v.get("notice_days") is not None:
        out.append(f"Notice period: {int(v['notice_days'])} days, not being served yet. Able to join immediately or within a month: Yes.")
    home = str(v.get("citizenship") or v.get("country") or "").strip()
    if home:
        out.append(f"Citizen of {home} and of no other country. Lives in {home}.")
        # Each case with its own Yes or No: told in one sentence, the AI took the right "Yes" to a visa for the US for wrong (2027-01-01).
        out.append(f"Visa or sponsorship needed, for a job in {home} or where no country is named: No. For a job in any other country, when the question names it: Yes.")
        out.append(f"Allowed to work in {home}: Yes. Allowed to work in any other country without a visa: No.")
        out.append(f"Living in, based in, or able to come to or move to any place in {home}: Yes. Located in another country: No.")
    english = next((a.get("answer") for a in facts.answers if a.get("key") == "english" and a.get("answer")), None)
    if english:
        out.append(f"English, written and spoken: {_said(english)}.")
    out.append("How the job was found: the company's own website. Not referred by anyone.")
    out.append("Terms, privacy notices, background checks, candidate declarations and other conditions of applying: agreed, accepted, never rejected.")
    try:
        from src.autofill.reading import own_facts

        for name, row in own_facts().items():
            value = row.get("value")
            if value in (None, "", []) or _PRIVATE_FACTS.search(f"{name} {row.get('says')}"):
                continue
            out.append(f"{row.get('says') or name}: " + (("Yes" if value else "No") if isinstance(value, bool) else _said(value)))
    except Exception as exc:  # noqa: BLE001 - the lines above still hold
        log.warning("standing_no_own_facts", error=str(exc)[:160])
    return out


_SYSTEM = """A job application form asks a question, and two sources give answers that contradict each other. Say which answer fits the question.
Read exactly what is asked: a question for a Yes or No is not answered by a place, and one about notice is not answered by a start date.
The applicant's standing rules come first. Reply 1 or 2; reply 0 only when neither is a true answer to this question."""


class Choice(BaseModel):
    """Which answer fits."""

    answer: int = Field(description="1 or 2: the answer that fits the question and the applicant's rules. 0: neither does.")


def _ask(text: str) -> int:
    from src.llm.client import complete, only_providers, spare_providers

    with only_providers(["groq", "gemini-free", *spare_providers(), "openrouter"]):
        return complete(Choice, text, system=_SYSTEM).answer


def _kept() -> dict[str, int]:
    try:
        return json.loads(KEPT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def choose(question: str, options: list[str], one: Any, two: Any, facts: Any, job: dict[str, Any] | None = None) -> int | None:
    """1, 2, or 0 for neither; None when no AI could be asked."""
    place = str((job or {}).get("location") or "")
    key = json.dumps([re.sub(r"\s+", " ", question).strip().lower()[:800], sorted(options)[:40], _said(one), _said(two)], ensure_ascii=False)
    kept = _kept()
    if kept.get(key) in (0, 1, 2):
        return kept[key]
    text = "\n\n".join(filter(None, [
        f"QUESTION: {question[:1500]}", "OPTIONS:\n" + "\n".join(f"- {o}" for o in options[:40]) if options else "",
        f"THE JOB IS IN: {place}" if place else "", f"ANSWER 1: {_said(one)[:400]}", f"ANSWER 2: {_said(two)[:400]}",
        "THE APPLICANT'S STANDING RULES:\n" + "\n".join(f"- {x}" for x in standing(facts))]))
    pool = ThreadPoolExecutor(1)
    try:
        said = int(pool.submit(_ask, text).result(timeout=WAIT_S))
    except Exception as exc:  # noqa: BLE001 - no AI: the order decides, as before
        log.warning("settle_no_ai", question=question[:160], error=str(exc)[:160])
        return None
    finally:
        pool.shutdown(wait=False)
    if said not in (0, 1, 2):
        return None
    log.info("answers_settled", question=question[:160], one=_said(one)[:60], two=_said(two)[:60], choice=said)
    KEPT.parent.mkdir(parents=True, exist_ok=True)
    tmp = KEPT.with_suffix(".tmp")
    tmp.write_text(json.dumps({**_kept(), key: said}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(KEPT)
    return said


def settled(fields: list[dict[str, Any]], decisions: list[dict[str, Any]], facts: Any, job: dict[str, Any] | None = None, site: str = "",
            today: date | None = None, prefilled: list[str] | None = None) -> list[dict[str, Any]]:
    """``decisions``, each contradiction between the rules and the saved answers settled. Only for the bots: the operator's
    own browser stays instant."""
    from src.autofill import kinds
    from src.autofill.matcher import _match_form, question_text

    def answers(d: dict[str, Any]) -> bool:
        return d.get("action") == "fill" and d.get("value") not in (None, "", []) and d.get("key") not in _KEPT_BACK \
            and str(d.get("source") or "").removeprefix("fact:") not in _KEPT_BACK

    def saved(d: dict[str, Any]) -> bool:
        return str(d.get("source") or "").startswith(("learned:", "answers:"))

    picked = [i for i, d in enumerate(decisions) if answers(d) and fields[i].get("type") not in ("file", "checkbox")]
    by_saved = [i for i in picked if saved(decisions[i])]
    by_rule = [i for i in picked if str(decisions[i].get("source") or "").startswith("fact:") and _side(_said(decisions[i]["value"])) is not None]
    other: dict[int, dict[str, Any]] = {}
    if by_saved:
        bare = copy.copy(facts)
        bare.answers = []
        ruled = _match_form(fields, bare, job, site, today, prefilled, True)
        other.update({i: ruled[i] for i in by_saved if contradict(decisions[i]["value"], ruled[i].get("value") or "")})
    if by_rule:
        token = SAVED_ONLY.set(True)
        try:
            for i, d in zip(by_rule, _match_form([fields[i] for i in by_rule], facts, job, site, today, None, True)):
                if saved(d) and opposite(decisions[i]["value"], d.get("value") or ""):
                    other[i] = d
        finally:
            SAVED_ONLY.reset(token)
    out = list(decisions)
    for i, d in other.items():
        if not answers(d):
            continue
        f, question = fields[i], question_text(fields[i]) or str(decisions[i].get("question") or "")
        if kinds.misfit(question, d.get("key"), d.get("source"), d["value"], f.get("options"), str(f.get("group") or ""), str(f.get("type") or "text")):
            continue  # no answer to this question at all ("Kerala" to "Are you employed by a state?"): nothing to settle
        said = choose(question, [str(o) for o in fields[i].get("options") or []], decisions[i]["value"], d["value"], facts, job)
        if said == 2:
            out[i] = {**d, "ref": decisions[i].get("ref"), "question": decisions[i].get("question") or question}
        elif said == 0:
            out[i] = {"ref": decisions[i].get("ref"), "action": "unknown", "key": None, "source": None, "required": bool(fields[i].get("required")),
                      "question": decisions[i].get("question") or question, "reason": "the rules and the saved answers contradict each other, and neither fits"}
    return out
