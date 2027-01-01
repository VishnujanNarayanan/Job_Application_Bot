"""What a question is about, worked out apart from the rules that answer it, and whether an answer is of that kind (#443, #444).

The rules in matcher.py take the first word pattern that fits, so one word of a long question could answer all of it:
"employed by any national, regional, state or local government?" got "Kerala" (the word "state"), "visa sponsorship to
work in your current location?" got a town, "worked with TraceLink previously (i.e. Employee, Contractor)" got the Yes
of "do you have experience with X?". Here the answer is held against the question once more. One of another kind goes:
the saved answer of the right kind takes its place, or the question is left open (the reader, then the operator).

No AI, and no answer is made up here."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

#: Matters where a wrong answer is a false declaration -> the saved answers that hold them, first found.
#: In this order: "family members employed by the government" is about the government.
SERIOUS: tuple[tuple[str, tuple[str, ...], re.Pattern[str]], ...] = tuple((n, a, re.compile(p, re.I)) for n, a, p in (
    ("overseas_citizen", ("no_other_citizenship",), r"\boverseas citizen|\boci\b"),
    ("restriction", ("non_compete",), r"\bnon[- ]?competes?\b|\bnon[- ]?competition\b|\brestrictive covenant|\bnon[- ]?solicit|\bgarden(ing)? leave\b"),
    ("government", ("government_employee",),
     r"\b(government|public|state)( or [a-z]+)? (official|servant|employee|agency|entity|body)|\bsenior government official|"
     r"\bemployed (by|with|at) [^?.]{0,80}\bgovernment|\binstrumentality of\b|\bpolitically exposed"),
    ("relatives", ("relatives",),
     r"\b(any|a|your|immediate|close)( \w+){0,3} (family|household) members?\b|\bfamily members?\b[^?.]{0,60}\b(work|employ)|\brelatives?\b"),
    ("sponsorship", (), r"\b(need|require)\b[^?.]{0,60}\bsponsor|\bvisa sponsorship\b"),
    ("crime", ("criminal_record",), r"\b(convicted|criminal (offen[cs]e|record|charge)|felony)\b"),
    ("health", ("medical_history",), r"\b(physical|chronic|medical) (ailment|illness|condition)|\bstate of health\b"),
))

#: Rules that give a detail about the applicant: never the answer to a Yes / No, nor to a serious matter.
_NAMES = {"full_name", "first_name", "last_name", "middle_name", "preferred_name"}
_REACH = {"email", "email_confirm", "phone"}
_PLACES = {"address", "address_line1", "address_line2", "city", "state", "country", "location", "postal_code"}
DETAILS = _NAMES | _REACH | _PLACES | {
    "university", "age", "date_of_birth", "start_date", "current_company", "current_title", "field_of_study", "graduation_year",
    "notice_period", "expected_ctc", "current_ctc"}
#: What a question adds when it wants more than the Yes or No ("If not, please specify your notice period").
_WANTS = {
    **{k: r"\bname" for k in _NAMES}, "email": r"\be-?mail", "email_confirm": r"\be-?mail", "phone": r"\b(phone|mobile|contact|number)",
    **{k: r"\b(address|live|resid\w*)" for k in ("address", "address_line1", "address_line2")}, "postal_code": r"\b(pin|zip|postal)",
    "city": r"\b(city|town|where|location)", "location": r"\b(location|place|city|where)", "state": r"\bstate", "country": r"\bcountry",
    "university": r"\b(university|college|school|institut\w*)", "age": r"\b(age|old)\b", "date_of_birth": r"\bbirth", "start_date": r"\b(date|when|start|join)",
    "current_company": r"\b(company|employer|organi[sz]ation|where)", "current_title": r"\b(title|role|designation|position)",
    "field_of_study": r"\b(field|stream|major|branch|which|what)", "graduation_year": r"\byear", "notice_period": r"\b(notice|days|when|how soon)",
    "expected_ctc": r"\b(expect\w*|salary|ctc|in mind|figure|amount)", "current_ctc": r"\b(current|salary|ctc|breakdown|figure|amount)"}

_LEAD = r"^\W*(?:\d+\s*[.)]\s*)?(?:(?:if you\b[^,?]{0,60}|to the best of your knowledge|in the (?:past|last)\b[^,?]{0,30}|at your current employer)\s*,\s*)?"
_YES_NO = re.compile(_LEAD + r"(?:are|is|do|does|did|have|has|had|will|would|can|could|were|was|may|should)\b(?! (?:describe|tell|list|name)\b)", re.I)
#: A request in the form of a Yes / No question.
_REQUEST = re.compile(_LEAD + r"(?:can|could|would|will|may) (?:you|we|i)\b[^?]{0,40}\b(?:share|provide|tell|give|confirm|specify|mention|list|send|describe|let us know)\b", re.I)
_MORE = re.compile(r"\b(?:if (?:yes|no|not|so|you|applicable)|please|kindly|specify|mention|provide|paste|link|how (?:much|many|soon|long)|what|which|when|where|describe|details?)\b", re.I)
_OTHER_PERSON = re.compile(r"\b(?:relatives?|him or her|his or her|their names?|the individuals?|nominees?|father|mother|spouse|supervisor|reporting manager|"
                           r"referees?|emergency contact|consultant)\b", re.I)
#: "Did a consultant recommend you? Please name him or her": but "full name (as your father calls you)" is nobody's question.
_OWN_NAME = re.compile(r"\b(?:your|my) (?:full |first |last |legal )*name\b", re.I)

_WORKED = r"(?:work(?:ed|ing)?|employ(?:ed|ment)|associated|engaged|intern(?:ed|ship)?|job|contracted)"
#: Work for a company it names: "worked with TraceLink", "employment experience with UST". The capital tells a name.
_AT_NAMED = re.compile(rf"\b(?i:{_WORKED})(?: (?i:experience|relationship|history|earlier|before|previously))? ((?i:with|for|at|by|in)) (?i:the |any )?((?:[A-Z][\w&.'-]*|[a-z][\w-]*\.(?:com|in|io|ai|co))(?: [A-Z][\w&.'-]*)*)")
_PAST = re.compile(r"\b(?:previous(?:ly)?|prior|past|before|earlier|former(?:ly)?|ever before)\b", re.I)
#: Only an employer has these.
_AS_STAFF = re.compile(r"\b(?:employees?|contractors?|interns?|employment|employed|employee id|pvt|ltd|inc|subsidiar\w*|affiliates?|associate company|group company|tenure)\b", re.I)


@lru_cache(maxsize=1)
def _skills() -> frozenset[str]:
    """Every skill the registry knows, in lower case: what "experience with X" may be about."""
    path = Path(__file__).resolve().parents[2] / "config" / "skills_registry.yaml"
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
    except (OSError, yaml.YAMLError):
        return frozenset()
    out: set[str] = set()
    for term, rec in (data.get("terms") or {}).items():
        if (rec or {}).get("label") in ("approve", "sense"):  # what it holds as "reject" or "domain" is no skill
            out.update(str(x).strip().lower() for x in (term, *(rec.get("means") or [])))
    return frozenset(out)


def names_an_employer(question: str) -> bool | None:
    """Asks about work for a company it names. None when the name could as well be a tool's ("worked with Foo before?")."""
    m = _AT_NAMED.search(question)
    if not m:
        return False
    name = m.group(2).strip(" .").lower()
    if m.group(1).lower() in ("with", "in") and (name in _skills() or name.split()[0] in _skills()):
        return False  # "worked with Oracle" is the tool; "worked for Oracle" is not
    past = bool(_PAST.search(question))
    if _AS_STAFF.search(question) and (past or re.search(r"\bever\b", question, re.I)):
        return True
    return None if past else False


