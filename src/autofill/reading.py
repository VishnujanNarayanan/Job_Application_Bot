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
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterable, Iterator, Literal

import structlog
import yaml
from pydantic import BaseModel, Field, field_validator

from src.llm.client import spare_providers

log = structlog.get_logger()

_ROOT = Path(__file__).resolve().parents[2]
FACTS = _ROOT / "config" / "question_facts.yaml"
#: Facts the operator added by answering on Telegram: {name: {kind, says, value}}; value null: asked, not answered yet.
OWN = _ROOT / "data" / "own_facts.yaml"
KEPT = _ROOT / "data" / "question_labels.json"
FREE = ["groq", "gemini-free", *spare_providers()]  # never the paid key
YEARS = ("years_skill", "years_total")

_SYSTEM = """You label questions from job application forms. You never answer them. Give one item for every numbered \
question, with its number as n. Leave out every field that is empty or false.

fact: always given: the one name from the list below that decides the answer, written here and never as the subject. Choose by meaning, not by shared words. When none does, "other".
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
    #: Set by check(), never by the reading: the question's honest answer when the fact is true, and when it isn't
    #: ("yes", "no" or "cannot_tell"); for a written fact, whether it is what the question wants.
    if_true: str = ""
    if_false: str = ""
    gives: bool = False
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

    def follows(self, held: bool) -> bool | None:
        """The answer (Yes: True) to the question, the fact being ``held``; None unless the second look says so and
        the reading agrees. Only this side counts: "willing to relocate" settles "Would you relocate to Pune?" when it
        is true, whatever its opposite would leave open; "never convicted" leaves "ever bankrupt?" open."""
        said = {"yes": True, "no": False}.get(self.if_true if held else self.if_false)
        return said if said is not None and said == (held != self.opposite) else None

    @property
    def enough(self) -> bool:
        return self.gives or self.follows(True) is not None or self.follows(False) is not None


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
        if given["asks"] not in ("yes_no", "which", "amount", "words"):
            if given["asks"] == "section_box":  # the fact, written in the wrong place
                given["fact"] = "section_box"
            given["asks"] = "amount" if given["asks"] in ("number", "date") else "words"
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

#: Facts about the one thing the question names.
_NAMED = ("identity_card", "licence")


#: Facts taken as so for one application, while the operator hasn't said (:func:`assuming`).
_ASSUMED: ContextVar[dict[str, dict[str, Any]]] = ContextVar("assumed_facts", default={})


@contextmanager
def assuming(facts: dict[str, dict[str, Any]]):
    """Within: these facts hold wherever the operator hasn't answered. One application says one thing: what its first
    answer took to be so, its other wordings follow."""
    token = _ASSUMED.set(facts)
    try:
        yield
    finally:
        _ASSUMED.reset(token)


def own_facts() -> dict[str, dict[str, Any]]:
    try:
        facts = yaml.safe_load(OWN.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        facts = {}
    for name, row in _ASSUMED.get().items():
        if (facts.get(name) or {}).get("value") is None:
            facts[name] = row
    return facts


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


def missing_fact(label: Label) -> dict[str, str] | None:
    """The fact a question needs and nobody has answered: {"name", "says", "kind"}. A listed one keeps its name; one of a kind ("holds the named document") is that document's own."""
    listed = {name: says for facts in catalog().values() for name, says in facts.items()}
    if label.fact != "other" and not (label.fact in _NAMED and label.subject):
        name, says = label.fact, listed[label.fact]
    else:
        says = label.statement if label.fact == "other" else f"holds this {label.fact.replace('_', ' ')}: {label.subject}"
        says = re.sub(r"\s+", " ", says).strip(" .")
        name = "_".join(re.findall(r"[a-z0-9]+", says.lower())[:7])
    return {"name": name, "says": says, "kind": "yes" if label.asks == "yes_no" else "value"} if name else None


def add_fact(fact: dict[str, Any] | None) -> str | None:
    """A :func:`missing_fact` put in the list, without a value yet, once the operator is asked for it: the next wording
    of the same thing finds it and is not asked again. Its name."""
    if not fact:
        return None
    with _locked(OWN):
        facts = own_facts()
        if fact["name"] not in facts:
            facts[fact["name"]] = {"kind": fact["kind"], "says": fact["says"], "value": None}
            _write(OWN, yaml.safe_dump(facts, sort_keys=False, allow_unicode=True))
            log.info("own_fact_added", fact=fact["name"])
    return fact["name"]


def drop_unanswered(name: str) -> None:
    """A fact whose reply said nothing about it: off the list, or no other wording of it would ever be asked."""
    with _locked(OWN):
        facts = own_facts()
        if name in facts and facts[name].get("value") is None:
            del facts[name]
            _write(OWN, yaml.safe_dump(facts, sort_keys=False, allow_unicode=True))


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

def _ask(rows: list[tuple[str, str, list[str]]], avoid: list[str] | None = None) -> str:
    out = []
    for i, (question, box, options) in enumerate(rows, 1):
        said = " / ".join(f"({n}) {str(o)[:120]}" for n, o in enumerate(options[:15], 1))
        text = re.sub(r"\s+", " ", question)[:900]
        out.append(f"{i}. {text} [{box or 'text'}{': ' + said if said else ''}]"
                   + (f" (its fact is not {avoid[i - 1]})" if avoid else ""))
    return "\n".join(out)


