"""What a form question asks, read by an AI once per wording (#443).

The AI never answers. It labels the question: which saved fact decides it, the places and the number it names,
whether it asks about anywhere *but* those places, whether its Yes means the opposite, and when it applies at all.
:func:`truth` then works the answer out from the facts, so one label always gives one answer."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Literal

import yaml
from pydantic import BaseModel, Field

FACTS = Path(__file__).resolve().parents[2] / "config" / "question_facts.yaml"

_SYSTEM = """You label questions from job application forms. You never answer them. Give one item for every numbered \
question, with its number as n.

fact: the one name from the list below that decides the answer. Choose by meaning, not by shared words.
places: the countries, states or cities it names, as full English names ("Indian" is India, "US" is United States). \
Empty when it names none ("this country", "the job's location").
other_than: true when it asks about any place OTHER than those named.
opposite: true when answering Yes would mean the fact's statement is FALSE ("Can you work without sponsorship?", \
"Are you under 18?", "Are you free of any non-compete?").
enough: true only when knowing that one fact, exactly as it is described below, settles the answer. false when it is merely \
the nearest one, or the question is about something the list does not have: someone with the fact could still answer either way.
asks: yes_no when Yes or No answers it; which when it wants one or more named things ("Which tools have you used?"); \
amount for a number, sum or date; words for anything written out.
number, unit: a number the question sets as a limit, and its unit (years, days, months, percent, age).
subject: for skill, years_skill, self_rating, licence, languages, identity_card, degree_completed: what it names, in a few words. \
For employed_here: the company it names, if any.
condition: when the question is only for some people ("If you are not a citizen of India, ..."), the condition's words. Else empty.

Facts:
"""


class Label(BaseModel):
    n: int
    fact: str
    enough: bool = False
    asks: str = "yes_no"
    places: list[str] = Field(default_factory=list)
    other_than: bool = False
    opposite: bool = False
    number: float | None = None
    unit: str = ""
    subject: str = ""
    condition: str = ""


class Labels(BaseModel):
    items: list[Label]


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict[str, str]]:
    return yaml.safe_load(FACTS.read_text())


def kind_of(fact: str) -> str | None:
    return next((k for k, facts in catalog().items() if fact in facts), None)


def key(question: str, options: Iterable[Any] = ()) -> str:
    """The same wording with the same options is the same question, on any site."""
    from src.autofill.matcher import norm

    return " | ".join([norm(question), *sorted(norm(str(o)) for o in options)][:60])


def _ask(rows: list[tuple[str, str, list[str]]]) -> str:
    out = []
    for i, (question, box, options) in enumerate(rows, 1):
        said = " / ".join(str(o)[:60] for o in options[:12])
        text = re.sub(r"\s+", " ", question)[:500]
        out.append(f"{i}. {text} [{box or 'text'}{': ' + said if said else ''}]")
    return "\n".join(out)


def read(rows: list[tuple[str, str, list[str]]]) -> list[Label | None]:
    """A label for each (question, kind of box, options); None where the AI gave none, or named no listed fact."""
    from src.llm.client import complete

    names = "\n".join(f"- {name}: {says}" for facts in catalog().values() for name, says in facts.items())
    got = {x.n: x for x in complete(Labels, _ask(rows), system=_SYSTEM + names).items}
    return [x if (x := got.get(i)) and kind_of(x.fact) else None for i in range(1, len(rows) + 1)]


_CHECK = """Each item has a statement about a job applicant and a question from a form. You know NOTHING else about the \
applicant. For each item, with its number as n:
if_true: suppose you know for certain the statement IS true. The honest answer to the question: yes, no, or cannot_tell.
if_false: suppose you know for certain the statement is NOT true, its exact opposite holds ("is NOT a citizen of India", \
"does NOT need a visa"). The honest answer to the question: yes, no, or cannot_tell. This is a known fact, not missing information.
Say cannot_tell whenever the statement is about a different matter, even a close one: someone never convicted of a crime \
may still have been bankrupt; someone who may work in a country may never have held a visa."""


class Follows(BaseModel):
    n: int
    if_true: Literal["yes", "no", "cannot_tell"]
    if_false: Literal["yes", "no", "cannot_tell"]


class Checks(BaseModel):
    items: list[Follows]


def statement(label: Label) -> str:
    """The label's fact as a full statement, with the places and the subject the question names."""
    says = "The applicant " + catalog()["yes"][label.fact]
    if label.places:
        says += f" [the place: {'anywhere other than ' if label.other_than else ''}{' or '.join(label.places)}]"
    if label.subject:
        says += f" [named: {label.subject}]"
    return says + (f" [limit: {label.number:g} {label.unit}]" if label.number is not None else "")


def check(questions: list[str], labels: list[Label | None]) -> list[Label | None]:
    """The labels whose fact really decides the question. Asked apart from the reading, without its choice being
    named: a fact missing from the list was otherwise forced onto the nearest one (7 of 16, 2026-12-27)."""
    from src.llm.client import complete

    at = [i for i, x in enumerate(labels) if x and kind_of(x.fact) == "yes" and x.asks == "yes_no"]
    if not at:
        return labels
    asked = "\n".join(f"{n}. STATEMENT: {statement(labels[i])}\n   QUESTION: {questions[i][:500]}" for n, i in enumerate(at, 1))
    said = {x.n: x for x in complete(Checks, asked, system=_CHECK).items}
    out = list(labels)
    for n, i in enumerate(at, 1):
        got = said.get(n)
        fits = got and {got.if_true, got.if_false} == {"yes", "no"} and (got.if_true == "no") == labels[i].opposite
        out[i] = labels[i].model_copy(update={"enough": bool(fits)})
    return out


def truth(label: Label, facts: dict[str, Any]) -> bool | None:
    """Whether the question's own answer is Yes. None: not a Yes / No fact, or not known: asked, never guessed.

    ``facts``: each Yes / No fact's saved value; ``citizenship``, ``lives_in``, ``permanent_resident`` and
    ``work_right`` hold the places it is true for, lower case; ``job_country`` the job's."""
    if kind_of(label.fact) != "yes" or label.asks != "yes_no" or not label.enough:
        return None
    held = facts.get(label.fact)
    if label.fact in ("citizenship", "lives_in", "permanent_resident", "work_right", "sponsorship"):
        have = {str(p).lower() for p in (facts.get("work_right" if label.fact == "sponsorship" else label.fact) or ())}
        named = {p.lower() for p in label.places} or ({str(facts["job_country"]).lower()} if facts.get("job_country") else set())
        if not named or (not have and label.fact != "permanent_resident"):
            return None
        value = bool(have - named) if label.other_than else bool(have & named)
        if label.fact == "sponsorship":
            value = not value
    elif label.fact == "adult":
        if facts.get("age") is None:
            return None
        value = facts["age"] >= (label.number or 18)
    elif label.fact == "start_immediately" and label.number is not None and facts.get("notice_days") is not None:
        days = label.number * {"month": 30, "week": 7}.get(label.unit.rstrip("s").lower(), 1)
        value = bool(held) or facts["notice_days"] <= days
    elif label.fact in ("identity_card", "licence"):
        # The one named, looked up: "holds the named document" said Yes for any document at all.
        words = set(re.findall(r"[a-z]+", label.subject.lower()))
        value = next((bool(v) for name, v in (held or {}).items() if set(name.split()) <= words), None)
        if value is None:
            return None
    elif held is None:
        return None
    else:
        value = bool(held)
    return value != label.opposite