def serious(question: str) -> tuple[str, tuple[str, ...]] | None:
    """The serious matter it asks about, and the saved answers that hold it."""
    for name, answers, pattern in SERIOUS:
        if pattern.search(question):
            if name == "overseas_citizen" and re.search(r"\bindian? citizen\w*\b|\bcitizen of india\b", re.sub(r"(?i)overseas citizen\w*( of india)?", " ", question), re.I):
                return None  # "an Indian citizen or OCI holder?"
            return name, answers
    if names_an_employer(question):
        return "employed_here", ("previously_employed_here",)
    return None


def wants_yes_or_no(question: str) -> bool:
    return bool(_YES_NO.search(question)) and not _REQUEST.search(question)


def _adds(question: str) -> str:
    """What it asks beyond its Yes or No: all after the first question mark or the first "if yes / please"."""
    end = question.find("?")
    rest = question[end + 1:] if end >= 0 else ""
    m = _MORE.search(question[12:end if end >= 0 else None])
    return (question[12 + m.start():end if end >= 0 else None] + " " if m else "") + rest


_YESISH = re.compile(r"^\W*(?:yes|no|not|none|never|n/?a|nil|y|n|true|false|i\b|agree|prefer|decline)", re.I)


_ENTRY = re.compile(r"^\W*(?:work (?:(?:or|and) other )?experience|experience|employment|education)\W*\d+", re.I)


