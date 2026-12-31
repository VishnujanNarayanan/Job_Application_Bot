"""The answer to a question, worked out from its label (:mod:`src.autofill.reading`) and the saved facts (#443).

No AI here: the same label and the same facts always give the same answer. The facts are read where they already
stand (the profile, data/ats_answers.yaml, data/own_facts.yaml); values that need working out for a box (dates, pay,
notice, option lists) go through the matcher's own code for that fact.

:func:`answer` returns an :class:`Answered`:
  answer    the value for the box;
  no_fact   a real question no saved fact decides: the operator is asked, once;
  pending   its fact was asked for already and has no answer yet: not asked again;
  leave     not for this module (an essay, a consent, one job's own matter, a condition): handled as before."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.autofill import reading
from src.autofill.facts import Facts
from src.autofill.reading import Label

#: A Yes / No fact -> the saved answers that hold it, first one found; "!" where that answer says the opposite.
_SAVED: dict[str, tuple[str, ...]] = {
    "past_visa": ("past_visa",), "sanctioned_places": ("sanctioned_places",), "willing_to_relocate": ("willing_to_relocate",),
    "hybrid_office": ("hybrid_office",), "remote_ok": ("quiet_workspace",), "shifts": ("shifts",), "travel": ("travel",),
    "travel_abroad": ("travel_abroad",), "start_immediately": ("start_immediately",), "notice_buyout": ("notice_buyout",),
    "currently_employed": ("currently_employed",), "degree_completed": ("degree_completed",), "still_studying": ("still_studying",),
    "computer_science_degree": ("computer_science_degree",), "minimum_qualifications": ("minimum_qualifications",),
    "employed_here": ("previously_employed_here",), "applied_here": ("previously_applied",), "referred": ("referred",),
    "relatives": ("relatives",), "government": ("government_employee",), "outside_work": ("outside_work",),
    "directorship": ("no_board_seat",), "non_compete": ("non_compete",), "bond": ("bond",),
    "dismissed": ("dismissed_misconduct", "terminated"), "criminal_record": ("criminal_record",), "pending_case": ("court_cases",),
    "regulator_action": ("regulator_investigation",), "bankruptcy": ("no_litigation",), "background_check": ("background_check",),
    "disability": ("disability",), "medical_history": ("medical_history",), "accommodation": ("accommodation",),
    "veteran": ("veteran", "armed_forces"), "other_offers": ("other_offers",), "salary_ok": ("salary_negotiable",),
    "overseas_citizen": ("no_other_citizenship",), "details_match_id": ("details_match_id",), "future_jobs": ("keep_profile",),
    "marketing_emails": ("marketing_emails",), "application_texts": ("application_texts",), "contract_to_hire": ("contract_to_hire",),
    "in_person_round": ("in_person_round",), "lower_pay_ok": ("lower_pay_ok",), "political_donations": ("political_donations",),
    "deferred_compensation": ("deferred_compensation",), "provident_fund": ("epf_account",), "leave_encashment": ("leave_encashment",),
    "aadhaar_mobile_linked": ("aadhaar_mobile_linked",),
}
_DOCUMENTS = {"pan": "has_pan", "aadhaar": "aadhaar_card", "aadhar": "aadhaar_card", "passport": "indian_passport"}
#: A written fact -> the matcher's own key for it, which knows the box's units, dates and lists.
_KEYS = {
    "first_name": "first_name", "middle_name": "middle_name", "last_name": "last_name", "full_name": "full_name",
    "preferred_name": "preferred_name", "title": "prefix", "email": "email", "phone": "phone", "address": "address", "address_line2": "address_line2",
    "phone_country_code": "phone_country_code", "city": "city",
    "state": "state", "country": "country", "postal_code": "postal_code", "location": "location", "date_of_birth": "date_of_birth",
    "age": "age", "nationality": "nationality_fact", "gender": "gender_fact", "linkedin": "linkedin", "github": "github",
    "portfolio": "portfolio", "current_pay": "current_ctc", "expected_pay": "expected_ctc", "notice_days": "notice_period",
    "start_date": "start_date", "years_total": "years_experience", "years_skill": "years_experience", "self_rating": "self_rating",
    "current_company": "current_company", "current_title": "current_title", "degree": "degree", "field_of_study": "field_of_study",
    "university": "university", "how_heard": "how_heard", "graduation_date": "graduation_year", "phone_type": "phone_device_type",
    "pay_currency": "salary_currency",
}
#: A written fact -> the saved answer that is it.
_ANSWERS = {
    "pronouns": "pronouns", "sexual_orientation": "sexual_orientation", "marital_status": "marital_status", "father_name": "father_name",
    "blood_group": "blood_group", "other_account": "no_such_account", "current_variable_pay": "current_variable",
    "last_working_day": "last_working_day", "reason_for_leaving": "reason_for_leaving", "work_mode": "work_mode",
    "contact_method": "contact_method", "languages": "languages", "last_bonus": "last_bonus", "stock_held": "stock_held",
    "other_pay": "other_salary_components", "interest_level": "interest_level",
}
#: ... by what the question names: the first whose words stand in the label's subject.
_BY_SUBJECT: dict[str, tuple[tuple[str, str], ...]] = {
    "languages": ((r"english", "english"), (r"hindi", "hindi"), (r"malayalam", "malayalam"),
                  (r"^\W*(written|spoken)\b", "english")),
    "marks": ((r"\b(12|12th|xii|twelfth|hsc|higher secondary|intermediate|puc?)\b", "twelfth"),
              (r"\b(10|10th|x|tenth|ssc|sslc|matric\w*|secondary)\b", "tenth"), (r"\b(percent\w*)\b|%", "degree_percentage"),
              (r"\b(c?gpa|grade point)\b", "cgpa")),
    "place_of_birth": ((r"\b(country|nation)\b", "country_of_birth"), (r"\b(state|region|province)\b", "state_of_birth"),
                       (r"\b(city|town|place)\b", "city_of_birth")),
    "national_id_number": ((r"\bpan\b", "pan_number"), (r"\baadha?a?r\b|\bnational id", "aadhaar_number")),
}
_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}


@dataclass
class Answered:
    status: str  # answer | no_fact | pending | leave
    value: Any = None
    fact: str = ""


def _saved(facts: Facts, name: str) -> dict[str, Any] | None:
    """A saved answer the operator gave under this name. ``choose`` holds its other wordings."""
    for a in facts.answers:
        if a.get("key") == name and not a.get("company") and a.get("answer") not in (None, ""):
            return a
    v = facts.values.get(name)
    return None if v in (None, "") else {"answer": v, "choose": [], "key": name}


def _bool(entry: dict[str, Any] | None) -> bool | None:
    """The Yes or No a saved answer begins with ("Yes, any shift")."""
    for said in [entry["answer"], *(entry.get("choose") or [])] if entry else []:
        if isinstance(said, bool):
            return said
        if m := re.match(r"\s*(yes|no)\b", str(said), re.I):
            return m.group(1).lower() == "yes"
    return None


def _home(facts: Facts) -> str:
    return str(facts.values.get("citizenship") or "").strip().lower()


def _country(place: str) -> str | None:
    from src.autofill.matcher import countries_in
    from src.scraper.ats import in_india

    found = countries_in(place)
    if len(found) == 1:
        return next(iter(found))
    return "india" if not found and in_india(place) else None


def _about_places(label: Label, facts: Facts, job: dict[str, Any]) -> bool | None:
    """Citizenship, home, the right to work: true or not of the places named, else of the job's country."""
    from src.autofill.matcher import _job_countries

    home, there = _home(facts), _job_countries(job)
    if label.fact in ("work_right", "sponsorship"):
        # "Will you require Acme to sponsor you?", "sponsorship for employment at Acme": the company, read as a place.
        asked = str(job.get("_question") or "")
        label = label.model_copy(update={"places": [p for p in label.places if _country(p) or not asked or re.search(
            rf"\b(in|within|of|to|the)\W+(the\W+)?{re.escape(p)}\b", asked, re.I)]})
    if not home:
        return None
    if label.places:
        named = {_country(p) for p in label.places}
        if None in named:
            return None  # a place whose country isn't known is not guessed at
    else:
        named = there
        if len(named) != 1:
            return None
    if label.fact == "lives_in" and not label.other_than and home not in named and there and there <= named:
        # "Are you based in <the job's own place>?" abroad: a filter the operator relocates past, as the rules have it.
        return None
    if label.other_than:
        if label.fact in ("citizenship", "permanent_resident"):
            # Another one beside home, which the operator has said.
            other = _bool(_saved(facts, "no_other_citizenship" if label.fact == "citizenship" else "permanent_resident_elsewhere"))
            return other if home in named else True
        value = home not in named
    else:
        # Any place at home counts as lived in: a filter, and the operator relocates (2026-12-03).
        value = home in named
    if label.fact == "sponsorship":
        value = not value
    return value


