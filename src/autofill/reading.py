"""What a form question asks, read by an AI once per wording (#443).

The AI never answers. It labels the question: which saved fact decides it, the places and the number it names,
whether it asks about anywhere *but* those places, whether its Yes means the opposite, which options say Yes, and
when it applies at all. A second look, apart from the first, says whether that fact really decides it. The label is
kept by wording and options, so the same question on any site needs no AI again.
:mod:`src.autofill.answering` works the answer out from the label and the facts, so one label always gives one answer.

No fact's value is ever sent to the AI: only the question, its options and what each fact is about."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Literal

import structlog
import yaml
from pydantic import BaseModel, Field, field_validator

log = structlog.get_logger()

_ROOT = Path(__file__).resolve().parents[2]
FACTS = _ROOT / "config" / "question_facts.yaml"
#: Facts the operator added by answering on Telegram: {name: {kind, says, value}}; value null: asked, not answered yet.
OWN = _ROOT / "data" / "own_facts.yaml"
KEPT = _ROOT / "data" / "question_labels.json"
FREE = ["groq", "gemini-free"]  # never the paid key

_SYSTEM = """You label questions from job application forms. You never answer them. Give one item for every numbered \
question, with its number as n. Leave out every field that is empty or false.

fact: the one name from the list below that decides the answer. Choose by meaning, not by shared words. When none does, "other".
places: the countries, states or cities it names, as full English names ("Indian" is India, "US" is United States). \
Empty when it names none ("this country", "the job's location"). Never the places in its options.
other_than: true when it asks about any place OTHER than those named.
opposite: true when answering Yes would mean the fact's statement is FALSE ("Can you work without sponsorship?", \
"Are you under 18?", "Are you free of any non-compete?").
asks: yes_no when Yes or No answers it, also when the options say it in longer words or it goes on "If yes, give details"; which when it wants one or more named \
things ("Which tools have you used?"); amount for a number, sum or date; words for anything written out. A bare heading \
("Website", "Date of birth") asks for that thing itself.
number, unit: a number the question sets as a limit, and its unit (years, days, weeks, months, percent, age).
subject: for skill, years_skill, self_rating, licence, languages, identity_card, national_id_number, marks, place_of_birth, \
degree_completed: what it names, in a few words. For employed_here: the company it names, if any.
condition: when the question is only for some people ("If you are not a citizen of India, ..."), the condition's words. Else empty. \
"If hired, ..." and "If selected, ..." are no conditions.
yes_options, no_options: only for yes_no whose options are not simply Yes and No: the numbers of the options that answer Yes to \
the question, and of those that answer No. Leave out options that are neither ("Prefer not to say").
statement: only when fact is other and the question is about the applicant: the one thing that decides it, as a general statement that \
fits every wording of the question on any form, starting with a verb ("owns a car", "has published research papers"). For something other \
than Yes or No, what it is ("shoe size"). Empty when the question makes no sense alone (one box of a date, "Role description").
this_job_only: true only when fact is other and the answer would be another for the next job or company. Naming the company is not enough: \
"Have you applied to Acme before?" and "Will Acme need to sponsor you?" are asked by every company.

Facts:
"""


class Label(BaseModel):
    n: int = 0
    fact: str = "other"
    enough: bool = False  # set by check(), never by the reading
    asks: str = "yes_no"
    places: list[str] = Field(default_factory=list)
    other_than: bool = False
    opposite: bool = False
    number: float | None = None
    unit: str = ""
    subject: str = ""
    condition: str = ""
    yes_options: list[int] = Field(default_factory=list)
    no_options: list[int] = Field(default_factory=list)
    statement: str = ""
    this_job_only: bool = False
    looked: str = ""  # what the second look said, to read afterwards


class _Read(BaseModel):
    """What the AI sends: loose types, for models that write "" for no list or "5" for 5. Groq refuses the whole
    reply over one of them otherwise."""

    n: int
    fact: str = "other"
    asks: str = "yes_no"
    places: list[str] | str | None = None
    other_than: bool | None = None
    opposite: bool | None = None
    number: float | str | None = None
    unit: str | None = None
    subject: str | None = None
    condition: str | None = None
    yes_options: list[int] | str | None = None
    no_options: list[int] | str | None = None
    statement: str | None = None
    this_job_only: bool | None = None

    @field_validator("number")
    @classmethod
    def _figure(cls, v: Any) -> Any:
        got = re.search(r"\d+(?:\.\d+)?", str(v)) if v is not None else None
        return float(got.group()) if got else None

    def label(self) -> Label:
        given = {k: v for k, v in self.model_dump().items() if v not in (None, "")}
        for k in ("places",):
            if isinstance(given.get(k), str):
                given[k] = [p.strip() for p in given[k].split(",") if p.strip()]
        for k in ("yes_options", "no_options"):
            if isinstance(given.get(k), str):
                given[k] = [int(x) for x in re.findall(r"\d+", given[k])]
        return Label(**given)


class Labels(BaseModel):
    items: list[_Read]


# ---------------------------------------------------------------- the facts there are

def own_facts() -> dict[str, dict[str, Any]]:
    try:
        return yaml.safe_load(OWN.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}


def catalog() -> dict[str, dict[str, str]]:
    """kind -> {fact: what it says}, the operator's own added facts included."""
    out = {k: dict(v) for k, v in yaml.safe_load(FACTS.read_text(encoding="utf-8")).items()}
    for name, f in own_facts().items():
        out["yes" if f.get("kind") == "yes" else "value"].setdefault(name, str(f.get("says") or ""))
    return out