_PLACE_WORDS = {"city": r"\b(?:city|town)\b(?! ?code\b)", "state": r"\b(?:state|province)\b", "country": r"\bcountry\b",
                "postal_code": r"\b(?:(?:zip|postal|pin)(?: ?code)?|city ?code)\b", "zone": r"\btime ?zone\b"}
#: The words each of these goes by, when it is the applicant's own that is asked.
_OWN_WORDS = {**{k: r"names?\b" for k in _NAMES}, "current_company": r"(?:company|employer|organi[sz]ation|firm)\b",
              "current_title": r"(?:title|designation|role|position)\b", "degree": r"(?:degree|qualification|education|graduation)\b",
              "university": r"(?:university|college|school|institut\w*)\b", "field_of_study": r"(?:field|stream|major|branch|speciali[sz]ation|discipline|degree)\b",
              **{k: r"(?:country|countries|city|state|location|address|residence|zip|based|live|living|located|reside)\b" for k in _PLACES - {"address", "address_line1", "address_line2"}}}
_LIVES = re.compile(r"\b(?:you|currently)(?: \w+){0,3} (?:live|living|located|resid\w*|based|work(?:ing)? from)\b|\blocated in\b", re.I)
#: More than a Yes is wanted.
_TELL = re.compile(r"\b(?:describe|explain|elaborate|(?:share|give|provide|list) (?:\w+ ){0,3}(?:examples?|details?)|examples? of how|"
                   r"if (?:yes|so)\b[^?]{0,40}\b(?:what|which|specify|provide|mention|list|share|name|describe)|how (?:do|did|would|have) you|"
                   r"what (?:was|were) the|which ones?)\b", re.I)
_STAFF_NAME = re.compile(r"\b(?:employee|colleague|associate|referrer|recruiter)(?:'s|\u2019s|s)? names?\b|\bnames? of (?:the |your |any )?(?:employee|colleague|software|tool|relative|referrer)", re.I)


#: A box to write in that asks for more than its Yes, or than its number (read in a sample of 300 answers, 2027-01-01).
_ALSO_YES = re.compile(r"\bif (?:not|no)\b,? ?(?:then )?(?:where|what|which|when|why|please)\b|\b(?:please|kindly) (?:specify|list|describe|name|mention|explain|elaborate)\b(?! (?:yes|y\b))|"
                       r"[?.]\s*(?:specify|list|describe|explain)\b", re.I)
_THEN_WHICH = re.compile(r"\W*(?:and |also )*(?:which|where|how (?:did|do|have)|describe|list|name|what (?!(?:is|was) (?:the|your) (?:number|total|percentage|score)))\b[^?]{8,}", re.I)
_ALSO_NUMBER = re.compile(r"(?:[?.,;]|\band)\s*(?:please )?(?:describe|explain|elaborate)\b|\b(?:for|of|with) each\b", re.I)
#: "Do you have at least 3+ years of ...?": a Yes or a No, never the years.
_ENOUGH_YEARS = re.compile(r"\b\d+\s*(?:\+|-\s*\d+|or more)?\s*(?:years?|yrs?)\b", re.I)
#: "Which email platforms have you worked with?": what was used, never the applicant's own email.
_USED = re.compile(r"\b(?:which|what)\b[^?]{3,90}\b(?:have|did|do) you (?:\w+ )?(?:work(?:ed)?|used?|built|build|managed?|handled?|supported?|integrated?)\b", re.I)


def more_asked(question: str, said: str) -> str:
    """For a box to write in: a bare Yes or number where the question goes on to ask for details."""
    plain = re.sub(r"\([^)]*\)", " ", question)
    if re.fullmatch(r"\W*(?:yes|true)\W*", said, re.I) and _ALSO_YES.search(plain) and not re.search(r"\byes ?(?:or|/) ?no\b", question, re.I):
        return "asks for more than a yes"
    if re.fullmatch(r"\W*[\d.]+\W*", said) and _ALSO_NUMBER.search(plain):
        return "asks for more than a number"
    if re.fullmatch(r"\W*[\d.]+\W*", said) and _THEN_WHICH.match(plain.partition("?")[2]):
        return "asks for more than a number"  # "How many years ... internationally? What countries have you supported?" got 2 (2027-01-01)
    return ""

#: "Name of the Other Job Board" got the applicant's own name (read on a real form, 2027-01-01): the name of some thing.
_NAME_OF_A_THING = re.compile(r"\bnames? of (?:the |your |any |an? |our )?(?!(?:the )?(?:applicant|candidate|person applying|signatory|signer|undersigned|individual applying)\b)\w+", re.I)