def holds(label: Label, facts: Facts, job: dict[str, Any] | None = None, today: date | None = None) -> bool | None:
    """Whether the label's Yes / No fact is true. None: not known."""
    from src.autofill.matcher import _as_date, age_on

    job, fact = job or {}, label.fact
    own = reading.own_facts().get(fact)
    if own is not None:
        return own["value"] if isinstance(own.get("value"), bool) else None
    if fact in ("citizenship", "lives_in", "permanent_resident", "work_right", "sponsorship"):
        return _about_places(label, facts, job)
    if fact == "adult":
        born = _as_date(facts.values.get("date_of_birth"))
        return None if born is None else age_on(born, today or date.today()) >= (label.number or 18)
    if fact == "skill":
        return True  # the standing answer (2026-12-25), as the rules have it
    if fact in ("identity_card", "licence"):
        # The one named, looked up: "holds the named document" said Yes for any document at all.
        words = re.findall(r"[a-z]+", label.subject.lower())
        name = next((_DOCUMENTS[w] for w in words if w in _DOCUMENTS), None) if fact == "identity_card" else None
        return _bool(_saved(facts, name)) if name else None
    if fact == "backlogs_any":
        got = re.fullmatch(r"\s*(\d+)\s*", str((_saved(facts, "backlogs") or {}).get("answer") or ""))
        return int(got.group(1)) > 0 if got else None
    if fact == "serving_notice":
        said = str((_saved(facts, "last_working_day") or {}).get("answer") or "")
        return False if re.match(r"\s*not serving", said, re.I) else None
    if fact == "employed_here" and label.subject:
        from src.autofill.matcher import norm

        # A past employer named in the question, or applied to: the profile knows it.
        named = norm(label.subject)
        if any(named == norm(e["company"]) for e in facts.values.get("_employers") or []):
            return True
    return next((got for name in _SAVED.get(fact, ()) if (got := _bool(_saved(facts, name))) is not None), None)