def read(rows: list[tuple[str, str, list[str]]], avoid: list[str] | None = None) -> list[Label | None]:
    """A label for each (question, kind of box, options); None where the AI gave none. ``avoid``: for each, the fact
    already found not to decide it."""
    from src.llm.client import complete, only_providers

    listed = catalog()
    names = "\n".join(f"- {name}: {says}" for facts in listed.values() for name, says in facts.items())
    known = {name for facts in listed.values() for name in facts}
    with only_providers(FREE):
        got = {x.n: x.label() for x in complete(Labels, _ask(rows, avoid), system=_SYSTEM + names).items}

    def named(x: Label) -> Label:
        """The fact's name is sometimes left out and written as the subject: 235 of 474 by one small model (2026-12-28)."""
        if x.fact in known and x.fact != "other":
            return x
        at = re.sub(r"\W+", "_", x.subject.strip().lower())
        return x.model_copy(update={"fact": at, "subject": "", "statement": ""} if at in known else {"fact": "other"})

    return [named(x) if (x := got.get(i)) else None for i in range(1, len(rows) + 1)]


_CHECK = """Each item has a statement about a job applicant and a question from a form. You know NOTHING else about the \
applicant. For each item, with its number as n:
if_true: suppose you know for certain the statement IS true. The honest answer to the question: yes, no, or cannot_tell.
if_false: suppose you know for certain the statement is NOT true, its exact opposite holds ("is NOT a citizen of India", \
"does NOT need a visa", "is NOT willing to relocate"). The honest answer to the question: yes, no, or cannot_tell. This is a known fact, not missing information.
Say cannot_tell whenever the statement is about a different matter, even a close one: someone never convicted of a crime \
may still have been bankrupt; someone who may work in a country may never have held a visa.
A company the question names is the company applied to, and a place it names is where the job is, unless it says otherwise. A narrower \
question follows from a broader statement that is NOT true: with no relative there at all, there is no brother there either."""

_CHECK_VALUE = """Each item has one piece of information about a job applicant and a question from a form. For each item, with its \
number as n: gives is yes when that piece of information, once known, is itself the complete and direct answer to the question, a change of \
unit, one part of it (only the day, month or year of the date) or a pick from the options included. A bare heading ("Date of Birth", "Country") asks for that very thing: yes. no when the question wants something else, even something close (a manager's name is not the \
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
    if label.fact == "other":
        return f"The applicant {label.statement}" if label.asks == "yes_no" else label.statement
    if label.fact in YEARS and label.asks == "yes_no":
        return f"The applicant has {f'{label.number:g} {label.unit} or more' if label.number else 'years'} of experience " \
               + (f"with {label.subject}" if label.subject else "with the work the question names")
    says = "The applicant " + facts["yes"][label.fact] if label.fact in facts["yes"] else facts["value"][label.fact]
    if label.subject:  # the thing itself in the sentence, as far as the fact has a place for it
        says, had = re.sub(r"\bthe named [a-z]+(,[^()]*? or [a-z ]+| or [a-z ]+)?$", label.subject, says), says
        if says != had:
            if label.fact == "skill" and label.number is not None:
                return f"{says}, for {label.number:g} {label.unit or 'years'} or more"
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
    out = list(labels)
    yes = [i for i, x in enumerate(labels) if x and (x.fact in listed["yes"] or x.asks == "yes_no" and (
        x.fact in YEARS or x.fact == "other" and x.statement))]
    value = [i for i, x in enumerate(labels) if x and i not in yes and (x.fact in listed["value"] or x.fact == "other" and x.statement)]

    def asked(at: list[int]) -> str:
        return "\n".join(f"{n}. {'STATEMENT' if at is yes else 'INFORMATION'}: {statement(labels[i])}\n   QUESTION: "
                         f"{re.sub(chr(10), ' ', questions[i])[:900]}" for n, i in enumerate(at, 1))

    with only_providers(FREE):
        if yes:
            said = {x.n: x for x in complete(Checks, asked(yes), system=_CHECK).items}
            for n, i in enumerate(yes, 1):
                if got := said.get(n):
                    out[i] = labels[i].model_copy(update={"if_true": got.if_true, "if_false": got.if_false})
        if value:
            gives = {x.n: x.gives for x in complete(ValueChecks, asked(value), system=_CHECK_VALUE).items}
            for n, i in enumerate(value, 1):
                out[i] = labels[i].model_copy(update={"gives": gives.get(n) == "yes"})
    return out


def decided(label: Label | None) -> bool:
    """Nothing more to ask the AI: its fact was confirmed, or it is no question about a fact."""
    return label is not None and (label.enough or kind_of(label.fact) == "special" and not (label.fact == "other" and label.statement))


def read_well(rows: list[tuple[str, str, list[str]]]) -> list[Label | None]:
    """Read and looked at twice. A fact the second look refused is looked at once more, and refused again, the question
    is read anew without it: another fact, or the statement of a new one."""
    questions = [q for q, *_ in rows]
    labels = check(questions, read(rows))
    for anew in (False, True):
        at = [i for i, x in enumerate(labels) if not decided(x)]
        if not at:
            break
        some = [rows[i] for i in at]
        had = [labels[i] for i in at]
        got = read(some, [x.fact if x else "other" for x in had]) if anew else had
        for i, x in zip(at, check([questions[i] for i in at], got), strict=True):
            if x is not None and (x.enough or anew and x.fact == "other"):
                labels[i] = x
    return labels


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
    if (label.fact == "other" or not label.enough and kind_of(label.fact) != "special") and row.get("facts", 0) < sum(len(v) for v in catalog().values()):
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
    labels = read_well([row])
    keep([row], labels)
    return labels[0]