def wrong_form(question: str, fact: str, source: str, said: str) -> str:
    """For a box without choices: the answer has not the form that is asked for (one part of a date, several things, more than a Yes),
    or the fact is only a word in a question about something else (all found by reading sent answers, 2026-12-31)."""
    words, plain = len(question.split()), re.sub(r"\([^)]*\)", " ", question)
    ruled = source.startswith("fact:")
    if re.search(r"[?.:]\s*(?:day|month|year)\W*$", question, re.I) and not re.fullmatch(r"\W*(?:\d{1,4}|[A-Za-z]{3,9})\W*", said):
        return "asks for one part of a date"
    if re.match(r"\W*yes\b", said, re.I) and len(said.split()) <= 6 and _TELL.search(question):
        return "asks for more than a yes"
    if re.fullmatch(r"\W*(?:yes|true)\W*", said, re.I) and re.match(r"\W*(?:which|what|how|where|describe|list|name)\b", question.partition("?")[2], re.I):
        return "asks for more than a yes"  # "Have you worked with Azure? Which services have you used?"
    if re.fullmatch(r"\W*(?:yes|true)\W*", said, re.I) and re.match(r"\W*(?:which|what|describe|provide|list)\b", question, re.I) \
            and not re.search(r"\b(?:do|are|have|will|would|can) you\b", question, re.I):
        return "asks for more than a yes"
    if (ruled or source.startswith("answers:")) and fact not in DETAILS | {"years_experience"} and wants_yes_or_no(question) and not _adds(question).strip() \
            and re.fullmatch(r"\W*[\d.,]+\W*", said) and not re.search(r"\bor\b|\b(?:how|what|which|when|where)\b", plain, re.I):
        return "a yes or no question"
    asked = [k for k, p in _PLACE_WORDS.items() if re.search(p, plain, re.I)]
    if len(asked) > 1 and fact in ("city", "state", "country", "postal_code") and "," not in said and not wants_yes_or_no(question) \
            and not re.search(r"\bor\b", plain, re.I):
        return "asks for several things at once"
    if ruled and fact not in _PLACES and re.search(r"\bin which (?:state|country|city)\b|\bwhich (?:state|country|city)\b", question, re.I) and fact in DETAILS | {"degree"}:
        return "asks for a place"
    if ruled and fact == "salary_currency" and re.search(r"\b(?:what|how much)\b[^?]*\b(?:salary|compensation|ctc|pay)\b[^?]*\?", question, re.I) \
            and not re.search(r"\bcurrency\b[^?]*\?", question, re.I):
        return "asks for the amount"
    if ruled and fact == "age" and re.search(r"\bproof of age\b|^\W*i (?:confirm|am|declare|certify)\b", question, re.I):
        return "a yes or no question"
    if fact == "currently_employed" and re.search(r"\b(?:part[- ]time|after[- ]hours?|second job|outside)\b", question, re.I):
        return "asks about other work"
    if fact in _NAMES and _NAME_OF_A_THING.search(question) and not _OWN_NAME.search(question):
        return "asks for the name of something else"
    if ruled and fact in _NAMES and _STAFF_NAME.search(question):
        return "asks about someone else"
    if ruled and fact in ("degree", "university") and re.search(r"\b(?:roll|seat|registration|enrol\w*) (?:number|no)\b|\bcgpa\b|\bgpa\b|\bpercentage\b", question, re.I):
        return "asks for a number"
    if ruled and fact in _OWN_WORDS and words > 8:
        own = _OWN_WORDS[fact]
        if not re.search(rf"\b(?:your|my|you)(?:['\u2019]d| (?:\w+[ ,-]+){{0,5}}?)\s*{own}|\b{own}[^?.,]{{0,25}}\b(?:you|your)\b|^\W*(?:\w+ ){{0,4}}{own}", question, re.I) \
                and not (fact in _PLACES and _LIVES.search(question)):
            return "only a word of a question about something else"
        if fact in _PLACES and re.search(r"\bstate management\b|\boffers? (?:details?|in hand)\b", question, re.I):
            return "only a word of a question about something else"
    return ""