def truth(label: Label, facts: Facts, job: dict[str, Any] | None = None, today: date | None = None) -> bool | None:
    """Whether the question's own answer is Yes. None: not known, so asked, never guessed."""
    if reading.kind_of(label.fact) == "yes":
        held = holds(label, facts, job, today)
        return None if held is None else label.follows(held)
    if label.fact in reading.YEARS:
        return label.follows(True)  # "Do you have 5+ years of X?" is the same filter as "experience with X?"
    if label.asks != "yes_no" or not label.gives:
        return None
    value: bool | None = None
    if label.fact == "notice_days" and label.number is not None and facts.values.get("notice_days") is not None:
        value = int(facts.values["notice_days"]) <= label.number * _DAYS.get(label.unit.lower().rstrip("s"), 1)
    return None if value is None else value != label.opposite


_NO_STRINGS = re.compile(r"\b(permanent\w*|citizen|without restrictions?|unrestricted|any employer|(do|does|will) not (need|require))\b", re.I)
_STRINGS = re.compile(r"\b(temporary|in the future|later|limited|only|but|not (a |authori[sz]ed|eligible|permanent))\b", re.I)


def _yes_no(label: Label, said: bool, f: dict[str, Any], facts: Facts) -> Any:
    """Yes or No as this form writes it; None when none of its options is that."""
    from src.autofill.matcher import Answer, _shape, norm

    options = [str(o) for o in f.get("options") or []]
    word = "Yes" if said else "No"
    if label.fact == "work_right" and said and len(options) > 2 and not any(re.match(r"\W*(yes|no)\b", o, re.I) for o in options):
        # "I have permanent work rights" / "temporary" / "I require sponsorship": the one with no strings to it.
        free = [o for o in options if _NO_STRINGS.search(o) and not _STRINGS.search(o)]
        return free[0] if len(free) == 1 else None
    begin = [o for o in options if re.match(rf"\W*{word}\b", o, re.I)]
    if len(begin) == 1 and word.lower() not in {norm(o) for o in options}:
        return begin if f.get("type") == "checkbox_group" else begin[0]  # "Yes, I do" / "No, I don't"
    if options and word.lower() not in {norm(o) for o in options}:
        both = set(label.yes_options) & set(label.no_options)  # an option can't mean both: it was no answer at all
        at = [n for n in (label.yes_options if said else label.no_options) if n not in both]
        picks = [options[n - 1] for n in at if 0 < n <= len(options)]
        if len(picks) == 1:
            return picks if f.get("type") == "checkbox_group" else picks[0]
        # Several ways to say it ("Yes, I hold a visa" / "Yes, a citizen"): the operator's own words choose, or nobody.
        entry = next((e for n in _SAVED.get(label.fact, ()) if (e := _saved(facts, n)) and _bool(e) == (said != label.opposite)), None)
        options = picks or options
        choose = [c for c in (entry or {}).get("choose") or [] if norm(str(c)) not in ("yes", "no")]
        if not choose or picks == [] and at:
            return None
        got: dict[str, Any] = {}
        return got.get("value") if _shape(got, {**f, "options": options}, Answer(choose[0], choose), "fill", None, facts) else None
    got = {}
    return got.get("value") if _shape(got, f, Answer(word, [word]), "fill", None, facts) and got.get("action") == "fill" else None


