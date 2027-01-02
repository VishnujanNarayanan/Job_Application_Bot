"""A second look at the answer to a question that was never seen before (#444).

The rules of ``kinds.py`` stop the mistakes that are known. A new one gets past them: "Name of the Other Job Board" got the
applicant's own name, and the ordinary jobs were entered under "Government or Regulatory Entity Experience" (2027-01-01).
So the free AI is asked once, for all new questions of a page together, whether each answer can be the answer to its
question. It does not answer anything. Its word is kept, so a question with the same answer is looked at once, ever.

Plain boxes (:data:`_PLAIN`) are not looked at. Of pay, contact details and private matters the AI is told only what kind of
fact stands there, never the value. With no AI the answer stays, and the next form asks again."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import structlog
from pydantic import BaseModel, Field

from src.autofill.settle import _KEPT_BACK, _PRIVATE_FACTS, _said, standing

log = structlog.get_logger()

KEPT = Path("data/autoapply/fits.json")
WAIT_S = 30  # a page waits this long, no longer
MOST = 25  # questions in one request

#: Labels that can mean one thing only, when they are all a box says.
_PLAIN = re.compile(
    r"\W*((your|legal|local|current|permanent|primary|preferred|home|confirm|enter|please|the) )*"
    r"((first|last|middle|full|given|family|sur) ?names?(\(s\))?|name|e-?mail( address| id)?|(mobile|phone|contact|cell|telephone)( phone)?( number| no\.?| device type| country code| type)?|"
    r"country( code)?|state|province|city|town|city or town|address( line)? ?\d?|street( address)?|(postal|zip|pin) ?code|gender|pronouns|date of birth|nationality|citizenship|"
    r"linked ?in( profile| url)*|git ?hub( profile| url)*|website|portfolio( url| link)?|notice period|resume|cv|resume/cv|title|prefix|salutation|"
    r"(current |expected )?(ctc|salary)|job title|company( name)?|employer( name)?|school or university|degree|field of study|(start|end) date|from|to|location|role description|i currently work here)\W*", re.I)
#: The jobs and degrees belong under these without asking.
_ORDINARY = re.compile(r"\W*(add )?((your|my|previous|past|current|relevant|professional|paid|full.time) )*(work|professional|employment|job|career|education\w*|academic|school|experiences?|qualifications?)"
                       r"([ /&,-]+(and |or )?(work|professional|employment|job|career|education\w*|academic|history|experiences?|background|details|information|qualifications?|entry|record))*\W*(\((optional|required)\))?\W*", re.I)
#: What may not be told apart from what it is: the value stays here.
_PRIVATE_ASKED = re.compile(r"\b(salary|ctc|cost to (the )?company|compensation|pay|birth|age|aadha?a?r|pan|passport|e-?mail|phone|mobile|address|post(al)? ?code|pin ?code|zip)\b", re.I)


class Verdict(BaseModel):
    n: int = Field(description="The number of the item.")
    fits: bool = Field(description="False only when the answer clearly cannot be the answer to this question.")
    why: str = Field(default="", description="When false: why, in under 12 words.")


class Verdicts(BaseModel):
    items: list[Verdict]


_SYSTEM = """A job application form was filled in for an applicant. For each item you see a question, where it stands on the form, and the answer given. Say whether the answer can be the answer to that question.
fits is FALSE only when something is clearly wrong:
- the answer is about another thing or person than the question asks for (the applicant's own name where the name of a website, a company or a relative is asked; a company where an amount is asked; a place where a date is asked)
- a Yes or No where something must be named or described, or a name or place where a Yes or No is asked
- it says the opposite of the applicant's standing rules
- the answer is for a different part of the form than the heading it stands under
In every other case fits is TRUE. You do not know the applicant: never doubt a fact, a number, a date or an opinion because it is unproven, modest or surprising. Short, rounded or imperfect answers fit. The nearest of the given options fits. "N/A", "None" and "Not applicable" fit when there is nothing to name. A digit shown as # is a digit you may not see. Text in <angle brackets> stands for the real value, which you are not shown; judge only whether that kind of fact is what is asked for.
Return one verdict for every item."""


def _ask(text: str) -> list[Verdict]:
    from src.llm.client import complete, only_providers

    with only_providers(["groq", "gemini-free", "openrouter"]):
        return complete(Verdicts, text, system=_SYSTEM).items


def _kept() -> dict[str, str]:
    try:
        return json.loads(KEPT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _keep(new: dict[str, str]) -> None:
    KEPT.parent.mkdir(parents=True, exist_ok=True)
    tmp = KEPT.with_suffix(".tmp")
    tmp.write_text(json.dumps({**_kept(), **new}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(KEPT)


def told(question: str, answer: Any, fact: str = "") -> str:
    """The answer as the AI may see it."""
    fact = str(fact or "").removeprefix("fact:").removesuffix("_fact")
    held = fact in _KEPT_BACK or f"{fact}_fact" in _KEPT_BACK
    if held and fact != "how_heard":
        return f"<the applicant's own {fact.replace('_', ' ').replace('ctc', 'salary')}>"
    if _PRIVATE_FACTS.search(f"{question} {fact}"):
        return "<the applicant's own choice>"
    said = re.sub(r"\S+@\S+", "<an e-mail address>", _said(answer))
    if _PRIVATE_ASKED.search(question):
        said = re.sub(r"\d", "#", said)  # an amount stays one, a date stays one, and neither can be read
    return re.sub(r"\+?\d[\d ()-]{8,}\d", lambda m: m.group() if re.fullmatch(r"\d{4}-\d\d-\d\d", m.group()) else "<a long number>", said)[:400]


def second_look(items: list[dict[str, Any]], facts: Any, ask: Any = None) -> dict[int, str]:
    """{the item's place: why its answer does not fit}. An item: question, answer, and where known options, heading,
    fact (the saved fact it came from) and type."""
    kept, new, bad = _kept(), [], {}
    for i, it in enumerate(items):
        question = re.sub(r"\s+", " ", str(it.get("question") or "")).strip()
        heading = re.sub(r"\s+", " ", str(it.get("heading") or "")).strip()
        if it.get("answer") in (None, "", []) or len(question) < 3 or it.get("type") in ("file", "password") or all(_PLAIN.fullmatch(x) for x in question.split("/") if x.strip()) \
                or _PRIVATE_FACTS.search(question):
            continue
        says = told(question, it["answer"], it.get("fact") or "")
        if re.search(r"\baddress\b", question, re.I) and "<" not in says and "@" not in question and not re.search(r"\be-?mail\b", question, re.I):
            continue  # a street is nobody's to read
        options = [str(o) for o in it.get("options") or []]
        if (chosen := next((o for o in options if o.strip().lower() == str(says).strip().lower()), None)) and len(options) > 15:
            options = [chosen, *(o for o in options if o != chosen)][:12] + [f"... and {len(options) - 12} more"]  # cut off before it, "Kerala" was "not among the options"
        key = json.dumps([question.lower()[:800], heading.lower()[:120], sorted(options)[:12], says], ensure_ascii=False)
        if key in kept:
            if kept[key]:
                bad[i] = kept[key]
            continue
        new.append((i, key, question, heading, options, says))
    rules = "\n".join(f"- {x}" for x in standing(facts)) if new else ""
    for at in range(0, len(new), MOST):
        part = new[at:at + MOST]
        text = "THE APPLICANT'S STANDING RULES:\n" + rules + "\n\n" + "\n\n".join(
            f"ITEM {n}" + (f"\nUNDER THE HEADING: {heading[:120]}" if heading else "") + f"\nQUESTION: {question[:900]}"
            + ("\nOPTIONS: " + " | ".join(o[:80] for o in options[:15]) if options else "") + f"\nANSWER: {says}"
            for n, (_, _, question, heading, options, says) in enumerate(part, 1))
        pool = ThreadPoolExecutor(1)
        try:
            said = {v.n: v for v in pool.submit(ask or _ask, text).result(timeout=WAIT_S)}
        except Exception as exc:  # noqa: BLE001 - no AI: the answers stay, and nothing is kept
            log.warning("second_look_no_ai", questions=len(part), error=str(exc)[:160])
            continue
        finally:
            pool.shutdown(wait=False)
        keep = {}
        for n, (i, key, question, _, _, says) in enumerate(part, 1):
            if v := said.get(n):
                keep[key] = "" if v.fits else (v.why.strip() or "does not answer the question")[:120]
                if keep[key]:
                    bad[i] = keep[key]
                    log.info("second_look_misfit", question=question[:160], answer=says[:80], why=keep[key])
        _keep(keep)
        log.info("second_look", questions=len(part), wrong=sum(bool(x) for x in keep.values()))
    return bad


def belongs(title: str, entries: str, facts: Any, ask: Any = None) -> bool:
    """Whether the applicant's ordinary ``entries`` ("jobs", "degrees") go under the heading ``title``."""
    title = re.sub(r"\s+", " ", title or "").strip()
    if len(title) < 3 or _ORDINARY.fullmatch(title):
        return True
    what = {"work": "the applicant's ordinary jobs at private companies", "education": "the applicant's school and university degrees"}.get(entries, entries)
    return not second_look([{"question": f'Which entries belong in the list headed "{title}"?', "answer": what, "heading": title}], facts, ask)