#: Leave is asked, or whether the applicant will go along with something: what was so in the past is no answer to that.
_LEAVE = re.compile(r"\b(?:will|would|do|can|are) you (?:\w+ ){0,2}(?:consent|agree|authori[sz]e|willing|submit|undergo|permit|allow)\b|\bi (?:\w+ )?(?:consent|agree|authori[sz]e|am willing)\b", re.I)
#: Saved answers that say what has or has not happened, or is so.
_WHAT_WAS = frozenset({"criminal_record", "relatives", "government_employee", "previously_employed_here", "non_compete", "restriction"})
ASKS_LEAVE = "asks for leave, not for what was"
YEARS_ENOUGH = "asks whether the years are enough"


def too_short(q: dict[str, Any], answer: Any) -> str:
    """Why a written answer, whoever gave it, says less than its question asks; "" when it is enough or was picked from a list.

    One question for every way to an answer: the reader of questions gave "Yes" to "Have you used any AI tools? How do you
    ensure the code quality?" past the check on the rules' answers (read on a live form, 2027-01-01)."""
    if q.get("options") or not isinstance(answer, str) or (q.get("type") or "") not in ("", "text", "textarea", "short", "essay"):
        return ""
    question = q.get("question") or ""
    return more_asked(question, answer) or wrong_form(question, "", "", answer)


def misfit(question: str, key: str | None, source: str | None, value: Any, options: list[Any] | None, section: str = "", kind: str = "text") -> str:
    """Why this answer is no answer to this question; "" when it can be."""
    if value in (None, "", []) or isinstance(value, bool):
        return ""
    fact = key or ""
    if source and source.startswith("fact:"):
        fact = source[5:]
    matter = serious(question)
    ruled = (source or "").startswith("fact:")  # a rule's; a saved answer was given for its question
    if ruled and fact in DETAILS - {"notice_period", "expected_ctc", "current_ctc"} and _ENTRY.match(section or "") and len(question.split()) <= 5 \
            and fact not in ("graduation_year", "university", "field_of_study", "current_title", "current_company", "country"):
        return "a detail of that job or school, not of the applicant"  # "State" inside "Education 1"
    if ruled and fact in DETAILS and not options:
        if matter and matter[0] not in ("overseas_citizen",) and (matter[0] != "restriction" or fact != "notice_period"):
            return f"asks about {matter[0]}"
        if fact in _NAMES | _REACH and _OTHER_PERSON.search(question) and not _OWN_NAME.search(question):
            return "asks about someone else"
        if wants_yes_or_no(question) and not re.search(_WANTS[fact], _adds(question), re.I):
            return "a yes or no question"
    if fact == "skill_experience":
        named = names_an_employer(question)
        if named or named is None:
            return "asks about work for a company"
    if fact in ("jobs_country_fact", "nationality_fact") and matter and matter[0] == "overseas_citizen":
        return "asks about overseas citizenship"
    said = str(value)
    if (fact or (source or "").removeprefix("answers:")) in _WHAT_WAS and re.match(r"\W*(?:no\b|i (?:do not|don.t)\b)", said, re.I) and _LEAVE.search(question):
        return ASKS_LEAVE  # "Will you consent to a background check ... criminal records check?" got No (2027-01-01)
    if not options and kind in ("text", "textarea", "") and (why := more_asked(question, said)):
        return why
    if not options and ruled and fact == "years_experience" and kind != "number" and wants_yes_or_no(question) and _ENOUGH_YEARS.search(question) \
            and re.fullmatch(r"\W*[\d.]+\W*", said) and not re.search(r"\bhow (?:many|much|long)\b", question, re.I):
        return YEARS_ENOUGH
    if not options and ruled and fact in _REACH | _NAMES | _PLACES and _USED.search(question):
        return "asks what was used"
    if not options and (why := wrong_form(question, fact, source or "", said)):
        return why
    if not options and wants_yes_or_no(question) and not _adds(question).strip() and (source or "").startswith("learned:") \
            and len(said.split()) <= 3 and not _YESISH.search(said) and not re.search(r"\d|https?:", said):
        return "a yes or no question"
    if not options and ruled and fact in ("current_ctc", "expected_ctc", "notice_period") \
            and re.search(r"\bnotice\b", question, re.I) and re.search(r"\b(ctc|compensation|salary|pay|package)\b", question, re.I):
        return "asks for pay and notice at once"
    return ""


def certain(question: str) -> str:
    """A question no rule knows the words of, though its matter is plain: own past work for a company it names, or
    being bound by a non-compete, asked as such. Only these: of the others, much is only told ("I understand that ...")."""
    matter = serious(question)
    if matter and matter[0] in ("employed_here", "restriction") and (
            wants_yes_or_no(question) or re.match(r"\W*(?:please )?(?:indicate|disclose|state|mention)\b", question, re.I)):
        return f"asks about {matter[0]}"
    return ""