def _written(label: Label, f: dict[str, Any], facts: Facts, job: dict[str, Any], today: date | None) -> Any:
    """A written fact in the shape of this box; None when it isn't saved or no option holds it."""
    from src.autofill.matcher import Answer, _duration_option, _shape, _value_for

    fact, key = label.fact, None
    if fact == "preferred_location":
        from src.autofill.matcher import asks_preferred_place, preferred_place

        value, _ = _value_for("preferred_place", f, facts, job, False, today)
        if value is None or f.get("options") and not asks_preferred_place(f) and not preferred_place(f, job, [
                str(c) for c in (reading.own_facts().get(fact) or {}).get("value") or []], known_only=True):
            return None  # "Where will you be working from?" over the states of the US: any of them would be untrue
        return value.choose if (f.get("type") or "") in ("checkbox_group", "multiselect") else value.text
    own = reading.own_facts().get(fact)
    if own is not None:
        value = own.get("value")
        if isinstance(value, list) and value:  # the same thing in the words other forms list it in
            value = Answer(str(value[0]), [str(x) for x in value])
    elif fact in _KEYS or fact == "current_fixed_pay" and _all_fixed(facts):
        key = _KEYS.get(fact, "current_ctc")
        if fact == "graduation_date" and re.search(r"\b(month|day|date)\b", str(f.get("label") or ""), re.I):
            return None  # only the year is saved
        if fact == "address" and (line := re.search(r"\bline (\d)|\baddress (\d)\b", f"{f.get('label') or ''} {label.subject}", re.I)):
            key = {"1": "address_line1", "2": "address_line2"}.get(line.group(1) or line.group(2), "")
            if not key:
                return None
        value, action = _value_for(key, f, facts, job, False, today)
        if action != "fill":
            return None
        if value is None and (entry := _saved(facts, key)):
            value = Answer(entry["answer"], entry.get("choose") or [])
    else:
        named = f"{label.subject} {f.get('label') or ''}".lower()
        name = next((n for words, n in _BY_SUBJECT.get(fact, ()) if re.search(words, named)), _ANSWERS.get(fact))
        entry = _saved(facts, name) if name else None
        value = Answer(entry["answer"], entry.get("choose") or [], bool(entry.get("only_if_required"))) if entry else None
    if value in (None, "", []):
        return None
    got: dict[str, Any] = {"question": f.get("label")}
    if _shape(got, f, value, "fill", key, facts) and got.get("action") == "fill":
        picks = got.get("value")
        if fact == "languages" and any(_foreign(str(p), facts) for p in (picks if isinstance(picks, list) else [picks])):
            return None  # "Fluent" had ticked "Spanish: native fluency"
        if isinstance(picks, list) and len(picks) > 1 and fact not in _SEVERAL:
            # Boxes to tick for one thing: "15 to 30 days" and "Immediate" can't both be so.
            days = facts.values.get("notice_days")
            one = _duration_option(picks, float(days)) if fact == "notice_days" and days is not None else None
            return [one or picks[0]]
        return picks
    return _lowest(f, facts) if fact in reading.YEARS else None