def kind_of(fact: str) -> str | None:
    return next((k for k, facts in catalog().items() if fact in facts), None)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(path.suffix + ".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def add_fact(label: Label) -> str | None:
    """A new fact, without a value yet, from a label no listed fact fits; its name. In the list at once, so the next
    wording of the same thing finds it and is not asked again."""
    says = re.sub(r"\s+", " ", label.statement).strip(" .")
    name = "_".join(re.findall(r"[a-z0-9]+", says.lower())[:7])
    if not name:
        return None
    with _locked(OWN):
        facts = own_facts()
        if name not in facts and kind_of(name) is None:
            facts[name] = {"kind": "yes" if label.asks == "yes_no" else "value", "says": says, "value": None}
            _write(OWN, yaml.safe_dump(facts, sort_keys=False, allow_unicode=True))
            log.info("own_fact_added", fact=name)
    return name


def settle_fact(name: str, value: Any) -> bool:
    """The operator's answer, as the fact's value."""
    with _locked(OWN):
        facts = own_facts()
        if name not in facts:
            return False
        facts[name]["value"] = value
        _write(OWN, yaml.safe_dump(facts, sort_keys=False, allow_unicode=True))
    log.info("own_fact_settled", fact=name)
    return True


# ---------------------------------------------------------------- reading

def _ask(rows: list[tuple[str, str, list[str]]]) -> str:
    out = []
    for i, (question, box, options) in enumerate(rows, 1):
        said = " / ".join(f"({n}) {str(o)[:120]}" for n, o in enumerate(options[:15], 1))
        text = re.sub(r"\s+", " ", question)[:900]
        out.append(f"{i}. {text} [{box or 'text'}{': ' + said if said else ''}]")
    return "\n".join(out)


def read(rows: list[tuple[str, str, list[str]]]) -> list[Label | None]:
    """A label for each (question, kind of box, options); None where the AI gave none."""
    from src.llm.client import complete, only_providers

    listed = catalog()
    names = "\n".join(f"- {name}: {says}" for facts in listed.values() for name, says in facts.items())
    known = {name for facts in listed.values() for name in facts}
    with only_providers(FREE):
        got = {x.n: x.label() for x in complete(Labels, _ask(rows), system=_SYSTEM + names).items}
    return [x.model_copy(update={"fact": x.fact if x.fact in known else "other", "enough": False}) if (x := got.get(i)) else None
            for i in range(1, len(rows) + 1)]


_CHECK = """Each item has a statement about a job applicant and a question from a form. You know NOTHING else about the \
applicant. For each item, with its number as n:
if_true: suppose you know for certain the statement IS true. The honest answer to the question: yes, no, or cannot_tell.
if_false: suppose you know for certain the statement is NOT true, its exact opposite holds ("is NOT a citizen of India", \
"does NOT need a visa"). The honest answer to the question: yes, no, or cannot_tell. This is a known fact, not missing information.
Say cannot_tell whenever the statement is about a different matter, even a close one: someone never convicted of a crime \
may still have been bankrupt; someone who may work in a country may never have held a visa."""

_CHECK_VALUE = """Each item has one piece of information about a job applicant and a question from a form. For each item, with its \
number as n: gives is yes when that piece of information, once known, is itself the complete and direct answer to the question, a change of \
unit or a pick from the options included. A bare heading ("Date of Birth", "Country") asks for that very thing: yes. no when the question wants something else, even something close (a manager's name is not the \
applicant's name; the date of a certificate is not the date of a degree), or more than that. Send every item through the tool."""


class Follows(BaseModel):
    n: int
    if_true: Literal["yes", "no", "cannot_tell"]
    if_false: Literal["yes", "no", "cannot_tell"]


class Checks(BaseModel):
    items: list[Follows]


class Gives(BaseModel):
    n: int
    gives: Literal["yes", "no"]


class ValueChecks(BaseModel):
    items: list[Gives]


def statement(label: Label) -> str:
    """The label's fact as a full statement, with the places and the subject the question names."""
    facts = catalog()
    says = "The applicant " + facts["yes"][label.fact] if label.fact in facts["yes"] else facts["value"][label.fact]
    if label.subject:  # the thing itself in the sentence, as far as the fact has a place for it
        says, had = re.sub(r"\bthe named [a-z]+(,[^()]*? or [a-z ]+| or [a-z ]+)?$", label.subject, says), says
        if says != had:
            label = label.model_copy(update={"subject": ""})
    if label.places:
        says += f" [the place: {'anywhere other than ' if label.other_than else ''}{' or '.join(label.places)}]"
    if label.subject:
        says += f" [named: {label.subject}]"
    return says + (f" [limit: {label.number:g} {label.unit}]" if label.number is not None else "")


def check(questions: list[str], labels: list[Label | None]) -> list[Label | None]:
    """The labels, each with whether its fact really decides the question. Asked apart from the reading, without its
    choice being named: a fact missing from the list was otherwise forced onto the nearest one (7 of 16, 2026-12-27)."""
    from src.llm.client import complete, only_providers

    listed = catalog()
    out = [x and x.model_copy(update={"enough": False}) for x in labels]
    yes = [i for i, x in enumerate(labels) if x and x.fact in listed["yes"] and x.asks == "yes_no"]
    # A thing the fact is only the name of ("Which tools have you used?") is no Yes / No: checked as a value.
    value = [i for i, x in enumerate(labels) if x and i not in yes and (x.fact in listed["yes"] or x.fact in listed["value"])]

    def asked(at: list[int]) -> str:
        return "\n".join(f"{n}. {'STATEMENT' if at is yes else 'INFORMATION'}: {statement(labels[i])}\n   QUESTION: "
                         f"{re.sub(chr(10), ' ', questions[i])[:900]}" for n, i in enumerate(at, 1))

    with only_providers(FREE):
        if yes:
            said = {x.n: x for x in complete(Checks, asked(yes), system=_CHECK).items}
            for n, i in enumerate(yes, 1):
                got = said.get(n)
                fits = got and {got.if_true, got.if_false} == {"yes", "no"} and (got.if_true == "no") == labels[i].opposite
                out[i] = labels[i].model_copy(update={"enough": bool(fits), "looked": f"{got.if_true}/{got.if_false}" if got else ""})
        if value:
            gives = {x.n: x.gives for x in complete(ValueChecks, asked(value), system=_CHECK_VALUE).items}
            for n, i in enumerate(value, 1):
                out[i] = labels[i].model_copy(update={"enough": gives.get(n) == "yes"})
    return out


# ---------------------------------------------------------------- the labels kept

def key(question: str, options: Iterable[Any] = ()) -> str:
    """The same wording with the same options, in any order, is the same question on any site."""
    from src.autofill.matcher import norm

    said = sorted(norm(str(o)) for o in options)
    return norm(question) + (" | " + hashlib.sha1("\n".join(said).encode()).hexdigest()[:12] if said else "")


def _kept() -> dict[str, dict[str, Any]]:
    try:
        return json.loads(KEPT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def keep(rows: list[tuple[str, str, list[str]]], labels: list[Label | None]) -> None:
    size = sum(len(v) for v in catalog().values())
    with _locked(KEPT):
        kept = _kept()
        for (question, _box, options), label in zip(rows, labels, strict=True):
            if label is not None:
                # The options stand as the label's numbers count them: another site may list them in another order.
                kept[key(question, options)] = {"label": label.model_dump(exclude_defaults=True, exclude={"n"}),
                                                "options": [str(o) for o in options], "facts": size}
        _write(KEPT, json.dumps(kept, ensure_ascii=False, indent=0))


def kept_label(question: str, options: list[str]) -> Label | None:
    """The label saved for this wording, its option numbers as this form orders them. No AI. None: not read yet, or no
    fact fitted it and there are facts now that weren't then."""
    from src.autofill.matcher import norm

    row = _kept().get(key(question, options))
    if row is None:
        return None
    label = Label(**row["label"])
    if not label.enough and (label.fact == "other" or kind_of(label.fact) != "special") and row.get("facts", 0) < sum(len(v) for v in catalog().values()):
        return None
    here = [norm(str(o)) for o in options]
    then = [norm(o) for o in row.get("options") or []]

    def moved(numbers: list[int]) -> list[int]:
        return [here.index(then[n - 1]) + 1 for n in numbers if 0 < n <= len(then) and then[n - 1] in here]

    return label.model_copy(update={"yes_options": moved(label.yes_options), "no_options": moved(label.no_options)})


def label_of(question: str, box: str = "", options: list[str] | None = None) -> Label | None:
    """The question's label: the saved one, else read and checked once, and saved."""
    options = [str(o) for o in options or []]
    if (had := kept_label(question, options)) is not None:
        return had
    row = (question, box, options)
    labels = check([question], read([row]))
    keep([row], labels)
    return labels[0]