#: Facts that can be several things at once.
_SEVERAL = ("languages", "race", "preferred_location", "contact_method", "nationality")
_LANGUAGES = re.compile(r"\b(english|hindi|malayalam|tamil|telugu|kannada|marathi|bengali|gujarati|punjabi|urdu|spanish|portuguese|french|"
                        r"german|italian|dutch|polish|russian|ukrainian|turkish|arabic|hebrew|mandarin|cantonese|chinese|japanese|korean|"
                        r"vietnamese|thai|indonesian|malay|swedish|danish|norwegian|finnish|czech|hungarian|romanian|greek)\b", re.I)


def _foreign(option: str, facts: Facts) -> bool:
    """An option naming a language the operator never named, unless it says none of them ("Neither Spanish nor ...")."""
    if re.match(r"\W*(neither|none|no)\b", option, re.I):
        return False
    mine = " ".join(str((_saved(facts, n) or {}).get("answer") or "") for n in ("languages",)).lower() \
        + "".join(f" {n}" for n in ("english", "hindi", "malayalam") if _saved(facts, n))
    return any(m.group().lower() not in mine for m in _LANGUAGES.finditer(option))


def _lowest(f: dict[str, Any], facts: Facts) -> str | None:
    """Every choice of years above the operator's own ("3 to 4", "4 to 5", "5+"): the lowest one (operator, 2026-12-25)."""
    real = [str(o) for o in f.get("options") or [] if not re.match(r"\W*(select|choose|please)\b", str(o), re.I)]
    least = [float(m.group()) if (m := re.search(r"\d+(?:\.\d+)?", o)) else None for o in real]
    mine = float(facts.values.get("years_experience") or 0)
    if len(real) < 2 or None in least or min(least) <= mine:
        return None
    return real[least.index(min(least))]


def _written_as(fact: str, f: dict[str, Any]) -> str | None:
    """A statement about a place, asked for in writing: the fact that holds it. The one part of a home it names, else all of it."""
    if fact == "citizenship":
        return "nationality"
    if fact != "lives_in":
        return None
    parts = [p for p in ("city", "state", "country") if re.search(rf"\b{p}\b", str(f.get("label") or ""), re.I)]
    return parts[0] if len(parts) == 1 else "location"


#: "If yes, give details", "If you answered Yes above, ...": what it asks hangs on another question's answer.
_FOLLOW_UP = re.compile(r"^\W*if\W+(yes|no|so|not|applicable|other|you\s+(have\s+)?(answered|selected|chose|chosen|replied|said))\b", re.I)


_WANTS_WORDS = re.compile(r"\b(describe|explain|elaborate|tell (us|me)|walk (us|me)|outline|in detail|examples?|briefly|give details|"
                          r"what was|how did you|(and|please|also) (specify|list|mention|share|name))\b", re.I)


def wants_words(text: str) -> bool:
    """More than a Yes, a No or a number: "Have you tuned a model? Describe the data"."""
    return bool(_WANTS_WORDS.search(text))


def _is_question(f: dict[str, Any], words: int = 6) -> bool:
    """A sentence, no bare heading ("Headline", "Role description"): nobody can tell what those want without the form."""
    text = str(f.get("label") or "")
    if re.search(r"\b(day|month|year)\W*$", text, re.I) and "?" not in text:
        return False  # one box of a date
    return "?" in text or len(re.findall(r"\w+", text)) >= words


def _all_fixed(facts: Facts) -> bool:
    return str((_saved(facts, "current_variable") or {}).get("answer") or "").strip() == "0"


def _said(f: dict[str, Any]) -> set[str]:
    from src.autofill.matcher import norm

    return {norm(str(o)) for o in f.get("options") or []}


def _which_skills(f: dict[str, Any]) -> list[str] | None:
    """"Which of these have you used?": the options the operator's own bullets name."""
    from src.autoapply.drafts import _bullet_keys, _tools
    from src.scorer.keywords import canonical_key

    mine = frozenset().union(*_bullet_keys())
    picks = [str(o) for o in f.get("options") or [] if any(canonical_key(t) in mine for t in [str(o), *_tools(str(o))])]
    return picks or None


#: "Can you start within the next 1-2 weeks?", "Available to join in 15 days?": when, not how long the notice is.
_SOON = re.compile(r"\b(start\w*|join\w*|on ?board)\b.{0,60}\b(immediate(ly)?|right away|asap|(with ?in|in|next)( the)?( next)? (a |one |two |(\d+ )+)(days?|weeks?|months?))\b")
_SOON_NOT = re.compile(r"\b(notice|unable|cannot|can t|not|earliest|when|how|if|why|since|worked|experience|provide|explain|contract|project|family|sponsor\w*|visa|permit|require\w*|need|before|citizen\w*)\b")


def starts_soon(f: dict[str, Any], facts: Facts) -> str | None:
    """Yes, as this form writes it, to "can you start within <time>?" when the saved answer to joining at once is Yes
    (operator): 15 days' notice was held against "1-2 weeks" and answered No (2026-12-31). None: no such question."""
    from src.autofill.matcher import norm

    text = norm(str(f.get("label") or f.get("question") or ""))
    if not _SOON.search(text) or _SOON_NOT.search(text) or not re.match(r"(can|could|will|would|are|do) (you|we)\b|(if selected|available)\b", text):
        return None
    saved = _saved(facts, "start_immediately")
    if not saved or _bool(saved) is not True:
        return None
    options = [str(o) for o in f.get("options") or []]
    return next((o for o in options if norm(o) == "yes"), None) if options else "Yes"


def answer(label: Label | None, f: dict[str, Any], facts: Facts, job: dict[str, Any] | None = None,
           today: date | None = None) -> Answered:
    """``f``: the box, as the matcher takes it ({"label", "type", "options", "required"})."""
    from src.autofill.matcher import _ASKS_QUANTITY, _ASKS_YES_NO, bare_date_box, norm

    text = str(f.get("label") or "")
    job = {**(job or {}), "_question": text}

    if label is None or bare_date_box(str(f.get("label") or "")):
        return Answered("leave")  # "Date: day" beside a signature is no date of birth
    if label.fact in ("start_immediately", "notice_days") and not label.condition and (soon := starts_soon(f, facts)):
        return Answered("answer", soon, "start_immediately")
    fact, kind = label.fact, reading.kind_of(label.fact)
    from src.autofill.matcher import _CODE_LANGUAGES

    if fact == "languages" and _CODE_LANGUAGES.search(text):
        return Answered("leave", fact=fact)
    if kind == "special" and fact != "other" or (fact == "other" and label.this_job_only) or label.condition \
            or _FOLLOW_UP.match(str(f.get("label") or "")):
        return Answered("leave", fact=fact)
    if fact == "start_immediately" and (label.asks != "yes_no" or f.get("options") and not {"yes", "no"} <= _said(f)):
        # "How soon can you join us?": the notice period, in this box's own steps.
        label = label.model_copy(update={"fact": "notice_days", "gives": True, "asks": "amount"})
        fact, kind = "notice_days", "value"
    if fact == "location" and (part := _written_as("lives_in", f)) != "location" and re.match(r"\W*(which|what|select)\b", text, re.I):
        fact = part  # "Which country are you currently located in?"
        label = label.model_copy(update={"fact": fact})
    if label.asks in ("words", "which") and not {"yes", "no"} & _said(f) and (written := _written_as(fact, f)):
        fact, kind = written, "value"  # "Select the country you live in": the same fact, written out
        label = label.model_copy(update={"fact": fact, "gives": True})
    if not f.get("options") and wants_words(text) and (kind == "yes" or fact in reading.YEARS) \
            and not (kind == "yes" and truth(label, facts, job, today) is False):
        return Answered("leave", fact=fact)
    if fact == "lives_in" and len(f.get("options") or []) > 1 and not {"yes", "no"} & _said(f):
        from src.autofill.matcher import _shape, _value_for

        got: dict[str, Any] = {}
        value, action = _value_for("based_in_place", f, facts, job, False, today)  # "Which of these do you live in?"
        if value is not None and action == "fill" and _shape(got, f, value, "fill", "based_in_place", facts) and got.get("value"):
            return Answered("answer", got["value"], fact)
    if kind == "yes" and label.asks != "yes_no":
        # "Which ...?", "Give your employee ID": more than the fact says.
        if fact == "skill" and f.get("type") in ("checkbox_group", "multiselect") and (picks := _which_skills(f)):
            return Answered("answer", picks, fact)
        said = None if f.get("options") else truth(label, facts, job, today)
        if said is False:
            # "Any relatives here? Name them": there are none. A box for the name itself takes N/A.
            named = re.search(r"\b(names?|relationship|specify|org|team|rank|id)\b", text, re.I) and not _ASKS_YES_NO.match(norm(text))
            return Answered("answer", "N/A" if named else "No", fact)
        if said and _ASKS_YES_NO.match(norm(text)) and not wants_words(text):
            return Answered("answer", "Yes", fact)  # "Do you have experience with X?" beside a box to type in
        return Answered("leave", fact=fact)
    if fact in reading.YEARS and not label.enough and (_ASKS_QUANTITY.search(norm(text)) or label.asks == "amount") and not wants_words(text) \
            and not {"yes", "no"} & _said(f):
        # "How many years ...?" asks for that number, whatever the second look made of it.
        label = label.model_copy(update={"gives": True, "asks": "amount"})
    if fact == "other" or not label.enough:
        # One the second look has also understood; else it is no question a fact answers (a heading, a stray box).
        asked = fact == "other" and label.enough and label.statement and _is_question(f)
        return Answered("no_fact" if asked else "leave", fact=fact)
    own = reading.own_facts().get(fact)
    if own is not None and own.get("value") is None:
        return Answered("pending", fact=fact)
    if kind == "value" and label.asks == "yes_no" and label.gives and (not f.get("options") or not {"yes", "no"} & _said(f)) \
            and not (fact == "notice_days" and label.number):
        label = label.model_copy(update={"asks": "words"})  # "How did you hear about us?" is no Yes / No, whatever the reading said
    if label.asks == "yes_no":
        said = truth(label, facts, job, today)
        if said is None and kind == "value" and f.get("options") and (value := _written(label, f, facts, job, today)) not in (None, "", []):
            return Answered("answer", value, fact)  # "Are you LGBTQ+?": the option that is the saved answer itself
        if said is None:
            # A place or a job whose country isn't known is this form's matter, no missing fact.
            by_place = fact in ("citizenship", "lives_in", "permanent_resident", "work_right", "sponsorship")
            known = kind == "yes" and not by_place and holds(label, facts, job, today) is None
            return Answered("no_fact" if known else "leave", fact=fact)
        value = _yes_no(label, said, f, facts)
        if value is None and kind == "value":  # "Years of X?": 0-3 / 3+
            value = _written(label, f, facts, job, today)
    else:
        value = _written(label, f, facts, job, today)
    return Answered("leave", fact=fact) if value in (None, "", []) else Answered("answer", value, fact)
