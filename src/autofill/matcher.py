"""Match an application form's fields to the operator's answers (#154).

The userscript sends every field it found -- label, surrounding text, type,
options, required -- and gets back one decision per field:

    fill     the value is known; type it in
    review   filled, but a person should look (salary: units and ranges vary)
    resume   attach the tailored resume PDF
    skip     known and deliberately left empty (cover letter until #83)
    unknown  no answer: leave it empty and highlight it. Never guessed.

Labels are matched against config/ats_fields.yaml and the operator's own answers
in data/ats_answers.yaml. A field whose label says nothing ("Attach", "Type
here...") is matched on the text around it instead.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from src.autofill.facts import LEAVE_EMPTY, Facts, confirmed_rules
from src.autofill.settle import SAVED_ONLY

_FIELDS_PATH = Path(__file__).resolve().parents[2] / "config" / "ats_fields.yaml"

_STOP = frozenset(
    "a an and any are as at be by can do does for from have how i if in is it kindly me mention "
    "my of on or our please provide share so state tell that the this to us we what when where "
    "which will with would you your enter specify "
    # Survey filler: "What gender do you identify as?" asks what "Gender" asks.
    "identify identifies describe describes best select apply all choose one yourself following".split()
)
# Fields that are part of the page's machinery, not the application.
_MACHINERY = re.compile(r"captcha|recaptcha|honeypot|csrf|authenticity_token", re.I)
_CHOICE_TYPES = {"select", "radio", "checkbox_group", "combobox", "multiselect"}
_TEXT_TYPES = {"text", "email", "tel", "url", "number", "textarea", "search", "date", ""}
_OTHER_CURRENCY = re.compile(r"\b(usd|eur|gbp|aud|cad|sgd|aed|dollars?|euros?|pounds?|rmb|cny|yuan|renminbi|jpy|yen|chf"
                             r"|francs?|sek|nok|dkk|pln|myr|ringgit|idr|rupiah|thb|baht|vnd|krw|hkd|nzd|zar|brl|mxn"
                             r"|ils|shekels?|qar|sar|kwd|bhd|omr|riyals?|dirhams?|dinars?)\b|[$€£¥₩₪]", re.I)


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

@lru_cache(maxsize=100_000)
def norm(text: str | None) -> str:
    """Lower-case words only: "What is your Notice Period?*" -> "what is your notice period".
    Remembered: one form asks this of the same few thousand saved wordings over and over."""
    # Accents folded first: "Résumé" is "resume", not "r sum" (Rippling's upload, #290).
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9+]+", " ", t)
    t = re.sub(r"\b(required|optional)\b", " ", t)
    t = re.sub(r"\b(address )?line([1-4])\b", r"\1line \2", t)  # "Address Line1" got the whole address (2027-01-01)
    t = re.sub(r"\s+", " ", t).strip()
    # To state something is to tell it, and no state: "State reason for gaps in your employment" got the home state (2027-01-01).
    t = re.sub(r"(^|\b(?:please|kindly|briefly) )state (?=(?:the|your|any|an?|all|if|whether|how|why|what|when|which|reasons?|briefly)\b)", r"\1mention ", t)
    # CTC written out is CTC: "expected Cost to Company" got the employer's name, for its last word (2027-01-01).
    return re.sub(r"\b(ctc )?cost to (the )?company\b( ctc\b)?", "ctc", t)


@lru_cache(maxsize=50_000)
def _content(text: str) -> frozenset[str]:
    return frozenset(w for w in norm(text).split() if w not in _STOP)


def _content_seq(text: str) -> list[str]:
    return [w for w in norm(text).split() if w not in _STOP]


def _in_order(words: list[str], part: list[str]) -> bool:
    """``part`` side by side inside ``words``."""
    n = len(part)
    return n > 0 and any(words[i:i + n] == part for i in range(len(words) - n + 1))


@lru_cache(maxsize=20_000)
def _phrase_pattern(phrase: str) -> re.Pattern[str] | None:
    start = phrase.startswith("^")
    p = norm(phrase.lstrip("^").rstrip("*"))
    if not p:
        return None
    tail = r"\w*" if phrase.endswith("*") else r"\b"
    return re.compile(rf"{'^' if start else ''}\b{re.escape(p)}{tail}")


def _has_phrase(label: str, phrase: str) -> bool:
    """Whole-word phrase in a normalised label; a trailing ``*`` matches a word prefix, a
    leading ``^`` only the label's start ("^have you": a yes/no question, not "where have you")."""
    pattern = _phrase_pattern(phrase)
    return pattern is not None and pattern.search(label) is not None


# ---------------------------------------------------------------------------
# The field table
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FieldSpec:
    key: str
    asks: tuple[str, ...]
    nots: tuple[str, ...]
    attrs: tuple[str, ...]


@lru_cache(maxsize=1)
def _table() -> tuple[tuple[FieldSpec, ...], frozenset[str], frozenset[str], frozenset[str]]:
    data = yaml.safe_load(_FIELDS_PATH.read_text(encoding="utf-8"))
    specs = tuple(
        FieldSpec(k, tuple(v.get("asks") or ()), tuple(v.get("not") or ()), tuple(v.get("attrs") or ()))
        for k, v in data["fields"].items()
    )
    generic = frozenset(norm(g) for g in data.get("generic_labels") or ())
    placeholders = frozenset(norm(p) for p in data.get("placeholder_options") or ())
    words = frozenset(norm(w) for w in data.get("generic_words") or ())
    return specs, generic, placeholders, words


def field_keys() -> frozenset[str]:
    return frozenset(s.key for s in _table()[0])


def is_generic(label: str) -> bool:
    n = norm(label)
    if not n or n in _table()[1] or len(n) < 2:
        return True
    return all(w in _table()[3] for w in n.split())


def _match_spec(label: str, extra: dict[str, list[str]]) -> tuple[str | None, int]:
    """(key, phrase length) of the longest phrase in ``label``; nots veto a key."""
    best: tuple[str | None, int] = (None, 0)
    for spec in _table()[0]:
        if any(_has_phrase(label, n) for n in spec.nots):
            continue
        for phrase in (*spec.asks, *extra.get(spec.key, ())):
            if _has_phrase(label, phrase) and len(norm(phrase)) > best[1]:
                best = (spec.key, len(norm(phrase)))
    return best


def _match_attrs(attrs: list[str]) -> str | None:
    for raw in attrs:
        # Attributes are identifiers: "firstName", "legalNameSection_firstName".
        a = norm(re.sub(r"([a-z])([A-Z])", r"\1 \2", raw or ""))
        if not a:
            continue
        for spec in _table()[0]:
            if any(a == norm(x) for x in spec.attrs):
                return spec.key
    return None


_AUTOCOMPLETE = {
    "name": "full_name", "given-name": "first_name", "family-name": "last_name", "email": "email",
    "tel": "phone", "tel-national": "phone", "tel-country-code": "phone_country_code",
    "address-level2": "city", "address-level1": "state", "country": "country", "country-name": "country",
    "organization": "current_company", "organization-title": "current_title", "url": "portfolio",
    "postal-code": "postal_code", "street-address": "address", "address-line1": "address_line1",
    "address-line2": "address_line2", "bday": "date_of_birth", "nickname": "preferred_name",
}


# ---------------------------------------------------------------------------
# Choosing an option
# ---------------------------------------------------------------------------

# The unit may stand after both numbers: "15 Days - 30 days" was no range, and a 15-day notice took "Immediate".
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:(?:days?|weeks?|months?|years?|yrs?)\s*)?(?:-|to|–)\s*(\d+(?:\.\d+)?)")
_PLUS = re.compile(r"(\d+(?:\.\d+)?)\s*\+|(?:more than|over|above|at least|greater than)\s*(\d+(?:\.\d+)?)")
_UNDER = re.compile(r"(?:less than|under|below|up to|fewer than)\s*(\d+(?:\.\d+)?)")


_MONTHS_IN = re.compile(r"(\d+(?:\.\d+)?)(\s*(?:-|to|–)\s*)?(\d+(?:\.\d+)?)?(\s*\+)?\s*(?:months?|mos?)\b")


def _months_as_years(low: str) -> str:
    """"less than 6 months" -> "less than 0.5", "6 months - 1 year" -> "0.5 - 1 year"."""
    part = lambda n: f"{float(n) / 12:.4g}" if n else ""  # noqa: E731
    return _MONTHS_IN.sub(lambda m: f"{part(m[1])}{m[2] or ''}{part(m[3])}{m[4] or ''}", low)


def _numeric_option(options: list[str], value: float) -> str | None:
    # Years with months among them (FlexTrade, 2026-12-27: 2 years took "Less than 6 months").
    years = any(re.search(r"\b(years?|yrs?)\b", o.lower()) for o in options)
    # A bare 15 against "2 months (60 days)": of days or of months? Never by the figure alone (PalTech, 2026-12-31: "More than 2 months").
    if not years and any(re.search(r"\bdays?\b", o.lower()) for o in options) and any(re.search(r"\b(weeks?|months?)\b", o.lower()) for o in options):
        return None
    for opt in options:
        low = _months_as_years(opt.lower()) if years else opt.lower()
        if m := _RANGE.search(low):
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo <= value <= hi:
                return opt
        elif m := _UNDER.search(low):
            if value < float(m.group(1)):
                return opt
        elif m := _PLUS.search(low):
            if value >= float(m.group(1) or m.group(2)):
                return opt
        elif re.fullmatch(r"\d+(?:\.\d+)?(?:\s*years?)?", low.strip()) and float(re.match(r"[\d.]+", low.strip()).group()) == value:
            return opt
    return None


_NEGATIVE = re.compile(r"\b(no|not|don t|dont|do not|does not|won t|will not|cannot|can t|never|without|none|"
                       r"decline|neither|unable)\b")


def _polarity_option(real: list[str], cand: str) -> str | None:
    """Yes / No against two sentences that say opposite things ("I will require
    sponsorship" / "I do not require sponsorship"): the one with the same polarity."""
    if cand not in ("yes", "no") or len(real) != 2:
        return None
    negative = [bool(_NEGATIVE.search(norm(o))) for o in real]
    if negative[0] == negative[1]:
        return None
    # Only two wordings of one statement, one negated ("Maybe later" / "Never" are not).
    words = [set(_NEGATIVE.sub(" ", norm(o)).split()) - _STOP for o in real]
    if not words[0] or not words[1] or len(words[0] & words[1]) / len(words[0] | words[1]) < 0.5:
        return None
    return real[negative.index(cand == "no")]


_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
_QTY = re.compile(r"(\d+(?:\.\d+)?)\s*(day|week|month|year)s?\b")


def _as_days(text: str) -> float | None:
    """"15 days" -> 15, "2 weeks" -> 14, "Immediate" -> 0; None without a unit."""
    t = str(text).lower()
    if re.search(r"\bimmediate(ly)?\b|\bright away\b|\bnone\b|\bno notice\b|\bserving\b", t) and not _QTY.search(t):
        return 0.0
    m = _QTY.search(t)
    return float(m.group(1)) * _UNIT_DAYS[m.group(2)] if m else None


#: "What is your official notice period? Is it negotiable?": two things, both known: the days, and that an earlier start is possible.
_NOTICE_AND_LESS = re.compile(r"(what is |what s |mention |please mention )?(your |the )?(official |current )?notice period (and )?(is|can|could|would) (it|this|that|your notice period)( be)? (negotiable|negotiated|shortened|reduced)$")
#: "1 month", "Available in 1 month (30 days)" with its brackets away: one length of time and nothing more.
_PLAIN_TIME = re.compile(r"\W*(?:(?:i am|i can|can|available|availability|join|joining|start|notice|period|of|in|within|after|is)\W+)*(\d+(?:\.\d+)?)\s*(day|week|month|year)s?(?: notice(?: period)?)?\W*")


def _bucket_up(real: list[str], days: float) -> str | None:
    """The smallest plain "N days/weeks/months" option at or above ``days``."""
    best = None
    for opt in real:
        m = _PLAIN_TIME.fullmatch(re.sub(r"\([^)]*\)", " ", opt.lower()))
        if m:
            d = float(m.group(1)) * _UNIT_DAYS[m.group(2)]
            if d >= days and (best is None or d < best[0]):
                best = (d, opt)
    return best[1] if best else None


def _bare_days_option(real: list[str], days: float) -> str | None:
    """Options that are only numbers ("0", "15", "30"; Wipro's "Notice Period (in days)") are
    days: the exact one, else the smallest above, never one picked by a shared digit (a saved
    "0-15 days" took "0", 2026-12-21)."""
    nums = []
    placeholders = _table()[2]
    for opt in real:
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", str(opt))
        if m:
            nums.append((float(m.group(1)), opt))
        elif norm(opt) and norm(opt) not in placeholders:
            return None  # a list that mixes in words is read by _duration_option / pick_option
    above = sorted((n, o) for n, o in nums if n >= days)
    return above[0][1] if above else None


def _duration_option(real: list[str], days: float) -> str | None:
    """A duration against options in any unit: "15 days" picks "Less than 1 month"."""
    for opt in real:
        low = opt.lower()
        unit = (_QTY.search(low) or re.search(r"(day|week|month|year)", low))
        unit_days = _UNIT_DAYS[unit.group(2) if unit and unit.re is _QTY else unit.group(1)] if unit else None
        if unit_days is None:
            if re.search(r"\bimmediate", low) and days == 0:
                return opt
            continue
        if m := _RANGE.search(low):
            if float(m.group(1)) * unit_days <= days <= float(m.group(2)) * unit_days:
                return opt
        elif m := re.search(r"\b(?:within|up to|at most|max(?:imum)?)\s*(\d+(?:\.\d+)?)", low):
            if days <= float(m.group(1)) * unit_days:
                return opt
        elif m := _UNDER.search(low):
            if days < float(m.group(1)) * unit_days or (days == 0 and "immediate" in low):
                return opt
        elif m := re.search(r"(\d+(?:\.\d+)?)\s*\w*\s*(or less|or fewer|max|maximum)", low):
            if days <= float(m.group(1)) * unit_days:
                return opt
        elif m := _PLUS.search(low):
            if days >= float(m.group(1) or m.group(2)) * unit_days:
                return opt
        elif m := re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(day|week|month|year)s?\s*", low):
            if float(m.group(1)) * unit_days == days:
                return opt
    return None


_NOT_A_NO = re.compile(r"no (particular |specific )?(preference|preferences|restriction|restrictions|constraint|constraints|issue|issues|problem|problems)\b")

# A rating scale in words, low to high: "Beginner / Intermediate / Advanced / Expert".
_SCALE_RANK = {
    "none": 0, "no experience": 0, "no knowledge": 0, "no exposure": 0, "not familiar": 0, "never used": 0,
    "poor": 1, "beginner": 1, "novice": 1, "basic": 1, "elementary": 1, "limited": 1, "low": 1,
    "basic knowledge": 1, "fundamental awareness": 1, "awareness": 1,
    "fair": 2, "average": 2, "intermediate": 2, "moderate": 2, "medium": 2, "working knowledge": 2,
    "conversational": 2, "familiar": 2, "satisfactory": 2,
    "good": 3, "proficient": 3, "competent": 3, "advanced": 3, "high": 3, "professional": 3, "strong": 3,
    "hands on experience": 3, "hands on": 3, "skilled": 3,
    "very good": 3.5, "very strong": 3.5,
    "excellent": 4, "expert": 4, "master": 4, "very high": 4, "outstanding": 4, "fluent": 4,
    "native": 4, "native or bilingual": 4,
}


def scale_pick(options: list[str]) -> str | None:
    """One below the top of a rating scale (the operator's rule: 4 of 1-5, 9 of 1-10,
    Advanced of Beginner-Expert), or None when the options are no scale."""
    placeholders = _table()[2]
    real = [o for o in options if norm(o) and norm(o) not in placeholders]
    if len(real) < 3:
        return None
    nums = [re.fullmatch(r"\s*(\d+)\s*(?:[-–:.]\s*\D.*)?", str(o)) for o in real]
    if all(nums):
        vals = [int(m.group(1)) for m in nums]
        if len(set(vals)) == len(vals) and max(vals) - min(vals) == len(vals) - 1:
            ranked = sorted(zip(vals, real))
            return ranked[-2][1]
        return None
    ranks = [_SCALE_RANK.get(norm(o)) for o in real]
    if None in ranks or len(set(ranks)) != len(ranks):
        return None
    return sorted(zip(ranks, real))[-2][1]


_AGE_BELOW = re.compile(r"\b(?:under|below|younger than|less than)\s+(?:the age of\s+)?(\d{1,2})\b")
_AGE_FROM = re.compile(r"\b(\d{1,2})\s*(?:years?(?: of age| old)?\s*)?(?:or|and)\s+(?:over|above|older)\b")


def _age_statement(options: list[str], age: int) -> str | None:
    """The one bracket written as a sentence that is true at this age ("I confirm that I am age 16 or
    over, but under the age of 18"; Nike, 2026-12-24). None unless exactly one is."""
    true = []
    for o in options:
        n = norm(o)
        below, start = [int(x) for x in _AGE_BELOW.findall(n)], [int(x) for x in _AGE_FROM.findall(n)]
        if (below or start) and all(age < x for x in below) and all(age >= x for x in start):
            true.append(o)
    return true[0] if len(true) == 1 else None


_OUTSIDE = re.compile(r"\b(outside|non|not|other than|except|excluding|elsewhere)\b")


def _one_outside(a: str, b: str) -> bool:
    """One says "outside" and the other doesn't: "Outside-USA", saved for one company, picked "USA" from
    another's list of countries (2026-12-25)."""
    short, long = sorted((a, b), key=len)
    # Only where it stands before the shared words ("outside usa"), not later in a sentence ("yes, but not on weekends").
    return bool(re.search(_OUTSIDE.pattern + r"( of| from)?( the)? " + re.escape(short) + r"\b", long)) and not _OUTSIDE.search(short)


_PERCENT = re.compile(r"\s*(\d+(?:\.\d+)?)\s*%\s*")


def _percent_band(real: list[str], value: float) -> str | None:
    """The band a percentage falls in: "1%" is "0-25%", "Up to 25%". A bare "0%" or "25%" is no band."""
    bands = [o for o in real if re.search(r"\d", o) and not re.fullmatch(r"\s*\d+(?:\.\d+)?\s*%?\s*", o)]
    return _numeric_option([re.sub(r"\s*%", "", o) for o in bands], value) and next(
        o for o in bands if _numeric_option([re.sub(r"\s*%", "", o)], value))


def _range_end(option: str, cand: str) -> bool:
    """A bare number against a range that only starts with it: "0%" is not "0-5%"."""
    return bool(re.fullmatch(r"\d+", option) and re.fullmatch(r"\d+( \d+)+", cand))


def pick_option(options: list[str], candidates: list[Any]) -> str | None:
    """The form's own option for an answer, or None. Never the nearest guess."""
    placeholders = _table()[2]
    real = [o for o in options if norm(o) not in placeholders]
    # "B Tech / M Tech Dual Degree" is two degrees, not the one held.
    if not any("dual" in norm(str(c)) for c in candidates):
        real = [o for o in real if not re.search(r"\b(dual|double) degree\b", norm(o))] or real
    # "Indian" sits inside "British Indian Ocean Territory" (M&G, Medline 2026-12-24) and "American Indian".
    if any(norm(str(c)) in ("india", "indian") for c in candidates):
        real = [o for o in real if not re.search(r"\bindian ocean\b|\bamerican indian\b", norm(o))]
    for cand in candidates:
        if cand is None or cand == "":
            continue
        if isinstance(cand, bool):
            cand = "Yes" if cand else "No"
        c = norm(str(cand))
        if not c:
            continue
        for o in real:
            if norm(o) == c:
                return o
        if (m := _PERCENT.fullmatch(str(cand))) and (hit := _percent_band(real, float(m.group(1)))):
            return hit
        for o in real:
            if _range_end(norm(o), c):
                continue
            n = norm(o)
            # "No preference" / "No restrictions" are not a No: they never pick a bare "No".
            if n == "no" and _NOT_A_NO.match(c):
                continue
            if (n.startswith(c + " ") or c.startswith(n + " ")) and not _one_outside(n, c):
                return o
        if len(c) >= 3:
            for o in real:
                n = norm(o)
                if len(n) >= 3 and (_has_phrase(n, c) or _has_phrase(c, n)) and not _one_outside(n, c):
                    return o
        if isinstance(cand, (int, float)) or re.fullmatch(r"\d+(?:\.\d+)?", str(cand)):
            if hit := _numeric_option(real, float(cand)):
                return hit
        if (days := _as_days(str(cand))) is not None and (hit := _duration_option(real, days)):
            return hit
        if hit := _polarity_option(real, c):
            return hit
        if hit := _lead_option(real, str(cand)):
            return hit
    return None


_LEAD = re.compile(r"\s*(yes|no|maybe)\s*[-\u2013\u2014:,]\s*\S", re.IGNORECASE)


def _lead_option(real: list[str], cand: str) -> str | None:
    """An answer saved from another wording of the same list: "Yes - I'm looking forward to the
    new office" against "Yes - I'm excited to work in the new office" (Nasuni's two adverts,
    2026-12-23). Picked only when the answer and exactly one option open with the same
    Yes / No / Maybe and a dash."""
    m = _LEAD.match(cand)
    if not m:
        return None
    lead = m.group(1).lower()
    hits = [o for o in real if (n := _LEAD.match(o)) and n.group(1).lower() == lead]
    return hits[0] if len(hits) == 1 else None


# ---------------------------------------------------------------------------
# Salary
# ---------------------------------------------------------------------------

def _num(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


#: The currency a label names: its code, by word or sign ("$" alone is the US dollar).
_CURRENCY_OF = (("USD", r"\busd\b|\bus ?\$|\bdollars?\b|\$"), ("EUR", r"\beur\b|\beuros?\b|€"),
                ("GBP", r"\bgbp\b|\bpounds?\b|£"), ("AED", r"\baed\b|\bdirhams?\b"), ("SGD", r"\bsgd\b"),
                ("AUD", r"\baud\b"), ("CAD", r"\bcad\b"), ("CHF", r"\bchf\b|\bfrancs?\b"),
                ("SAR", r"\bsar\b"), ("QAR", r"\bqar\b"), ("HKD", r"\bhkd\b"), ("NZD", r"\bnzd\b"),
                ("MYR", r"\bmyr\b|\bringgit\b"),
                ("CNY", r"\bcny\b|\brmb\b|\byuan\b|\brenminbi\b"))  # by name only: ¥ is yen too, asked


_RUPEES = re.compile(r"\b(inr|rs|rupees?|lpa|lakhs?|lacs?)\b|₹", re.I)


def _rates() -> dict[str, float]:
    try:
        from src.config import settings
        rates = settings.autofill.get("exchange_rates")
        rates = rates.as_dict() if hasattr(rates, "as_dict") else (rates or {})
        return {str(k).upper(): float(v) for k, v in rates.items()}
    except Exception:  # noqa: BLE001 - no config: every other currency is asked
        return {}


def foreign_salary(lpa: float, label: str) -> tuple[str | None, str]:
    """The rupee figure in the currency the label names, per month or per year as it asks
    ("current gross salary per month in USD"). (None, reason) for a currency without a rate,
    or a period other than a month or a year."""
    for code, pattern in _CURRENCY_OF:
        # The SGD / AUD / CAD / HKD / NZD codes win over their bare "$".
        if re.search(pattern, label, re.I) and not (code == "USD" and re.search(r"\b(sgd|aud|cad|hkd|nzd)\b", label, re.I)):
            break
    else:
        return None, "asks in another currency"
    rate = _rates().get(code)
    if not rate:
        return None, f"asks in {code}, which has no rate"
    n = norm(label)
    if re.search(r"\b(per hour|hourly|an hour|per day|daily|per week|weekly)\b", n):
        return None, "asks for an hourly / daily / weekly figure"
    yearly = lpa * 100000 / rate
    if re.search(r"\b(per month|monthly|a month|month)\b", n):
        return str(round(yearly / 12)), f"monthly {code}, as the label asks"
    return str(round(yearly)), f"yearly {code}, as the label asks"


def salary_text(lpa: float, label: str, ftype: str, hint: str = "") -> tuple[str | None, str]:
    """The figure as this field wants it, and why: (None, reason) when unsure.

    Units follow the label: "(in LPA)" gets "6", "per month" a monthly rupee
    figure, "INR" or "exact amount" annual rupees. With no unit in the label, the
    box's own example (``hint``: its placeholder, "e.g. 12.5" or "e.g. 1500000")
    says which. With no unit at all, annual rupees ("600000" for 6 LPA; operator,
    2026-12-10), in a number box and a text box alike.
    """
    raw = label or ""
    # "... in your local currency. For example USD, CAD, EUR" (Ecolab): rupees, never the dollars of the example.
    if re.search(r"\blocal currency\b", raw, re.I):
        raw = re.sub(r"\b(for example|for instance|e\.? ?g\.?|such as|like|i\.? ?e\.?)\b[^.)?]*", " ", raw, flags=re.I)
    n = norm(raw)
    if _OTHER_CURRENCY.search(raw):
        return foreign_salary(lpa, raw)
    # "Enter salary in full figures (e.g. For 6 Lakhs - enter 600000)" (Synechron): rupees, whatever unit the example names.
    if re.search(r"\b(in )?full (figures?|amount|number)\b|\benter \d{5,}\b", n):
        return str(round(lpa * 100000)), "annual rupees, as the label asks"
    if re.search(r"(\b|(?<=\d))(lpa|l p a|lakh|lakhs|lac|lacs|lakh per annum|in l)\b", n):  # "(write 10, if it's 10LPA)" too
        return _num(lpa), "in LPA, as the label asks"
    if re.search(r"\b(per month|monthly|month)\b", n):
        return str(round(lpa * 100000 / 12)), "monthly rupees, as the label asks"
    if re.search(r"\b(inr|rupees|rs)\b", n) or "₹" in raw \
            or re.search(r"\b(exact|full|absolute|actual) (amount|figure|number|value)\b|\bin (numbers|digits|figures)\b", n):
        return str(round(lpa * 100000)), "annual rupees, as the label asks"
    h = norm(hint)
    if re.search(r"(\b|(?<=\d))(lpa|l p a|lakh|lakhs|lac|lacs)\b", h):
        return _num(lpa), "in LPA, as the box's example shows"
    if (ex := re.search(r"\d[\d,]*(?:\.\d+)?", hint or "")):
        x = float(ex.group(0).replace(",", ""))
        if x >= 10000:
            return str(round(lpa * 100000)), "annual rupees, as the box's example shows"
        if 0 < x < 200:
            return _num(lpa), "in LPA, as the box's example shows"
    return str(round(lpa * 100000)), "no unit given: annual rupees"


# ---------------------------------------------------------------------------
# Matching one form
# ---------------------------------------------------------------------------

def ats_of(url: str) -> str:
    """"lever/acme" for a Lever posting, "workday/3m" for a Workday tenant, else the host."""
    u = urlparse(url or "")
    host = (u.hostname or "").lower()
    first = next((p for p in u.path.split("/") if p), "")
    for marker, name in (("greenhouse.io", "greenhouse"), ("lever.co", "lever"), ("ashbyhq.com", "ashby"),
                         ("smartrecruiters.com", "smartrecruiters"), ("workable.com", "workable"),
                         ("rippling.com", "rippling")):
        if host.endswith(marker):
            if first in ("embed", "j", "oneclick-ui") or not first:
                return name
            return f"{name}/{first}"
    for marker, name in (("myworkdayjobs.com", "workday"), ("myworkdaysite.com", "workday"),
                         ("recruitee.com", "recruitee"), ("bamboohr.com", "bamboohr"),
                         ("eightfold.ai", "eightfold"), ("keka.com", "keka"), ("oraclecloud.com", "oracle")):
        if host.endswith(marker):
            return f"{name}/{host.split('.')[0]}"
    return host


def company_scope_key(site: str, company: str) -> str:
    """Where a host serves many companies (LinkedIn), one company's own answer is kept under
    "<host>|<company>" (#330: "use mine for this company only")."""
    return f"{site}|{norm(company)}"


def digits_only(f: dict[str, Any]) -> bool:
    """A box that takes only a number: type=number, or LinkedIn's "...-numeric" text boxes."""
    return (f.get("type") or "") == "number" or "numeric" in f"{f.get('id') or ''} {f.get('name') or ''}".lower()


_BARE_COMMENTS = re.compile(r"(additional |other |any |further )*(comments?|remarks?|notes?)")


#: "Please provide the following details: Title, Department, Government Office, State and Country" got "India".
_SEVERAL_DETAILS = re.compile(r"\b(provide|give|enter|state|list) (us )?(the |these )?(following )?(details|information)\b.*\b(title|department|name|office)\b")


def _asks_nothing(f: dict[str, Any]) -> bool:
    """An optional box that only says "Comments": the questions around it are not its question (Photon's got
    "Yes" from the block it stands in, 2026-12-27). One whose own text asks something is still answered."""
    around = f.get("context") or ""
    return not f.get("required") and bool(_BARE_COMMENTS.fullmatch(norm(f.get("label") or ""))) \
        and not around.strip().endswith("?")


def question_text(f: dict[str, Any]) -> str:
    """What the field asks, as a person would read it."""
    label = (f.get("label") or "").strip()
    if is_generic(label) and not _asks_nothing(f):
        label = (f.get("context") or "").strip()
    return re.sub(r"\s+", " ", label.replace("*", " ")).strip()[:300]


# "If yes, please give their name and job title": a follow-up about someone or
# something else. Never a profile fact; only the operator's own answers.
_FOLLOW_UP = re.compile(r"^(if (yes|no|so|applicable|any|other)|if you (have|are|answered|selected|chose|do)"
                        r"|if there|please (provide|specify|explain|give|share) (the )?details)\b")


_RATING_ASK = re.compile(r"\b(rate|rating|scale|proficien\w*|level|expertise|expert|comfort\w*|confiden\w*|"
                         r"familiar\w*|knowledge|skill\w*|strength|how good|how well|competen\w*)\b")


#: The pay asked in words no phrase of the list has (LinkedIn and Greenhouse, read 2027-01-01).
_CURRENT_PAY = re.compile(r"^(what is |what s )?(your )?(cctc|c ctc)\b(?!.*\b(ectc|expected|notice)\b)")
_WANTED_PAY = re.compile(r"^(your )?tentative (salary|ctc|compensation)\b"
                         r"|\b(minimum|lowest) (annual |monthly |yearly )?(base )?(salary|ctc|compensation|pay)\b.*\byou (would|will|can|d) accept\b"
                         r"|\bwhat (annual |monthly |base )*(ctc|salary|compensation|pay) are you looking for\b")
#: "How many years have you worked on Power BI": of experience, though the word is not there.
_YEARS_DOING = re.compile(r"^(for )?how many years have you (been )?(\w+ )?(worked|working|used|using|written|writing|built|building|coded|coding|developed|developing)\b")
#: "... within 0-30 days", "less than 30 days", "30 days or less"
_NOTICE_LIMIT = re.compile(r"\b(?:within|under|less than|up to|upto|maximum|max|at most|below)(?: a)?(?: \d+(?: to)?)? (\d+) days\b")
_BARE_SALARY = re.compile(r"^(annual |yearly |desired |target |your )?(salary|compensation|ctc expected)"
                          r"( amount| per annum| per year| annual)?$")
# "What is your salary?" names no side but asks what is paid now: the current one (operator,
# 2026-12-14: Mindera, Workable). A box that just says "Salary" stays the expected one.
_WHAT_IS_SALARY = re.compile(r"^(what is|what s|whats) your (annual |yearly |monthly |gross |base |fixed )*"
                             r"(salary|ctc|compensation|package)( amount| per annum| per year| per month)?$")


#: "I identify my gender as:", "Please confirm your gender", "Sex": one fact (operator, 2026-12-16:
#: answered Male ~30 times as the wording changed). Not transgender / LGBTQ+ / pronoun questions.
_GENDER_ASK = re.compile(r"\b(gender|sex)\b")
_NOT_GENDER = re.compile(r"\b(transgender|trans|lgbt\w*|queer|pronouns?|orientation|sexual|assigned at birth|same as)\b")


#: Keys whose answer is a name (an employer, a job title), never a yes or no.
_NAME_KEYS = frozenset({"current_company", "current_title"})
#: A question asked of the person ("are you ...", "have you ..."), wherever it starts.
#: "Where have you most recently worked?": a question word first asks for the name itself.
_WH_ASK = re.compile(r"(where|what|which|who|whom|whose|how|when|name|list|enter|please)\b")
_YES_NO_ASK = re.compile(r"\b(are|have|do|did|were|was) you\b|^(is|has|does|did) your\b")


# ---------------------------------------------------------------------------
# What a question about the right to work, or a statement to agree to, really says
# ---------------------------------------------------------------------------

def _sentences(text: str) -> list[tuple[str, bool]]:
    """(normalised sentence, is it a question) for each sentence of a label."""
    # "Are you a U.S. Citizen?" is one sentence: its dots cut it in two, and nobody answered it (2027-01-01).
    text = re.sub(r"\bU\.\s?S\.(?:\s?A\.)?(?=\s+\w)", "United States", text or "")
    parts = re.split(r"(?<=[.?!;:])\s+(?=[\"'“‘(]?[A-Z])|(?<=\?)\s+|[\n•]+", re.sub(r"[ \t]+", " ", text))
    return [(n, "?" in p) for p in parts if (n := norm(p))]


#: "... without restriction", "... without needing visa sponsorship": the plain question still.
_WITHOUT = re.compile(r"\bwithout( \w+){0,6}? (restrict\w*|limit\w*|sponsor\w*|visas?|permits?|authori[sz]ation)\b")
#: Words that turn "allowed to work" round: what forbids it, or a permission that was lost.
_NOT_FREE = re.compile(
    r"\b(non ?compet\w*|restrict\w*|limit(s|ing|ations?)|limited (to|by|right|permission|authori[sz]ation)|prevent\w*|prohibit\w*"
    r"|preclud\w*|forbid\w*|forbade|barred|hinder\w*|imped\w*|competitors?|denied|refused|revoked|rejected|expir\w*|lost|unable"
    r"|(not|never|cannot|(are|is|was|were|do|does|did|have|has|would|could|will|can|won)n? t)( \w+){0,2} "
    r"(authori[sz]ed|allowed|permitted|eligible|entitled|able|have|hold|possess))\b")
#: "allowed to work night shifts / overtime / from home": a way of working, not the right to work.
_WAY_OF_WORKING = re.compile(
    r"\bto( legally| lawfully)? work( (a|an|on|in|the|any|during|through|over))* (nights?|days?|evenings?|mornings?|rotational|rotating"
    r"|weekends?|shifts?|overtime|holidays?|flexible|extra|long|longer|onsite|site|call|hybrid|\d+)\b")
_FROM_AFAR = re.compile(r"\bto( legally| lawfully)? work (remote(ly)?|from (home|anywhere)|alone)\b")
_RIGHT_PAPER = (r"(permits?|authori[sz]ations?|visas?|sponsor\w*|right to work|permission to work)")
#: "Do you require a work permit ...?": Yes means the applicant has no right to work yet.
_NEEDS_PAPER = re.compile(
    r"\b(help|assist\w*|support)\b( \w+){0,8}? (visas?|work permits?)\b|"  # "require any help from Ensono to file visa for you?"
    r"\b(you|i|applicant|candidate)\b( \w+){0,8}? (need|needs|needing|require|requires|requiring|apply for|obtain)\b"
    r"(?! to (provide|show|present|submit|prove|demonstrate|verify|have|be))( \w+){0,8}? " + _RIGHT_PAPER + r"\b"
    r"|^(is|will|would) (a |an |any )?(valid )?(work|residen\w+|employment) (permit|visa|authori[sz]ation)( \w+){0,3} (needed|required)\b")
_NEEDS_NO_PAPER = re.compile(
    r"\b(you|i)\b( \w+){0,4}? (not|never|no longer|don t|won t)( \w+){0,6}? (need|require|requiring|needing)\b( \w+){0,8}? " + _RIGHT_PAPER + r"\b"
    r"|\b(able|allowed|permitted|authori[sz]ed|eligible|entitled|right|can|could|may|legally)\b.*\bwithout( \w+){0,6}? (sponsor\w*|visas?|permits?)\b")
#: "Are you authorized to work in India or do you require sponsorship?": asked first is the right itself.
_RIGHT_OR_NEED = re.compile(r"\b(authori[sz]ed|allowed|permitted|eligible|entitled|right|permit)\b.*\bor\b.*\b(need|require)")


def _right_to_work_ask(text: str, ftype: str = "") -> str | None:
    """What a label naming the right to work asks: "have" (Yes = free to work there), "need" (Yes =
    papers are still needed), or None when neither answers it (a restriction, a non-compete, a shift,
    a permit that was refused). The sentence that asks decides, not the ones explaining it."""
    phrases = [p for spec in _table()[0] if spec.key in ("work_authorization", "sponsorship") for p in spec.asks]
    said = [(n, q) for n, q in _sentences(text) if any(_has_phrase(n, p) for p in phrases) or _NEEDS_PAPER.search(n)]
    said = [x for x in said if x[1]] or said or [(norm(text), False)]
    senses = set()
    for n, _ in said:
        bare = _WITHOUT.sub(" ", n)
        if _NEEDS_NO_PAPER.search(n):
            senses.add("have")
        elif _NOT_FREE.search(bare) or _WAY_OF_WORKING.search(bare) or (
                _FROM_AFAR.search(bare) and not re.search(r"\bcountry\b", bare) and not countries_in(text)):
            senses.add(None)
        elif ftype in ("text", "textarea") and re.match(r"(what|when|why|who|how|which|where)\b", bare) and not re.search(r"\bwhat extent\b", bare):
            senses.add(None)  # "What is the source of your right to work?" in a box: never "Yes"
        elif _NEEDS_PAPER.search(bare) and not _RIGHT_OR_NEED.search(bare):
            senses.add("need")
        else:
            senses.add("have")
    return senses.pop() if len(senses) == 1 else None


#: The job's own place, unnamed: "the country where this position is based", "the country you are applying to".
_JOB_PLACE = re.compile(
    r"\b(country|countries|location|region|state|place|nation|jurisdiction)\b( \w+){0,8}? "
    r"(apply|applying|applied|application|position|job|role|vacancy|opening|based|located|employment|work|working|worked|resides)\b"
    r"|\bwhere( \w+){0,3} (position|job|role|vacancy|opening)\b"
    r"|\b(position|job|role|vacancy|opening) s (country|location)\b|\b(this|that|hiring|job|work) (country|location)\b")
_RIGHTS = re.compile(r"\b(authori[sz]ed|authori[sz]ation|eligible|eligibility|entitled|right to|rights|legally|lawfully|permits?|visas?|sponsor|sponsorship"
                     r"|citizens?|citizenship|nationals?|residents?|residency)\b")
_HOME_ASK = re.compile(r"^(are|were) you (currently |also |already )?(a |an |the )?(legal |lawful |permanent |current )*(citizen|national|resident)\b")
_ELSEWHERE = re.compile(r"\b(other than|another|different|any other|outside|besides|not (a|an|the)|ever)\b")


#: "Are you a citizen of India?", "Are you a US citizen?", "Is your most recent country of citizenship one of ...?"
_CITIZEN_OF_NAMED = re.compile(r"^((are|were) you (currently |also |already )?(a |an |the )?(\w+ ){0,3}?(citizens?|nationals?)\b"
                               r"|is your (most recent |current |primary )?(country of )?(citizenship|nationality)\b)")
#: "If you are not a citizen of India, do you have a work visa or OCI?"
_IF_NOT_CITIZEN = re.compile(r"^if (you are not|not) (currently )?(a |an )?(\w+ )?(citizen|national)\b")


#: "any of the following countries: ...", "any of the countries listed below"
_LISTED_COUNTRIES = re.compile(r"\b(following|listed) (countries|nations|places)\b|\b(countries|nations|places) (are )?(listed|named|mentioned|shown|below)\b", re.I)


def _citizens_of(question: str) -> set[str]:
    """The countries a citizenship question names, by name or by their people ("an Indian citizen"); a list
    after a colon as well, whatever countries it holds ("one of the following countries: Cuba, Iran ...")."""
    if m := _LISTED_COUNTRIES.search(question):
        # Only what the list holds: a country named before it ("this role in India ...") is not on it.
        parts = [re.sub(r"\([^)]*\)", " ", x) for x in re.split(r"[,.;:?\n•·]|\bor\b|\band\b", question[m.end():])]
        return {c for x in parts if len(norm(x).split()) <= 3 for c in {norm(x), *countries_in(x)} if c}
    return countries_in(re.sub(r"\bIndian (citizen|national)", r"India \1", question, flags=re.I))


def _of_the_jobs_country(question: str) -> str | None:
    """"citizen" / "resident" when asked whether the applicant is one of the job's own country, or a citizen of
    one it names (American Express, 2026-12-27: "Are you a Citizen of India?" was answered No)."""
    for n, _ in _sentences(question):
        if _CITIZEN_OF_NAMED.match(n) and _citizens_of(question) and not _ELSEWHERE.search(n):
            return "citizen"
        m = _HOME_ASK.match(n)
        if m and _JOB_PLACE.search(n) and not _ELSEWHERE.search(n) and not countries_in(question):
            return "resident" if m.group(5) == "resident" else "citizen"
    return None


_EXAMPLES = re.compile(r"\(\s*(e\.?\s?g\b|for (example|instance)\b|such as\b|i\.?\s?e\b|examples?:|including\b)[^)]*\)?", re.I)


def _job_countries(job: dict[str, Any] | None) -> set[str]:
    """The countries a job's location names. One may carry only its country's code ("Navi Mumbai (IND)",
    "IND-Pune"; Dow, 2026-12-24) or a city alone ("Bengaluru")."""
    where = str((job or {}).get("location") or "")
    found = countries_in(re.sub(r"\bIND\b", "India", where))
    if not found and where:
        from src.scraper.ats import in_india

        if in_india(where):
            return {"india"}
    return found


#: Keys answered from where the job is: an answer the bot saved for one job's country is no answer for another's.
_BY_COUNTRY_KEYS = frozenset({"work_authorization", "sponsorship", "permit_fact", "permit_needed", "jobs_country_fact"})


def _agreed_text(f: dict[str, Any]) -> str:
    """What a tick or a Yes would say: the label, with the words around it when it is only "I agree"."""
    label = f.get("label") or ""
    if is_generic(label) or len(norm(label).split()) <= 4:
        return f"{label}\n{f.get('context') or ''}"
    return label


#: "I acknowledge (that) I ...", "I confirm that my ...": what comes after says who it is about.
_SAYS_OF_ME = re.compile(r"\b(acknowledge|confirm|declare|certify|agree|understand|attest|represent|affirm|warrant|accept|state)"
                         r"( (and|or) \w+| hereby| below)*( that)? (i|my) ((\w+ ?){1,8})")
#: ... reading, receiving, agreeing, answering truthfully: a compliance statement ...
_OF_COMPLIANCE = re.compile(
    r"^((have|has|had|am|also|hereby|fully|carefully|been|was|do|did|will|freely|voluntarily|personally) )*"
    r"(read|review\w*|receiv\w*|understood|understand|agree\w*|consent\w*|acknowledg\w*|accept\w*|authori[sz]e|certify|confirm|declare|informed|notified|advised"
    r"|offered|made aware|aware|provid\w*|given|giving|complet\w*|answer\w*|submit\w*|suppl\w*|enter\w*|shar\w*|disclos\w*|truthful\w*|honest\w*|applying|"
    r"the (applicant|person|individual|candidate)|responsible|required|to|expected|asked|considered|contacted|voluntarily|have the right to (withdraw|request|access|object))\b")
_OF_MY_FORM = re.compile(r"^((personal|submitted|electronic|typed|job|candidate|online|above|own) )*(information|data|details|answers?|responses?|application|profile|resume|cv|"
                         r"statements?|submission|candidacy|participation|consent|signature|name|electronic|acceptance|agreement|acknowledg\w*|rights?|obligations?|duty|duties|responsibilit\w*|employment (is|will be|with|shall|would))\b")
#: ... and a promise for later under "understand" / "acknowledge" is a notice ("I understand that I will receive ...").
_LATER = re.compile(r"^(will|may|must|shall|should|can|could|would|cannot|might)\b")
#: Terms of the job itself, each with its own answer: never agreed to as a policy is.
_JOB_TERMS = re.compile(r"\b(notice period|days? notice|months? notice|(service|employment|training|year|month) bond|bond (of|for|period|agreement)|non ?compet\w*|non competition|relatives?"
                        r"|family members?)\b")
_WORK_TERMS = re.compile(r"\b(salary|ctc|lpa|pay cut|deduct\w*|relocat\w*|shifts?|overtime|weekends?|days? (a|per) week|day (work )?week|work from (the )?office|in (the )?office|on ?site|travel)\b")
_SOUND = re.compile(r"\b(privacy|personal (data|information)|data (processing|protection|transfer)|true|accurate|correct|truthful|polic(y|ies)|code of conduct|gdpr|"
                    r"terms (and conditions|of (use|service))|background)\b")
#: "Do you understand and have you ever violated our policy?": a second question, about the applicant.
_ALSO_ASKS = re.compile(r"\b(and|or) (have|are|did|do|were|has) you\b(?! (read|review\w*|agree|accept|consent|acknowledge|understand|understood))"
                        r"|\b(have|has) (you|i) ever\b|\b(violated|breached)\b")


def _about_the_applicant(text: str) -> bool:
    """A statement of fact about the applicant, or a term of the job, worded as an agreement ("I acknowledge
    I have a relative working here", "I agree to a 90 day notice period"): its answer is the applicant's
    own, never the Yes that policies, data handling and "all of this is true" always get."""
    for n, _ in _sentences(text):
        for m in _SAYS_OF_ME.finditer(n):
            rest = m.group(6).strip()
            if len(rest.split()) < 2:
                continue  # a label cut short ("... Should I agree, my informat"): says nothing yet
            if m.group(5) == "my":
                if not _OF_MY_FORM.match(rest):
                    return True
            elif _LATER.match(rest):
                if m.group(1) not in ("understand", "acknowledge", "agree", "accept") and not _OF_COMPLIANCE.match(rest):
                    return True
            elif not _OF_COMPLIANCE.match(rest):
                return True
    n = norm(text)
    if _ALSO_ASKS.search(n):
        return True
    return len(n.split()) <= 40 and bool(_JOB_TERMS.search(n) or (_WORK_TERMS.search(n) and not _SOUND.search(n)))


def _is_marketing(f: dict[str, Any]) -> bool:
    """Agreeing would sign up for messages: an optional opt-in, or one with a "No" to pick. A policy
    that only mentions marketing further on is still the policy."""
    said = f"{f.get('label') or ''} {f.get('context') or ''}"
    m = _MARKETING.search(said)
    if not m:
        return False
    if not f.get("required"):
        return True
    policy = _COMPLIANCE.search(said)
    return bool(_opt_out(f)) and not (policy and policy.start() < m.start())


#: "Start Date with Most Recent/Current Employer", "Start Date in Current Role": the newest job's.
_CURRENT_JOB_START = re.compile(
    r"^(your )?(start|joining|hire) date (with|in|at|of|for) (your |the )?((most recent|current|present|latest|last|or) ?)+ "
    r"?(employer|role|job|position|company|employment|organi[sz]ation)( (month|day|year))?$")
_WHEN_START = re.compile(r"\bwhen (would|could|can|will|are) you (be )?(able |available |ready |free )?(to )?(start|begin|commence|join)\b")
#: "Please indicate your earliest availability to begin employment. month" (General Mills, 2026-12-26).
_EARLIEST_START = re.compile(r"\bearliest (possible )?(availability|date) (you (can|could) |to |for )(begin|start|join|beginning|starting|joining)\b")
#: Keys whose answer is a date worked out from today or the profile: a figure the bot saved for one of
#: its boxes is stale, or was another box's.
_DATED_KEYS = frozenset({"start_date", "today_fact", "current_job_start"})


def _wanted_pay_basis(question: str) -> bool:
    """"What is your Desired Annual Gross / Monthly Gross Salary?": the wanted pay, per year or per month."""
    q = norm(question)
    return bool(re.search(r"\b(annual|yearly)\b.*\bmonthly\b|\bmonthly\b.*\b(annual|yearly)\b", q)) and pay_side(q) == "expected"


#: A statement to confirm that denies something: "I confirm that I have not been ...", "I have never been ...".
_DENIAL = re.compile(r"^(i|we) ((hereby|do|can) )*((confirm|declare|certify|affirm|attest|state|warrant)( and (confirm|declare|certify|affirm|attest|warrant))? "
                     r"(that )?)?((i|we) )?(have|am|do|was|were|had) (not|never)\b")


def _says_no(value: Any) -> bool:
    return norm(str(value.text if isinstance(value, Answer) else value)) == "no"


def _asked_as_denial(entry: dict[str, Any] | None, question: str) -> bool:
    """The operator's own answer to this very statement, or to one worded as a denial too."""
    return bool(entry) and any(_DENIAL.match(norm(a)) for a in entry.get("asks") or [])


def _pay_basis(f: dict[str, Any]) -> str | None:
    """The yearly option, when all a pay question's options do is name a basis ("Annual Gross Salary" /
    "Monthly Gross Salary"): the saved figures are yearly."""
    opts = [str(o) for o in f.get("options") or [] if not _PLACEHOLDER_OPTION.match(norm(str(o)))]
    year, other = r"\b(annual(ly)?|yearly|per (annum|year))\b", r"\b(month(ly)?|hour(ly)?|week(ly)?|dail?y|day)\b"
    if len(opts) < 2 or any(re.search(r"\d", o) for o in opts) or not _PAY.search(norm(f.get("label") or f.get("context") or "")) \
            or not all(bool(re.search(year, norm(o))) != bool(re.search(other, norm(o))) for o in opts):
        return None
    yearly = [o for o in opts if re.search(year, norm(o))]
    return yearly[0] if len(yearly) == 1 else None


#: "If you are a foreign national, will you ... require sponsorship?" (The Hartford, 2026-12-25): asked of
#: everyone, with a Yes / No; not the follow-up to a question above.
_IF_FOREIGN = re.compile(r"^if you are (not )?(an? )?(foreign national|non citizen|citizen)\b.*\bsponsor")
#: "... the name and address you provide matches exactly with the name on your Aadhaar card" (Bristol Myers
#: Squibb, 2026-12-25): a statement to confirm, not the address box. The operator's own rule answers it.
_NAME_ON_CARD = re.compile(r"\bname\b.*\b(match\w*|exactly as|same as|as per)\b.*\b(aadha\w*|pan|passport|government)\b")
#: "Please enter your current work location" (Bank of America, 2026-12-25): where the applicant is now, not
#: the job's place or a preferred one, which "work location" alone can mean.
_WORK_LOCATION = re.compile(r"(please )?((enter|confirm|provide|specify|state|select|mention) )?(what is )?(your )?(current|present) work location( city)?")
#: "Have you ever been issued a Cisco Employee ID or Cisco email address?" (2026-12-25): worked there before.
_ISSUED_ID = re.compile(r"(have you (ever |previously )?(been issued|had|held)|were you (ever )?issued) (an? )?(\w+ ){0,4}(employee (id|number)|email address|badge)\b")
#: "What is the approximate timeline for beginning a new position with us?" (Walmart, 2026-12-26): the notice period.
_TIME_TO_START = re.compile(r"\b((approximate|estimated|expected|your|the) )?timeline (for|to) (beginning|starting|joining|begin|start|join)\b"
                            r"( (a|the|this|your|our|any))?( new)?( (position|role|job|team|company|employment|work|us|with us))|"
                            r"^how soon (can|could|would|will) you (be able to )?(begin|start|join)\b(?! .*\b(project|training|course)\b)")
#: A date box after a long notice: "... Enter today's date below to confirm that you have read and understand the above
#: information" (S&P Global, 2026-12-26: the notice speaks of the resume, and the box stayed empty).
_ENTER_TODAY = re.compile(r"\b(enter|provide|add|type|write|fill in|select|input) (today s|todays|the current) date\b")
#: "Are you bonded by your current company/school? If yes, pls state the bond value." (Micron, 2026-12-26): a bond, never
#: the school's name. The saved answer about bonds is the one for it.
_BONDED = re.compile(r"\b(are|were|have) you (currently |been |still )?(bonded|under (a |any )?bond)\b|\bbond value\b")
#: "What would you expect to earn per year in the position for which you have applied?" (Invesco,
#: 2026-12-26): the expected salary, said without the word.
_EXPECT_TO_EARN = re.compile(r"(please )?(state |specify |tell us )?(what|how much) (would|do|did) you (expect|hope|want|like|wish) to (earn|be paid|make)\b"
                             r".*\b(per|a|each) (year|annum|month)\b|"
                             r"(please )?(what|how much) (would|do|did) you (expect|hope|want|like|wish) to (earn|be paid|make)\b"
                             r".*\b(annually|monthly|position|role|job)\b")
#: "Do you hold the professional certifications and/or clearance as outlined in the job description?" (PwC)
_ADVERTS_CERTIFICATES = re.compile(r"\b(certifications?|clearance)\b.*\b(outlined|listed|described|specified|mentioned|stated|required) (in|by) "
                                   r"(the|this) (job|role|position|advert\w*|posting)")


_YEARS_OF = re.compile(r"\b(how many|number of|no of|total) (years|months)\b|\byears of\b")


#: "Phone - with the country code, such as +971", "Mobile number (include country code)": the whole number, not its code.
_PHONE_WITH_CODE = re.compile(r"(your |primary )?(phone|mobile|telephone|contact|cell|whatsapp)( phone| mobile)?( number| no)? ?"
                              r"(please )?(with|incl|including|include|includes|starting with|preceded by|prefixed (by|with)|plus|and)( \w+){0,3}? (country|dialling|dialing|isd|std|area) code\b.*")
_WHOSE_ADDRESS = r"((your |my )?(permanent|current|present|home|residential|correspondence|mailing|communication) (address )?|address )?"
#: The parts of an address below the house, however they are joined ("Area, Road Name" got the applicant's name, 2027-01-01).
_AREA_BOX = re.compile(_WHOSE_ADDRESS + r"(nearest )?(area|road|locality|landmark|colony|sector)( (area|road|street|locality|landmark|colony|sector|name|or|and))*")
_HOUSE_BOX = re.compile(_WHOSE_ADDRESS + r"(house|flat|door|plot|building)( (house|flat|door|plot|building|apartment|number|no|name|or|and))*")
_DISTRICT_BOX = re.compile(_WHOSE_ADDRESS + r"district( name)?")
#: How much school or work there was, asked with these choices only.
#: "Are you on a Career Break?": whoever has a job now is not. Not "Have you ever had one?", and not its length or reason.
_ON_A_BREAK = re.compile(r"^(are you )?(currently |presently |now )*(on|taking) an? (career|employment|work) (break|gap)( currently| now| at present| at the moment)?$")
_NEW_OR_NOT = frozenset({"fresher", "freshers", "fresh", "experienced", "experience"})
#: Given for a child, by its parent. Nobody else has anything to agree to there.
_FOR_A_CHILD = re.compile(r"\b(my|on behalf of|the|of|submitted) (the |a |my )?child\b|\bchild s personal\b|\bas (a |the )?(parent|legal guardian)\b")
#: "Acme may use my details and CV to consider me for this role": agreed to, though no word says so; "CV" made it the upload.
_MAY_USE_MINE = re.compile(r"\b(may|can|will|to) (use|share|process|store|keep|retain|hold|collect)\b.{0,30}\bmy (\w+ ){0,2}(details|data|information|cv|resume|application|profile)\b")


def _key_for(f: dict[str, Any], extra: dict[str, list[str]]) -> str | None:
    yes_no = {norm(str(o)) for o in f.get("options") or []} >= {"yes", "no"}
    bare = norm(f.get("label") or "")
    if not f.get("options") and (f.get("type") or "text") in ("text", "tel", "number", "") and _PHONE_WITH_CODE.fullmatch(bare):
        return "phone_with_code"
    if (f.get("type") or "text") in ("text", "textarea", ""):
        if _AREA_BOX.fullmatch(bare):
            return "address_line2"
        if _HOUSE_BOX.fullmatch(bare):
            return "address_line1"
    if f.get("options") and _DISTRICT_BOX.fullmatch(bare):
        return "district_fact"
    chosen = {norm(str(o)) for o in real_options(f.get("options"))} - {"select", "please select", "select an option", "no selection", ""}
    if len(chosen) == 2 and chosen <= _NEW_OR_NOT:
        return "experienced_fact"
    if _ON_A_BREAK.search(bare):
        return "on_a_break_fact"
    if yes_no and _IF_FOREIGN.match(norm(f.get("label") or "")):
        return "sponsorship"
    if f.get("options") and _IF_NOT_CITIZEN.match(norm(f.get("label") or "")) and countries_in(f.get("label") or ""):
        return "not_citizen_fact"
    if yes_no and _ISSUED_ID.match(norm(f.get("label") or f.get("context") or "")):
        return "employed_here"
    if _FOLLOW_UP.match(norm(f.get("label") or "")):
        return None
    if yes_no and _NAME_ON_CARD.search(norm(f.get("label") or "")):
        return None
    # "Please Enter Salary amount" after "Desired Annual Gross / Monthly Gross Salary?" (NCR, 2026-12-25).
    # Alone it says neither current nor expected: asked.
    if f.get("_after_pay_basis") and re.fullmatch(r"(please )?(enter|provide|specify|mention) (the |your )?salary( amount)?", norm(f.get("label") or "")):
        return "expected_ctc"
    if _TIME_TO_START.search(norm(f.get("label") or f.get("context") or "")):
        return "notice_period"
    if re.fullmatch(r"(your |current |my )?availability( to (join|start))?", norm(f.get("label") or "")) and sum(_as_days(str(o)) is not None for o in f.get("options") or []) > 1:
        return "notice_period"  # with lengths of time to choose from
    if not f.get("options") and _NOTICE_AND_LESS.match(norm(f.get("label") or "")):
        return "notice_period"
    if (_date_part(f) or f.get("type") == "date") and _ENTER_TODAY.search(norm(f.get("label") or f.get("context") or "")):
        return "today_fact"
    if _BONDED.search(norm(f.get("label") or f.get("context") or "")):
        return None
    if _EXPECT_TO_EARN.match(norm(f.get("label") or f.get("context") or "")):
        return "expected_ctc"
    if _WORK_LOCATION.fullmatch(norm(f.get("label") or "")):
        return "location"
    if re.fullmatch(r"(your |home |current )?((zip|postal|pin)( code)? (or )?)?city code", norm(f.get("label") or "")):
        return "postal_code"  # "ZIP / City Code" (Atlas Copco): not the city's name
    if _ADVERTS_CERTIFICATES.search(norm(f.get("label") or "")):
        return "adverts_certificates"
    glab = norm(f.get("label") or f.get("context") or "")
    # "Title" offering Mr. / Ms. (HCLTech): a salutation, not the job title (2026-12-16).
    if glab in ("title", "salutation", "prefix", "name prefix") and \
            any(norm(str(o)) in ("mr", "ms", "mrs") for o in f.get("options") or []):
        return "salutation_fact"
    if _CURRENT_JOB_START.match(glab):
        return "current_job_start"
    if _WHEN_START.search(glab) and (_date_part(f) or f.get("type") == "date"):
        return "start_date"
    if _EARLIEST_START.search(glab):   # a date box: the day; a text box: the notice period, as said in words
        return "start_date" if _date_part(f) or f.get("type") == "date" else "notice_period"
    if _pay_basis(f):
        return "pay_basis"
    # "Country/Region of citizenship" (Siemens), "Phone Country/Region": the country, never the state
    # that "region" means on its own (operator, 2026-12-28).
    if re.match(r"(your |current |primary )*country( or)? region of (citizenship|nationality)\b", glab):
        return "nationality_fact"
    if re.fullmatch(r"(phone|mobile|telephone)( number)? country( or)? region", glab):
        return "country"
    # Walmart labels its box for the local LAST name "Local Given Name(s)", beside "Local First Name"
    # (operator, 2026-12-28): the box's own name says which it is.
    if re.fullmatch(r"local (given|first) names?( s)?", glab) and re.search(
            r"last name|family name|surname", norm(re.sub(r"([a-z])([A-Z])", r"\1 \2", f"{f.get('name') or ''} {f.get('id') or ''}"))):
        return "last_name"
    # "In which country/region do you have citizenship?" (Amazon, 2026-12-24) was read as the state.
    if re.fullmatch(r"(your )?((primary |current )?nationality|citizenship|country of citizenship)"
                    r"|(in )?(which|what) (country|countries)( or region| region)? (do you (have|hold)( your)? citizenship( in)?|are you a citizen of)", glab):
        return "nationality_fact"
    # The date beside a signature: "Date : month" (Blue Yonder's attestation, 2026-12-24), "Date signed".
    if (_date_part(f) or (f.get("type") or "") in ("date", "text")) and not f.get("group") and re.fullmatch(
            r"(date|today s date|todays date|current date|(date signed|signed date|signature date|date of signature|signed on)( date)?)"
            + (r"( (month|day|year))?" if _date_part(f) else ""), norm(f.get("label") or "")) and (
            _date_part(f) or norm(f.get("label") or "") != "date"):
        return "today_fact"
    # "Please enter today's date on your acknowledgement." (PayPal, 2026-12-24)
    if (_date_part(f) or (f.get("type") or "") in ("date", "text")) and re.match(
            r"(please )?(enter|provide|add|type|write|fill in|select) (today s|todays|the current) date\b", norm(f.get("label") or "")):
        return "today_fact"
    if _of_the_jobs_country(f.get("label") or f.get("context") or ""):
        return "jobs_country_fact"
    # "Do you require a work permit to work in the United States?": needing one, not having one.
    if re.search(r"\b(work|residen\w+|employment) permit\b", glab) and "sponsor" not in glab \
            and _right_to_work_ask(f.get("label") or f.get("context") or "", f.get("type") or "") == "need":
        return "permit_needed"
    # "Do you possess a valid residency permit in the country for which the position resides?" (HPE,
    # 2026-12-24) with "Not Applicable": a citizen at home needs none, and "No" reads as no right to work.
    if re.match(r"(do|have) you\b.*\b(residen(cy|ce|t)|work) permit\b", glab) and not _NOT_FREE.search(glab) and any(
            norm(str(o)) in ("not applicable", "n a", "na") for o in f.get("options") or []):
        return "permit_fact"
    # "Citizenship Status" (Medline), "Please indicate your citizenship (please select "Citizen" under
    # respective country ...)" (Intel, 2026-12-24): Workday's own list, "Citizen (India)" / "Non Citizen (India)".
    if re.fullmatch(r"(please (indicate|select|confirm|specify|provide|state|enter) )?(your )?citizenship (status|please select citizen .*)", glab):
        return "citizen_status_fact"
    # "Work Authorization Country" (Wipro): a country, not the yes/no "are you authorised" (2026-12-16).
    if re.fullmatch(r"(work |employment )?authori[sz]ation country|country of (work |employment )?authori[sz]ation", glab):
        return "country"
    # "Education Type" offering College / ITI / Polytechnic (Wipro): the kind of school of the degree.
    if re.fullmatch(r"(education|institution|institute|school) type|type of (education|institution|institute)", glab):
        return "education_type_fact"
    if _GENDER_ASK.search(glab) and not _NOT_GENDER.search(glab) and (f.get("type") or "") != "file":
        return "gender_fact"
    # A salary box whose long instructions name "negotiable" as an answer they refuse ("Please enter
    # a specific amount. Responses such as negotiable ... will not be accepted"): still the amount.
    lab = norm(f.get("label") or "")
    if (f.get("type") or "text") in ("text", "number", "") and not f.get("options") \
            and re.search(r"\b(enter|specify|provide|state|give)\b.{0,40}\b(amount|figure|number|salary)\b", lab) \
            and (side := pay_side(lab.split(" please ")[0] if " please " in lab else lab)) in ("expected", "current"):
        return f"{side}_ctc"
    # "Select the currency for your salary expectation": the currency, not the amount (MoonPay,
    # 2026-12-10: it was keyed expected_ctc, found no amount among the currencies and was asked).
    # An amount asked "in your local currency" stays the amount: the currency is the question only
    # when it is what is chosen (the words say so, or the options are currency codes).
    codes = [str(o).strip() for o in f.get("options") or [] if str(o).strip()]
    if re.search(r"\bcurrenc(y|ies)\b", lab) and (
            re.search(r"\b(select|choose|pick|which|what)\b( is)?( the| your)? currenc", lab)
            or (codes and sum(bool(re.match(r"^[A-Z]{3}\b", c)) for c in codes) >= max(2, len(codes) // 2))):
        return "salary_currency"
    # A box that just says "Salary": the expected one (operator, 2026-12-10). A multi-line box
    # counts too (Workable asks salaries in a textarea).
    if (f.get("type") or "text") in ("text", "number", "textarea", "") and not f.get("options"):
        if _BARE_SALARY.match(norm(f.get("label") or "")) or _WANTED_PAY.search(norm(f.get("label") or "")):
            return "expected_ctc"
        if _CURRENT_PAY.search(norm(f.get("label") or "")):
            return "current_ctc"
        if norm(f.get("label") or "") in ("ctc", "your ctc", "ctc in lpa", "ctc lpa"):
            return "current_ctc"  # got the previous job's "N/A" (LinkedIn, 2026-12-30)
        if _WHAT_IS_SALARY.match(norm(f.get("label") or "")):
            return "current_ctc"
    # "You declare that you have read and agree to the privacy notice ...": [ ] I consent.
    # Compliance is always agreed to, never asked (operator, 2026-12-15, #328); an optional
    # marketing opt-in (SMS updates, newsletters, job alerts) is not compliance and stays empty.
    consent_text = " ".join([f.get("label") or "", f.get("context") or ""] + [str(o) for o in f.get("options") or []])
    # Nor is a statement of fact about the applicant ("I acknowledge I have a relative working here").
    opt_in = _is_marketing(f)
    no_consent = opt_in or _about_the_applicant(_agreed_text(f)) or not f.get("required") and bool(_FOR_A_CHILD.search(norm(consent_text)))
    if not no_consent and (f.get("type") or "") in ("checkbox", "checkbox_group") and (_CONSENT.search(consent_text) or _MAY_USE_MINE.search(norm(consent_text))):
        return "consent_box"
    # A tick that says only "Confirm": it got another question's answer by that word, and stayed empty.
    if not no_consent and f.get("type") == "checkbox" and norm(f.get("label") or "") in ("confirm", "i confirm", "confirmed") \
            and not _MARKETING.search(consent_text):
        return "consent_box"
    # The same as a list with only an acknowledgement to choose ("Point of data transfer":
    # "I acknowledge this"; Greenhouse's "Acknowledgment of Data Transfer": "Acknowledge / Confirm").
    if not no_consent and (f.get("type") or "") in ("select", "combobox", "radio") and _only_acknowledgement(f):
        return "consent_box"
    # A consent asked as Yes / No ("I agree that PUMA may transfer my candidate profile to a
    # candidate pool ...", Workday, 2026-12-18): agreed to, as a tick box would be. Only a statement
    # of agreeing, never a fact to confirm ("I confirm I have 5 years ...").
    opts_n = {norm(str(o)) for o in f.get("options") or []} - {"", "select one", "select", "please select"}
    if not no_consent and (f.get("type") or "") in ("select", "combobox", "radio", "button") \
            and _AGREE_STATEMENT.match(norm(f.get("label") or "")) and opts_n <= {"yes", "no"}:
        return "consent_box"
    # The employer may use AI on the application, with a way out ("Opt-In" / "Opt-Out", Visa, 2026-12-31): consented to.
    if not no_consent and f.get("required") and (f.get("type") or "") in ("select", "combobox", "radio", "button") \
            and _THEIR_AI.search(norm(f.get("label") or "")) and opts_n and opts_n <= {"yes", "no", "opt in", "opt out", "i opt in", "i opt out"}:
        return "consent_box"
    # The same asked as a question about a policy or terms ("Have you read the Littelfuse Privacy
    # Policy?", "Do you agree to the terms in our Privacy Policy?", 2026-12-18): Yes.
    if not no_consent and (f.get("type") or "") in ("select", "combobox", "radio", "button") and opts_n <= {"yes", "no"} \
            and _AGREE_ASK.match(norm(f.get("label") or "")) and _POLICY.search(norm(f.get("label") or "")):
        return "consent_box"
    # A notice to acknowledge (no question about the candidate), all kept on file as compliance
    # (operator, 2026-12-15) -- these held jobs for days (2026-12-23):
    #  - a list with one "I acknowledge ..." option among others (Octane's lie-detector notice:
    #    "I acknowledge I received this notice / I do not reside in Massachusetts");
    #  - a list whose options weren't read, under a notice ("The interview may be recorded ...",
    #    "A Note on AI in the Hiring Process", "Have you read our Privacy Policy?"): "Yes" / "I acknowledge";
    #  - a required single box under a notice ("... a clear background check", "update your spam filter").
    lab_only = " ".join([f.get("label") or "", f.get("context") or ""])
    if not no_consent and _is_notice(lab_only):
        ftype = f.get("type") or ""
        opts = [str(o) for o in f.get("options") or [] if not _PLACEHOLDER_OPTION.match(str(o))]
        refusal = any(_REFUSE.search(o) and (_ACK_WORD.search(o) or _CONSENT_OPTION.search(o)) for o in opts)
        # A compliance notice with an opt-out ("I understand and provide consent." / "I do not consent
        # to a recorded interview.", EarnIn): required consent is given (operator, 2026-12-15). A plain
        # "I agree / I do not agree" to something else (a background check) is still asked.
        if refusal and f.get("required") and _COMPLIANCE.search(lab_only) and \
                any(_ACK_WORD.search(o) and not _REFUSE.search(o) for o in opts):
            refusal = False
        if ftype in ("select", "combobox", "radio") and not refusal and (
                any(_ACK_WORD.search(o) and not _REFUSE.search(o) for o in opts) or not opts):
            return "consent_box"  # a list offering "I do not agree" is a real choice: asked
        if ftype == "checkbox" and f.get("required"):
            return "consent_box"
    # A texting / marketing opt-in offered as a choice ("Yes - I consent to receiving text messages" /
    # "No - I do not consent"): always the refusal. Rippling greys "Apply" until it has an answer,
    # though it is not marked required: every Rippling job stopped at "no Submit button" (#328).
    if (f.get("type") or "") in ("select", "combobox", "radio") and _MARKETING.search(consent_text) and _opt_out(f) \
            and not _ABOUT_THIS_APPLICATION.search(consent_text):
        return "marketing_opt_out"
    # "ECTC upto 32LPA" / "Budget is 12 LPA, is that OK?" (Yes / No): within the operator's expectation?
    opts_n = {norm(str(o)) for o in f.get("options") or []}
    if opts_n and opts_n <= {"yes", "no", "select an option", "select", ""} and _BUDGET.search(norm(f.get("label") or "")):
        return "ctc_within"
    # "If you were referred by a current employee, please list their name ... else N/A".
    if _REFERRER_NAME.search(norm(f.get("label") or f.get("context") or "")):
        return "referrer_name"
    if re.search(r"^(were|are|have|was) you (been )?referred\b", norm(f.get("label") or f.get("context") or "")):
        return "was_referred"
    # "Are you currently based out of Bengaluru?" / "Are you currently in Chennai?": a
    # location filter, answered Yes for any place (_based_in_answer).
    if asks_preferred_place(f):
        return "preferred_place"
    if is_place_filter(f.get("label") or f.get("context") or "", f.get("options")):
        return "based_in_place"
    # "Does this (salary range / hybrid setup) fit your expectations?" Yes / No: Yes (operator,
    # 2026-12-10).
    # A text box asking it as a yes/no question takes the same "Yes" ("Is the compensation range ...
    # within your expectatons?", Miter's Ashby form, 2026-12-23).
    fits_q = norm(f.get("label") or f.get("context") or "")
    if _FITS_EXPECTATIONS.search(fits_q) and (
            (opts_n and opts_n <= {"yes", "no", "select an option", "select", ""})
            or (not opts_n and (f.get("type") or "") in ("text", "textarea", "") and re.match(r"(is|are|does|do|will|would) ", fits_q))):
        return "fits_expectations"
    # "Did you graduate in 2021/2022/2023/2024?": a year filter, answered from the
    # graduation year, never from a plain "have you graduated" answer.
    gq = f.get("label") or f.get("context") or ""
    if _education_answer(gq, f, {}) is not None:
        return "education_fact"
    if not f.get("options") and (f.get("type") or "text") in ("text", "textarea") and _asks_city_and_state(gq):
        return "location"
    if not f.get("options") and (f.get("type") or "text") in ("text", "textarea") and _APPLIED_ROLE.fullmatch(norm(gq)):
        return "applied_role"
    if _GRAD_YEARS.search(gq) and re.search(r"\b(19[89]\d|20[0-4]\d)\b", gq):
        return "graduation_year_in"
    ac = (f.get("autocomplete") or "").strip().lower().split()
    if ac and ac[-1] in _AUTOCOMPLETE:
        return _AUTOCOMPLETE[ac[-1]]
    texts = [f.get("label") or ""]
    if is_generic(texts[0]):
        texts = [f.get("context") or ""]
        if _asks_nothing(f):
            return None
    for t in texts:
        key, _ = _match_spec(norm(t), extra)
        # "At your current employer, are you working on a project with Accenture?": a yes/no
        # question that names the employer, not a box for its name (it was answered "Acme Corp",
        # Accenture's Workday, 2026-12-18).
        if key in ("work_authorization", "sponsorship"):
            # "Do you have a non-compete that limits where you are allowed to work?" holds the words,
            # not the question; "need authorization" and "without sponsorship" turn it round.
            sense = _right_to_work_ask(t, f.get("type") or "")
            if key == "work_authorization":
                key = {"have": key, "need": "sponsorship" if "sponsor" in norm(t) else "permit_needed"}.get(sense or "")
            elif any(_NEEDS_NO_PAPER.search(n) for n, _ in _sentences(t)) and sense == "have":
                key = "work_authorization"
        if key == "phone" and _YEARS_OF.search(norm(t)):
            key = None  # "How many years of ... experience ... iOS/Android, mobile sdks": "91" (LinkedIn, 2026-12-30)
        if key in _NAME_KEYS and _YES_NO_ASK.search(norm(t)) and not _WH_ASK.match(norm(t)):
            key = None
        if key in ("current_ctc", "expected_ctc"):
            # The words decide, not the longest phrase: "CTC expected", "your CTC (expected)",
            # "current CTC" -- expected and current are never swapped.
            side = pay_side(t)
            if side == "both":
                return "ctc_both"
            if side in ("expected", "current"):
                return f"{side}_ctc"
        if key:
            return key
    t = norm(texts[0])
    # "What's your expected fixed CTC?", "Salary you are asking for": an amount whose words name
    # one side get that side's figure, however the phrases are split.
    # A bracketed instruction is not the question: "What is your current CTC (Please include only
    # Fixed+Variable)" asks the amount, not whether pay is fixed (Forbes Advisor, 2026-12-11).
    bare = norm(re.sub(r"\([^)]*\)", " ", texts[0]))
    if (side := pay_side(t)) and not _PAY_NOT_AMOUNT.search(bare or t):
        return "ctc_both" if side == "both" else f"{side}_ctc"
    # A rating however it is worded ("Your proficiency level in Python", "How comfortable are you
    # with Airflow?") when its options are a scale: one below the top (the operator's rule).
    if f.get("options") and _RATING_ASK.search(t) and not re.search(r"\bhow (many|much|long)\b", t) \
            and scale_pick([str(o) for o in f["options"]]):
        return "self_rating"
    # "Do you have hands-on experience with Azure ...?", "Have you implemented Medallion
    # Architecture ...?": a skill screening question, answered Yes (the operator's call: these
    # are filters). Not visas, relocation, records, relatives or dates.
    if _SKILL_YES.search(t) and not _NOT_SKILL.search(t):
        return "skill_experience"
    # The same asked as a label: "Experience with Advanced PySpark" (Yes / No), "AI Experience -
    # Prompting" (a box). Yes for a Yes/No; for a box, the years (2).
    if _SKILL_WORDS.search(t) and not _NOT_SKILL.search(t) and not re.search(r"\b(describe|explain|tell us|share|elaborate|summar\w*)\b", t):
        opts = {norm(o) for o in f.get("options") or []}
        if opts and opts <= {"yes", "no", "select an option", "select", ""}:
            return "skill_experience"
        if not opts and (f.get("type") or "text") in ("text", "number", ""):
            return "years_experience"
    # "How many years of Information Technology experience do you currently have?": any
    # years-of-experience question the phrase list doesn't word exactly (not managing/leading).
    if _YEARS_DOING.match(t) and not re.search(r"\b(manag\w*|lead\w*|people|teams?|supervis\w*|company|organi[sz]ation|employer|role)\b", t):
        return "years_experience"
    if re.search(r"\b(how many|number of|no of) (years|months)\b.*\bexperience\b|\b(years|months) of\b.*\bexperience\b", t) \
            and not re.search(r"\b(manag\w*|lead\w*|people|team|supervis\w*|describe|explain|tell us)\b", t):
        return "years_experience"
    return _match_attrs([f.get("name") or "", f.get("id") or "", f.get("automation_id") or ""])


# Two questions this alike are the same question (answer filled as is) ...
SAME = 0.75
# ... and this alike, probably the same (answer filled, outlined for checking).
LIKELY = 0.7
# Options shared by unrelated questions: never evidence that two are the same.
_COMMON_OPTIONS = frozenset({"yes", "no", "other", "prefer not to say", "decline to answer",
                             "i don t wish to answer", "i do not wish to answer", "n a", "none"})


# A list's placeholder is no option: "Select One / Yes / No" is a Yes / No list (JLL 2026-12-18:
# "related to a JLL employee?" got the background check's saved Yes, both lists "Select One").
#: "-None-" between dashes is what a list shows before anything is chosen; a plain "None" is a choice.
NOT_CHOSEN = re.compile(r"\W*[-–—]\s*none\s*[-–—]\W*", re.I)


def real_options(options: Any) -> list[Any]:
    return [o for o in options or [] if not NOT_CHOSEN.fullmatch(str(o))]


_PLACEHOLDER_OPTION = re.compile(r"^(select( one| an option)?|please select|choose( one| an option)?|none selected|-+)$")


def _option_set(options: Any) -> frozenset[str]:
    return frozenset(n for n in (norm(str(o)) for o in options or []) if n and not _PLACEHOLDER_OPTION.match(n))


_BARE_WORDS = frozenset({"yes", "no", "y", "n", "none", "na", "nil", "other", "others", "not",
                         # They say which one, not what: "First" (a name's box) got the No saved for
                         # "do you have a preferred first name?" (2027-01-01).
                         "first", "middle", "last", "second", "next", "previous", "current", "present", "past", "new",
                         "start", "end", "total", "main", "primary", "secondary", "full", "additional", "preferred"})


#: Words that make two otherwise equal labels two boxes ("... month" / "... day", "From" / "To").
_PARTS = tuple(frozenset(x.split()) for x in ("month day year", "from to", "first last middle", "min max minimum maximum", "start end"))


def twins(a: str, b: str) -> bool:
    """Two boxes of one question, told apart by a part's name only: never the same question."""
    x, y = norm(a).split(), norm(b).split()
    if not x or not y:
        return False
    if x[-1] != y[-1] and {x[-1], y[-1]} <= _PARTS[0]:
        return True
    if max(len(x), len(y)) >= 5 and (x[:-1] == y and x[-1] in _PARTS[0] or y[:-1] == x and y[-1] in _PARTS[0]):
        return True  # the whole date, and one part of it
    dx, dy = set(x) - set(y), set(y) - set(x)
    return bool(dx and dy) and any(dx | dy <= part for part in _PARTS)


def question_score(question: str, ask: str, options: Any = (), ask_options: Any = ()) -> float:
    """How surely a stored question ``ask`` is the same as ``question``.

    2.0 same words; >= SAME same content words, or a multi-word ``ask`` inside
    the question, or the same list of (non-yes/no) options with a shared word;
    LIKELY when one question's content words contain the other's ("Gender" vs
    "Gender identity"); below that, a different question.
    """
    # "Please state your gender (this question is voluntary...)" asks what "gender" asks.
    # Both sides alike: a stored question with brackets is the same question
    # ("Are you an OCI (Overseas Citizenship of India) Card Holder?" scored 0.5
    # against its own saved copy, and was asked again every time).
    question_as_read, ask_as_saved = question or "", ask or ""
    question = re.sub(r"\([^)]*\)", " ", question or "") or question
    ask = re.sub(r"\([^)]*\)", " ", ask or "") or ask
    q, a = norm(question), norm(ask)
    if not q or not a:
        return 0.0
    if q == a:
        return 2.0
    # Saved when a question was read to its 300th letter only: the same question, now read whole.
    if 285 <= len(ask_as_saved) <= 300 and len(question_as_read) > 300 and norm(question_as_read).startswith(
            norm(ask_as_saved).rsplit(" ", 1)[0]):
        return 2.0
    if twins(q, a):
        return 0.0
    qc, ac = _content(question), _content(ask)
    score = 0.0
    if qc and ac:
        score = len(qc & ac) / len(qc | ac)
        # Not a small fragment of a paragraph: "[For more information]" (a heading saved as a
        # question) is inside a data-processing notice and filled it with its "Acknowledged" as
        # an unticked box (TopLegal, 2026-12-23).
        if score < SAME and len(a.split()) >= 2 and _has_phrase(q, ask) and (len(qc) <= 15 or len(ac) * 4 >= len(qc)):
            score = SAME + len(a) / 1000
        # The same phrase with filler words between ("working from office" in "... working from the
        # office?", 6sense 2026-12-17: a saved answer missed, the question asked): its content words
        # in order, side by side among the question's. Only a short phrase (2-4 words, a word of
        # substance at each end: "work from office"), never a whole saved question ("Are you serving
        # notice period?" inside "If you are serving notice, your last working day?"), and in a
        # question, not a paragraph of terms ("work-at-home" in a home-office checklist).
        words = a.split()
        if score < SAME and len(ac) >= 2 and len(words) <= 4 and "?" not in ask and len(qc) <= 15 \
                and words[0] not in _STOP and words[-1] not in _STOP \
                and _in_order(_content_seq(question), _content_seq(ask)):
            score = SAME + len(a) / 1000
        small, big = sorted((qc, ac), key=len)
        # A bare "No" / "Yes" (an option read as a question) is inside every question with that
        # word: "If no, please stipulate" got the "Yes" saved for "No" (#290).
        # A lone letter or two is too little to go on: "X (fka Twitter)" is "X" once brackets go,
        # and "X" is inside "Class X percentage" (SmartRecruiters got the 10th marks).
        if score < LIKELY and small <= big and len(big) - len(small) <= 2 and not small <= _BARE_WORDS \
                and any(len(w) >= 3 for w in small):
            score = LIKELY
    qo, ao = _option_set(options), _option_set(ask_options)
    if (len(qo) >= 3 and len(ao) >= 3 and not qo <= _COMMON_OPTIONS
            and len(qo & ao) / len(qo | ao) >= 0.8 and qc & ac):
        score = max(score, 0.9)
    return score


_PAY = re.compile(r"\b(e?ctc|salary|compensation|package|pay|lpa|remuneration|stipend)\b")
_EXPECTED_SIDE = re.compile(r"\b(expect\w*|desired|ectc|requirement|requirements|asking|target\w*)\b")
_CURRENT_SIDE = re.compile(r"\b(current\w*|present|existing|last drawn|last|previous|drawing)\b")
# Salary questions that are not an amount: Yes/No about it, a range, a split, a percentage.
_PAY_NOT_AMOUNT = re.compile(r"\b(negotiab\w*|flexib\w*|budget|range|within|upto|up to|currency|variable|bonus|"
                             r"break ?up|hike|percent\w*|increment|okay|ok|fine|comfortable|acceptable)\b")


_UNIT = r"(lpa|lakhs?|lacs?|l)?\b"
_AMT = r"(\d+(?:\.\d+)?)\s*"


def _lpa(x: str, unit: str | None) -> float | None:
    """An amount in LPA: "12" with a lakh unit, or a rupee figure (1200000 -> 12); else None."""
    v = float(x)
    if unit:
        return v
    return v / 100000 if v >= 100000 else None


def ctc_range(text: str) -> tuple[float | None, float | None] | None:
    """A salary range stated in the question, in LPA: (low, high), (low, None) for "8+ LPA",
    (None, high) for "up to 12 LPA"; None when it names no amount (bare "2-3 years" is no amount)."""
    t = re.sub(r"[–—]", "-", (text or "").lower().replace(",", ""))
    m = re.search(_AMT + _UNIT + r"\s*(?:-|to)\s*" + _AMT + _UNIT, t)
    if m:
        unit = m.group(2) or m.group(4)
        lo, hi = _lpa(m.group(1), unit), _lpa(m.group(3), unit)
        if lo and hi and lo <= hi:
            return lo, hi
    m = re.search(r"\b(?:up ?to|max(?:imum)?|not more than|at most|below|under)\s*" + _AMT + _UNIT, t)
    if m and (hi := _lpa(m.group(1), m.group(2))):
        return None, hi
    m = re.search(_AMT + _UNIT + r"\s*(?:\+|plus\b|and above|or more)\s*" + _UNIT, t)
    if m and (lo := _lpa(m.group(1), m.group(2) or m.group(3))):
        return lo, None
    m = re.search(r"\b(?:min(?:imum)?|at least|starting|from)\s*" + _AMT + _UNIT, t)
    if m and (lo := _lpa(m.group(1), m.group(2))):
        return lo, None
    return None


def _option_band(option: str) -> tuple[float, float] | None:
    """A salary option as (low, high) in LPA: "8 - 12LPA" (8, 12), "12+ LPA" (12, inf),
    "5 LPA" (5, 5), "Up to 5 LPA" (0, 5), "900000" (9, 9); None when it names no amount."""
    t = option.lower().replace(",", "")
    rng = ctc_range(t)
    if rng and rng != (None, None):
        lo, hi = rng
        return (lo if lo is not None else 0.0, hi if hi is not None else math.inf)
    m = re.search(_AMT + r"(lpa|lakhs?|lacs?|l)?\b", t)
    if not m:
        return None
    unit = m.group(2) or ("lpa" if re.search(r"\b(lpa|lakhs?|lacs?)\b", t) else None)
    v = _lpa(m.group(1), unit)
    if v is None and float(m.group(1)) < 100:
        v = float(m.group(1))  # a bare "3" in a list of LPA bands
    if v is not None and re.match(r"\W*(less than|below|under|upto|within|<)", t):  # "Less than 5 lacs" holds 3.6 (Dr Reddy's)
        return (0.0, v)
    if v is not None and re.match(r"\W*(more than|above|over|greater than|>)", t):
        return (v, math.inf)
    return (v, v) if v is not None else None


def salary_option(options: list[str], lpa: float, side: str) -> str | None:
    """The option a salary list takes for ``lpa`` (#290): the band holding it ("8 - 12LPA" for
    9), else the nearest step below for the current salary (4.5 -> "4 LPA") and the nearest
    above for the expected one. None when no option names an amount."""
    bands = [(o, b) for o in options if (b := _option_band(o)) is not None]
    if not bands:
        return None
    holding = [(o, b) for o, b in bands if b[0] <= lpa <= b[1]]
    if holding:
        return min(holding, key=lambda ob: ob[1][1] - ob[1][0])[0]
    if side == "current":
        below = [(o, b) for o, b in bands if b[1] <= lpa]
        return max(below, key=lambda ob: ob[1][1])[0] if below else None
    above = [(o, b) for o, b in bands if b[0] >= lpa]
    return min(above, key=lambda ob: ob[1][0])[0] if above else None


@lru_cache(maxsize=50_000)
def pay_side(text: str) -> str | None:
    """Which salary a question asks for: "expected", "current", "both", or None (no salary).
    Expected and current are never swapped: a question naming one never gets the other."""
    t = norm(_DO_NOT_SAY.sub(" ", text or ""))
    if not _PAY.search(t) and "ectc" not in t:
        return None
    exp, cur = bool(_EXPECTED_SIDE.search(t)), bool(_CURRENT_SIDE.search(t))
    return "both" if exp and cur else "expected" if exp else "current" if cur else None


_CORP_SUFFIX = frozenset("inc incorporated ltd limited llc llp pvt private corp corporation co plc gmbh".split())


def company_names(job: dict[str, Any] | None, site: str = "") -> tuple[str, ...]:
    """The names a question may call this job's company by: its name and the site's slug
    ("greenhouse/envoyglobalinc" -> "envoyglobalinc")."""
    names = [str((job or {}).get("company") or "")]
    if "/" in (site or ""):
        names.append(site.split("/", 1)[1])
    return tuple(n for n in [*names, *_initials(names[0])] if n.strip())


@lru_cache(maxsize=4096)
def _initials(company: str) -> tuple[str, ...]:
    """"TCE" for "Talo Concrete Engineers Limited": "worked with TCE?" was taken for a tool, and answered Yes
    (2027-01-01). Not where the letters are a tool's name ("AWS")."""
    from src.autofill.kinds import _skills

    out = []
    for name in _company_names(company):
        words = [w for w in re.findall(r"[A-Za-z]+", name) if w.lower() not in ("and", "of", "the", "for")]
        short = "".join(w[0] for w in words).upper()
        if 3 <= len(short) <= 6 and short.lower() not in _skills():
            out.append(short)
    return tuple(out)


#: What follows a short brand inside a name run together: "HCL" in "HCLTech", "TCS" in "TCSGlobal".
_BRAND_TAIL = re.compile(r"tech|technologies|technology|soft|software|systems|global|labs|india|group|digital|infotech|infosystems")


def mask_company(text: str, names: Any) -> str:
    """``text`` with the company's name said as "company" (#290): "employed by Okta, Inc. before?"
    and "employed by Envoy Global before?" are one question, answered once for every company.
    A word goes when it is one of a name's words, or (4+ letters) part of a name run together
    ("Envoy" in the slug "envoyglobalinc"); "Inc", "Ltd"... go with it."""
    return _mask_company(text, tuple(str(n) for n in names or ()))


def _plain_words(text: str) -> frozenset[str]:
    """The words of ``text`` only ever written small, where others have a capital: "data" in "experience in
    INCORTA data platform?" is no part of the name "Datavruti" (2026-12-30: the skill question went unanswered).
    Empty when the text is all small: it says nothing then."""
    words = re.findall(r"[^\W\d_][\w]*", text or "")
    if not any(w[0].isupper() for w in words[1:]):
        return frozenset()
    return frozenset(norm(w) for w in words if w.islower()) - {norm(w) for w in words if not w.islower()}


@lru_cache(maxsize=50_000)
def _mask_company(text: str, names: tuple[str, ...]) -> str:
    text = re.sub(r"\([^)]*\)", " ", text or "") or text  # as question_score reads it
    words = {w for n in names or () for w in norm(str(n)).split() if len(w) >= 3 and w not in _STOP}
    joined = [norm(str(n)).replace(" ", "") for n in names or ()]
    if not words and not any(joined):
        return text
    out: list[str] = []
    small = _plain_words(text)
    for w in norm(text).split():
        hit = w in words or (len(w) >= 4 and w not in small and any(w in j for j in joined if j)) \
            or (len(w) >= 3 and w not in _STOP and any(j.startswith(w) and _BRAND_TAIL.fullmatch(j[len(w):]) for j in joined if j))
        if hit or (w in _CORP_SUFFIX and out and out[-1] == "company"):
            if not out or out[-1] != "company":
                out.append("company")
            continue
        out.append(w)
    return " ".join(out)


def _mask_phrase(phrase: str, names: Any) -> str:
    """``mask_company`` for a rule's phrase, keeping what it says about where it may match: "^" (the
    question's start) and a last "*" (a word's start), which the plain words lose."""
    return ("^" if phrase.startswith("^") else "") + mask_company(phrase, names) + ("*" if phrase.rstrip().endswith("*") else "")


# A Yes / No picked from a list never fills a box that asks for an amount or a name: the
# operator ticked Yes on "How many years as an AI engineer 5+?" (two buttons on LinkedIn);
# the same words as a text box elsewhere want a number, not "Yes".
_YES_NO = {"yes", "no"}
_JOB_LABEL = re.compile(r"(job )?(position|role|post|vacancy)( (title|name))?( (you are )?(applied|applying|apply) for)?")
_CITY_STATE = re.compile(r"\bcity( and| or)? (state|province)\b")
_RESIDENCE = re.compile(r"\b(residence|reside|residing|live|living|located|based|current(ly)?|home|your location)\b")
_NOT_RESIDENCE = re.compile(r"\b(school|college|university|employer|company|work(ed|ing)?|job|office|birth|born|prefer\w*|relocat\w*|willing|issued)\b")


def _asks_city_and_state(question: str) -> bool:
    """One box for both ("In what city and state is your primary residence? (e.g. San Jose, CA)"): the state alone was given."""
    n = norm(re.sub(r"\([^)]*\)", " ", question or ""))
    return bool(_CITY_STATE.search(n)) and not _NOT_RESIDENCE.search(n) and (len(n.split()) <= 4 or bool(_RESIDENCE.search(n)))


#: A name on another service is an account there, not what the applicant is called.
_ACCOUNT_NAME = re.compile(r"\b(telegram|skype|discord|slack|wechat|signal|instagram|twitter|github|gitlab|kaggle|leetcode|hackerrank)\b")
_APPLIED_ROLE = re.compile(r"((job )?(position|role|post|vacancy)( (title|name))?|job( title)?|designation) (you are )?(applied|applying|apply) for|"
                           r"(applied|applying|apply) for( the| which)? (position|role|post|job|vacancy)")
_WH_ASK = re.compile(r"^\W*(how|what|which|when|where|who|whom|whose|why)\b|\bhow (many|much|long|old)\b")


def _yes_no_into_box(entry: dict[str, Any], question: str, options: Any) -> bool:
    if options or not entry.get("options"):
        return False
    return norm(str(entry.get("answer") or "")) in _YES_NO and bool(_WH_ASK.search(norm(question)))


_ASIDE = re.compile(r"^\W*(if|in case|when) (you|it|not|your|yes|no)\b", re.I)


def _without_asides(question: str) -> str:
    """The question less what it adds for some: "What is your notice period? If you are serving notice, please mention your
    last working day." asks for the notice period (2026-12-31). A question that begins with its "if" is kept whole."""
    said = re.split(r"(?<=[?])\s+", question.strip(), maxsplit=1)
    if len(said) < 2 or _ASIDE.match(said[0]):
        return question
    rest = [x for x in re.split(r"(?<=[.?!;])\s+", said[1]) if not _ASIDE.match(x)]
    return " ".join([said[0], *rest])


def _pick_of_another_list(entry: dict[str, Any], question: str, options: Any) -> bool:
    """What was picked from one form's list was the nearest among those choices. It holds for the same choices. On
    another list it holds when it is there word for word and is no figure: "30 Days" was the nearest to 15 days where
    15 was not offered. In a box to type it holds for the very same question, and again only when it is no figure
    ("Can join by": 30 Days, 2026-12-31). Otherwise the box is answered from the facts, or by the AI from its own choices."""
    had, said = _option_set(entry.get("options")), norm(str(entry.get("answer") or ""))
    if not entry.get("asked") or isinstance(entry.get("answer"), list) or not had or said in _YES_NO or said.split()[:1] in (["yes"], ["no"]) or said not in had:
        return False
    figure, here = bool(re.search(r"\d", said)), _option_set(options)
    if here:
        return not here <= had | {""} and not had <= here | {""} and (figure or said not in here) or said not in here
    return figure or norm(question) not in {norm(a) for a in entry["asks"]}


#: Where the applicant lives: typed as it is, never as a form's list once put it ("Country": Outside-USA).
_PLACE_KEYS = frozenset({"country", "state", "city", "location"})


def _only_repeats(entry: dict[str, Any], question: str, options: Any) -> bool:
    """A choice of some form's list that says no more than the box's own name: "Experience" (beside "Fresher")
    was typed into a box called "Experience" (2026-12-31). Of "Gross or net?" one word is an answer."""
    said, asked = norm(str(entry.get("answer") or "")).split(), norm(question).split()
    return not options and bool(entry.get("options")) and bool(said) and "or" not in asked and " ".join(said) not in _YES_NO and set(said) <= set(asked)


def _bare_job_label(question: str, ask: str, options: Any) -> bool:
    """A box to type in with only a label for a job takes an answer saved for that label, not for a question
    that has the word: "Position" got the Yes of "open for a contractual position?"."""
    n = norm(question)
    return not options and bool(_JOB_LABEL.fullmatch(n)) and n != norm(ask)


@lru_cache(maxsize=50_000)
def _unit_of(text: str) -> tuple[str, str]:
    """The currency and pay period a question names ("", "" when none): ("USD", "month")."""
    code = next((c for c, pat in _CURRENCY_OF if re.search(pat, text or "", re.I)), "")
    n = norm(text or "")
    period = ("month" if re.search(r"\b(per month|monthly|a month)\b", n) else
              "hour" if re.search(r"\b(per hour|hourly)\b", n) else "")
    return code, period


_CODE_LANGUAGES = re.compile(r"\b(programming|scripting|coding|query|computer|markup)( or \w+| and \w+|/\w+)? languages?\b", re.I)


_OWN_TOWN = re.compile(_WHOSE_ADDRESS + r"(city|town|district|state|province)( (name|or|and|city|town|district|state|province))*")
_WISHED = re.compile(r"\b(birth|born|prefer\w*|like to|want to|willing|desired|wish|open to)\b")


def _operator_answer(question: str, options: Any, facts: Facts,
                     site: str = "", asked_only: bool = False,
                     companies: Any = (), own_only: bool = False) -> tuple[dict[str, Any] | None, float]:
    """The operator's entry for the most alike stored question, and how alike.

    ``companies``: the names of the company asking now. Both sides are compared with the
    company's name said as "company", so an answer given for one company serves them all.
    An answer the operator gave on the questions bot holds for every company and site (#290).
    ``own_only``: the answer depends on the job's country, so one the bot wrote itself for another
    job is passed over, unless both questions name the same country."""
    named = countries_in(question) if own_only else set()
    best: tuple[dict[str, Any] | None, float] = (None, 0.0)
    companies = list(companies or ())
    pay_q = bool(pay_side(question) or _PAY.search(norm(question)))
    typed = None if options else _key_for({"label": question, "type": "text"}, {})
    days_known = facts.values.get("notice_days") is not None and typed == "notice_period"
    detail_known = (typed in _NAME_KEYS or typed in _PLACE_KEYS and len(norm(question).split()) <= 3) and bool(facts.values.get(typed))
    names_earlier = not options and _EARLIER_NAME.fullmatch(norm(question))
    for entry in facts.answers:
        if entry.get("answer") is None or entry.get("key") in field_keys():
            continue
        if names_earlier and norm(str(entry["answer"])) in _YES_NO:
            continue  # "Previous employer" is no part of "Were you ever dismissed by a previous employer?": No
        if detail_known and entry.get("asked") and str(entry["answer"]) in map(str, entry.get("options") or []):
            continue  # picked from one form's list ("Current Designation": Experienced Professional): no job title to type
        if asked_only and not entry.get("asked"):
            continue
        if _OWN_TOWN.fullmatch(norm(question)) and any(_WISHED.search(norm(a)) for a in entry["asks"]):
            continue  # "City" in an address took "In which city would you prefer to work?" (2027-01-01)
        said_by = norm(str(entry.get("company_name") or ""))
        if entry.get("this_job") and said_by not in {norm(str(c)) for c in companies}:
            continue  # "... aligns with ChessKid's need for ...", saved for "the right fit for the position?": written afresh for each job
        if entry.get("asked") and entry.get("by") == "llm" and len(said_by) > 3 and _has_phrase(norm(str(entry["answer"])), said_by) \
                and said_by not in {norm(str(c)) for c in companies}:
            continue  # "I'm excited to join Synechron because ...", saved for "Top 3 reasons to join us": never sent to another company
        if entry.get("asked") and not str(entry.get("source") or "").startswith("answers:") and len(norm(question).split()) > 1 \
                and all(len(norm(a).split()) == 1 for a in entry["asks"]):
            continue  # a one-word label ("Experience": Fresher / Experience) is no part of a longer question (Synechron, 2026-12-25)
        if entry.get("key") in ("languages", "english") and _CODE_LANGUAGES.search(question):
            continue  # "Which programming languages have you used?": "English" was the answer
        if own_only and entry.get("by") and not (named and any(countries_in(a) == named for a in entry["asks"])):
            continue
        if _yes_no_into_box(entry, question, options) or _only_repeats(entry, question, options) or _pick_of_another_list(entry, question, options):
            continue
        # Nor the reverse: the number saved for "Your Mobile Number?" never answers the Yes / No "Is your
        # Aadhaar linked with your mobile number?" (Concentrix, 2026-12-24).
        if {norm(str(o)) for o in options or []} - {"", "select one", "select"} == {"yes", "no"} \
                and re.search(r"\d{6}|@", re.sub(r"[\s()-]", "", str(entry.get("answer") or ""))):
            continue
        if entry.get("company") and entry["company"] != site \
                and entry["company"] not in {company_scope_key(site, c) for c in companies}:
            continue  # an answer kept for one company (a "why join us?" naming it) stays there
        if pay_q and entry.get("asked"):
            # A salary the operator picked from a list holds for that same list only; a box
            # to type in gets the salary rule (the answers file's amounts), never an old pick.
            eo, qo = _option_set(entry.get("options")), _option_set(options)
            if not eo or not qo or len(eo & qo) / len(eo | qo) < 0.8:
                continue
        if days_known and entry.get("asked") and entry.get("options"):
            # The nearest notice period in some list ("30 Days", 15 not offered) is no answer to a box asking
            # for the days: that one gets the applicant's own (Vegapay, 2026-12-27).
            continue
        # The company asking now and the one asked then are both said as "company".
        names = [*companies, *([entry["company_name"]] if entry.get("company_name") else [])]
        q_cmp = mask_company(question, names) if names else question
        if str(entry.get("source") or "").startswith("answers:") and entry.get("key") is not None:
            # The operator's own rule (answers file): its phrases are keywords, as a field key's are --
            # one in the question, whole words, and none of its "not:" phrases ("convicted" in "Have
            # you ever been convicted of a crime?", 2026-12-23; a long question used to miss it).
            nq = norm(q_cmp)
            if any(_has_phrase(nq, n) for n in entry.get("not") or []):
                continue
            first = _without_asides(question)  # before the names are masked: that takes the question mark away
            asked_first = norm(mask_company(first, names) if names else first)
            hit = [a for a in entry["asks"] if _has_phrase(asked_first, _mask_phrase(a, names) if names else a)]
            if not hit and asked_first != nq and any(_has_phrase(nq, a) for a in entry["asks"]):
                continue  # only the side note names it
            if hit and not (pay_side(question) and pay_side(hit[0]) and pay_side(question) != pay_side(hit[0])):
                score = SAME + max(len(h) for h in hit) / 1000
                if score >= best[1]:
                    best = (entry, score)
                continue
        for raw_ask in entry["asks"]:
            ask = mask_company(raw_ask, names) if names else raw_ask
            if _bare_job_label(question, raw_ask, options):
                continue
            side, ask_side = pay_side(question), pay_side(ask)
            if side and ask_side and side != ask_side:
                continue  # an expected-CTC answer never fills a current-CTC question, nor the reverse
            if _PAY_NOT_AMOUNT.search(norm(ask)) and _PAY.search(norm(ask)) \
                    and not _PAY_NOT_AMOUNT.search(norm(question)):
                continue  # "Is your salary negotiable?" Yes never fills a box asking for the salary
            if _unit_of(question) != _unit_of(ask) and _unit_of(question) != ("", ""):
                # A figure saved for "What are your expectations?" (700000 rupees a year) never fills
                # one asked "(monthly gross) (in USD)" (Miratech, 2026-12-23): another currency or period.
                continue
            score = question_score(q_cmp, ask, options, entry.get("options"))
            # Entries are oldest first: on a tie the newest answer wins (the
            # operator answered "based in Bengaluru?" Yes, then No).
            if score >= LIKELY and score >= best[1]:
                best = (entry, score)
    return best


# ---------------------------------------------------------------------------
# Answers worked out per form: dates, age, visas, how you heard
# ---------------------------------------------------------------------------

@dataclass
class Answer:
    """``text`` for a text box; ``choose`` the options to look for, in order of preference."""

    text: Any
    choose: list[Any] = field(default_factory=list)
    only_if_required: bool = False


_DATE_FORMATS = (("dd/mm/yyyy", "%d/%m/%Y"), ("mm/dd/yyyy", "%m/%d/%Y"), ("yyyy-mm-dd", "%Y-%m-%d"),
                 ("dd-mm-yyyy", "%d-%m-%Y"), ("mm-dd-yyyy", "%m-%d-%Y"), ("dd.mm.yyyy", "%d.%m.%Y"),
                 ("yyyy/mm/dd", "%Y/%m/%d"))


_DATE_PART = re.compile(r"dateSection(Month|Day|Year)", re.I)


#: The same said by the label's last word: "Start Date in Most Recent/Current Role month", "When are you
#: available to start? day". Not "Graduation year", nor "When is your last working day?".
_DATE_PART_SAID = re.compile(r"^(?!how )(?=.*\b(when|dates?|availab\w*|notice period)\b)(\w+ ){2,}"
                             r"(?<!\bworking )(?<!\bwork )(?<!\blast )(?<!\bfirst )(?<!\bnext )(?<!\bwhich )(?<!\bwhat )(?<!\bper )(?<!\beach )(?<!\ba )"
                             r"(month|day|year)$")


def _date_part(f: dict[str, Any]) -> str | None:
    """"month" / "day" / "year" for one box of Workday's split date, else None."""
    m = _DATE_PART.search(f"{f.get('automation_id') or ''} {f.get('id') or ''}")
    if m:
        return m.group(1).lower()
    m = _DATE_PART_SAID.match(norm(f.get("label") or "")) if not f.get("group") else None
    return m.group(3) if m else None


def date_answer(d: date, f: dict[str, Any]) -> Any:
    """:func:`date_text`, and for one part of a date the ways a list writes it ("June", "Jun", "6")."""
    text, part = date_text(d, f), _date_part(f)
    if part == "month":
        return Answer(text, [d.strftime("%B"), d.strftime("%b"), text, str(d.month)])
    return Answer(text, [text, str(d.day)]) if part == "day" else text


def date_text(d: date, f: dict[str, Any]) -> str:
    """A date as this field wants it: ISO for a date picker, the format its hint shows, else "9 May 2002"."""
    if part := _date_part(f):
        return {"month": f"{d.month:02d}", "day": f"{d.day:02d}", "year": str(d.year)}[part]
    if (f.get("type") or "") == "date":
        return d.isoformat()
    hint = re.sub(r"\s+", "", f"{f.get('placeholder') or ''} {f.get('label') or ''}".lower())
    for pattern, fmt in _DATE_FORMATS:
        if pattern in hint:
            return d.strftime(fmt)
    return f"{d.day} {d.strftime('%B %Y')}"


def _as_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        return None


def age_on(born: date, today: date) -> int:
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


# Country names a question or a job location may carry, by the name used in the answers file.
_COUNTRIES = {
    "india": ["india"],
    "united states": ["united states", "usa", "america"],
    "united kingdom": ["united kingdom", "uk", "england", "britain", "great britain"],
    "canada": ["canada"], "germany": ["germany"], "france": ["france"], "netherlands": ["netherlands"],
    "ireland": ["ireland"], "singapore": ["singapore"], "australia": ["australia"], "japan": ["japan"],
    "united arab emirates": ["united arab emirates", "uae", "dubai", "abu dhabi"],
    "europe": ["europe", "european union", "eu", "eea"], "switzerland": ["switzerland"],
    "sweden": ["sweden"], "spain": ["spain"], "poland": ["poland"], "israel": ["israel"],
    "new zealand": ["new zealand"], "saudi arabia": ["saudi arabia"], "qatar": ["qatar"],
    "hong kong": ["hong kong"], "malaysia": ["malaysia"], "philippines": ["philippines"],
    "mexico": ["mexico"], "brazil": ["brazil"], "portugal": ["portugal"], "italy": ["italy"],
}
_US = re.compile(r"\bU\.?S\.?A?\b")


def countries_in(text: str) -> set[str]:
    """Every country a text names."""
    n = norm(text)
    found = {c for c, names in _COUNTRIES.items() if any(_has_phrase(n, x) for x in names)}
    if _US.search(text or ""):
        found.add("united states")
    return found


def country_in(text: str) -> str | None:
    """The one country a text names, or None (none, or several)."""
    found = countries_in(text)
    return found.pop() if len(found) == 1 else None


_BOARDS = {"linkedin": "LinkedIn", "naukri": "Naukri", "indeed": "Indeed", "glassdoor": "Glassdoor",
           "instahyre": "Instahyre", "wellfound": "Wellfound", "hirist": "Hirist", "cutshort": "Cutshort",
           "foundit": "Foundit", "iimjobs": "IIMJobs"}
_LEGAL = re.compile(r"[,.]?\s+(inc|llc|ltd|limited|corp|corporation|co|plc|gmbh|pvt|private|software|technologies|"
                    r"technology|solutions|services|india|group|holdings)\.?$", re.I)


def _company_names(company: str) -> list[str]:
    """The company as written, and without its legal or descriptive endings
    ("Razorpay Software Private Limited" -> "Razorpay")."""
    names, name = [], company.strip()
    while name and name not in names:
        names.append(name)
        name = re.sub(r"(\s*[,&]|\s+and)+$", "", _LEGAL.sub("", name)).strip()
    return names


def school_answer(full: str) -> "Answer":
    """A school list is searched by name: the plain name, its short form, the name as written, then
    a list's own "Other" (Accenture's Workday knew no "... (UTES), Nagpur", 2026-12-18)."""
    plain = re.sub(r"\s*\([^)]*\)", "", full).split(",")[0].strip()
    short = re.findall(r"\(([A-Za-z.&]{2,10})\)", full)
    # A list that writes "&" finds nothing for "and", and the other way round (Cisco, 2026-12-25).
    amp = re.sub(r"\band\b", "&", plain) if re.search(r"\band\b", plain) else plain.replace("&", "and")
    alts = [x for x in dict.fromkeys([plain, *short, full, amp, "Other", "Not Listed", "Others", "School Not Listed",
                                      "Unlisted", "University Not Listed"]) if x]
    return Answer(alts[0], alts)


_HEARD_DEFAULTS = ["Company website", "Corporate website", "Company careers page", "Corporate careers site", "Careers page", "Career site", "Careers website",
                   "Company career website", "Company career site", "Career homepage", "Careers homepage", "Career websites",
                   "Company site", "Website", "Job board", "Online", "Internet", "Other"]


_DEGREES = {
    "btech": ["B.Tech", "BTech", "Bachelor of Technology", "Bachelor of Engineering", "B.Eng", "BEng", "B.E.", "Engineering Graduate", "Bachelor's Degree",
              "Bachelors Degree", "Bachelor's", "Bachelors", "Bachelor", "Undergraduate"],
    "be": ["B.E.", "BE", "Bachelor of Engineering", "Bachelor of Technology", "Bachelor's Degree", "Bachelors",
           "Bachelor"],
    "bsc": ["B.Sc", "BSc", "Bachelor of Science", "Bachelor's Degree", "Bachelors", "Bachelor"],
    "bca": ["BCA", "Bachelor of Computer Applications", "Bachelor's Degree", "Bachelors", "Bachelor"],
    "mtech": ["M.Tech", "MTech", "Master of Technology", "Master's Degree", "Masters", "Master"],
    "msc": ["M.Sc", "MSc", "Master of Science", "Master's Degree", "Masters", "Master"],
    "mca": ["MCA", "Master of Computer Applications", "Master's Degree", "Masters", "Master"],
    "mba": ["MBA", "Master of Business Administration", "Master's Degree", "Masters", "Master"],
}


def degree_answer(degree: str, full: str = "") -> Answer:
    """A degree and the names forms list it under ("B.Tech" -> "Bachelor of Technology", "Bachelor's")."""
    alts = [x for x in (degree, full) if x] + _DEGREES.get(norm(degree).replace(" ", ""), [])
    return Answer(degree, list(dict.fromkeys(alts)))


def _study_answer(study: str) -> Answer:
    """"Computer Science (Big Data)": also "Computer Science", which a pick-list is likelier to hold."""
    plain = re.sub(r"\s*\([^)]*\)", "", study).strip()
    return Answer(study, list(dict.fromkeys(x for x in (study, plain) if x)))


def _ym_text(ym: tuple[int, int | None] | None, part: str | None, f: dict[str, Any],
             end: bool = False) -> Any:
    """A (year, month) as one date box wants it: "2025", "06", "06/2025", "2025-06",
    or a whole date for a date picker (the 1st of a start month, the last day of an end month)."""
    if ym is None:
        return None
    year, month = ym
    if (f.get("type") or "") == "date" and part is None:
        import calendar
        month = month or (12 if end else 1)
        day = calendar.monthrange(year, month)[1] if end else 1
        return date(year, month, day).isoformat()
    if part == "year":
        return str(year)
    if part == "month":
        if not month:
            return None
        import calendar

        # "06" for a text box; a month list names it ("June", "Jun") or numbers it (6).
        return Answer(f"{month:02d}", [f"{month:02d}", month, calendar.month_name[month], calendar.month_abbr[month]])
    hint = norm(f"{f.get('placeholder') or ''} {f.get('label') or ''}")
    if (f.get("type") or "") == "month" and month:
        return f"{year}-{month:02d}"
    if "mm" in hint.split() and month:
        return f"{month:02d}/{year}"
    if "yyyy" in hint.split() and "mm" not in hint.split():
        return str(year)
    return f"{month:02d}/{year}" if month else str(year)


#: "Work or Other Experience 1" is Jabil's (2026-12-26).
_SECTION = re.compile(r"^(work (?:(?:or|and) other )?experience|experience|employment|education) (\d+)")


_DATE_WORDS = {"day", "dd", "month", "year", "from", "to", "start", "end", "date", "mm", "yyyy", "dates"}


def bare_date_box(label: str) -> bool:
    """"To month": a date box with nothing said of whose date it is."""
    words = set(norm(label).split())
    return bool(words) and words <= _DATE_WORDS


def _as_entry_field(f: dict[str, Any], v: dict[str, Any]) -> dict[str, Any]:
    """A date box in a job's block (LinkedIn's experience editor names no "Work Experience
    1"): read it as that job's entry, so its From / To come from the profile."""
    label = norm(f.get("label") or "")
    if f.get("group") or not (f.get("entry_company") or f.get("entry_title")):
        return f
    company, title = norm(f.get("entry_company") or ""), norm(f.get("entry_title") or "")
    rows = v.get("_work") or []
    idx = next((i for i, w in enumerate(rows) if company and norm(w.get("company") or "") == company), None)
    if label in ("city", "town", "location"):
        return {**f, "group": f"Work Experience {idx + 1}", "label": "Location"} if idx is not None else f  # "Remote" where that is its place
    if not label or not set(label.split()) <= _DATE_WORDS:
        return f
    if idx is None:
        idx = next((i for i, w in enumerate(rows) if title and norm(w.get("title") or "") == title), None)
    if idx is None:
        return f
    words = norm(f.get("context") or "").split()
    sides = [w for w in words if w in ("from", "start", "to", "end")]
    side = sides[-1] if sides else "from"
    side = "to" if side in ("to", "end") else "from"
    return {**f, "group": f"Work Experience {idx + 1}", "label": f"{side} {f.get('label')}"}


_ENTRY_DESCRIPTION = re.compile(r"((role|job|work|position) )?(description|responsibilities)( of (role|job|work|duties))?")


_ASKED_OF_YOU = re.compile(r"(are|were|do|did|have|had|will|would|can|could|may) you\b")


#: What a form wants to know of an employer or a school besides its name.
_OTHER_THAN_NAME = {"state", "province", "phone", "telephone", "mobile", "number", "url", "website", "site", "link", "email", "address", "street",
                    "pin", "pincode", "zip", "postal", "industry", "size", "type", "code"}


def _group_answer(f: dict[str, Any], v: dict[str, Any]) -> tuple[Any, str] | None:
    """A field inside "Work Experience 2" / "Education 1": that entry of the profile."""
    m = _SECTION.match(norm(f.get("group") or ""))
    if not m:
        return None
    idx = int(m.group(2)) - 1
    # An entry's boxes are short ("Job Title", "From", "To"). A sentence is a question of its own
    # ("Are you legally authorized to work in India?"), whatever section the page seems to be:
    # its "to" is no end date.
    label = f.get("label") or f.get("context") or ""
    if (f.get("type") or "") == "checkbox" and re.match(r"(this is )?my most recent (work experience|job|position|role|employment|employer|education|school|degree)$", norm(label)):
        return ("Yes" if idx == 0 else "No"), "fill"  # BrassRing: the end date goes with it (Infinite, 2026-12-31)
    if len(norm(label).split()) > 5:
        return None
    # Nor is a short yes / no question ("Are you willing to relocate?": its "to" was taken for the end
    # date of the current job and the box skipped, Nike 2026-12-24); "Are you currently employed here?" is.
    if _ASKED_OF_YOU.match(norm(label)) and not re.search(r"\bcurrent(ly)?\b", norm(label)):
        return None
    # The label itself: in a section, "From" / "To" are the question, not filler.
    words = set(norm(label).split())
    part = "month" if "month" in words else "year" if "year" in words else None
    if "country" in words:
        # Worked and studied at home; never the company's name. Which entries there are is checked below for the rest.
        rows = v.get("_education" if m.group(1) == "education" else "_work") or []
        return (v["country"], "fill") if v.get("country") and idx < len(rows) and not words & {"code", "phone"} else None
    is_from, is_to = bool(words & {"from", "start"}), bool(words & {"to", "end"})
    if words & {"date", "dates"}:  # "Date of Joining", "Relieving Date": the entry's own two dates by India's names
        is_from, is_to = is_from or bool(words & {"joining", "joined"}), is_to or bool(words & {"relieving", "relieved", "leaving", "exit"})
    if m.group(1) == "education":
        rows = v.get("_education") or []
        if idx >= len(rows):
            return None
        e = rows[idx]
        if words & {"school", "university", "college", "institution", "institute"}:
            return (Answer(e["institution"], [e["institution"]]), "fill") if e["institution"] else None
        if words & {"field", "study", "major", "specialization", "specialisation", "discipline"}:
            return (_study_answer(e["field"]), "fill") if e["field"] else None
        if words & _OTHER_THAN_NAME:
            return None, "unknown"  # the school's state, phone or site: not kept, and not the operator's own
        if "degree" in words:
            return (degree_answer(e["degree"], e["degree_full"]), "fill") if e["degree"] else None
        if words & {"city", "location", "place", "town"}:
            # The school's place ("UTES, Nagpur" -> Nagpur), never where the operator lives.
            inst = e.get("institution") or ""
            place = inst.rsplit(",", 1)[1].strip() if "," in inst else ""
            return (place, "fill") if place else (None, "unknown")
        if words & {"gpa", "cgpa", "grade", "result", "score", "percentage", "marks"}:
            num = _number(e["score"])
            return (num, "fill") if num else None
        if is_from or is_to:
            text = _ym_text(e["start"] if is_from else e["end"], part, f, end=not is_from)
            return (text, "fill") if text else None
        return None
    rows = v.get("_work") or []
    if idx >= len(rows):
        return None
    w = rows[idx]
    # "Do you currently work here?" / "Current job?" ticks: yes/no. "Current Employer" / "Current
    # Title" (Wipro, 2026-12-16: answered "Yes") name the company or the title, read below.
    if "currently" in words or ("current" in words and words & {"work", "position", "job", "role"}
                                and not words & {"title", "employer", "company", "organization", "organisation", "designation"}):
        return ("Yes" if w["current"] else "No"), "fill"
    if "description" in words or "responsibilities" in words:
        # What the operator did there: never an answer saved for another question. Dow's "Role
        # Description" got "I'm especially excited about ..." (2026-12-24), saved for LinkedIn's "What
        # aspect of the role description interests you?". The resume says it, so an optional box stays
        # empty; a required one (Alcon, 2026-12-24) gets that job's own bullets, word for word.
        said = "\n".join(f"- {b}" for b in w.get("bullets") or [])
        return (said, "fill") if said and f.get("required") and (f.get("type") or "") == "textarea" else (None, "unknown")
    if words & {"supervisor", "manager", "reporting", "referee", "reference"} and not words & {"my"}:
        return None  # someone else's name, title or number: a saved answer of its own, or asked
    if words & _OTHER_THAN_NAME:
        return None, "unknown"  # "Employer State", "Company URL": of the company, never its name
    if words & {"title", "position", "designation", "role"}:
        return w["title"], "fill"
    if words & {"company", "employer", "organization", "organisation"} and not words & {"location", "city", "place", "town"}:
        return w["company"], "fill"
    if words & {"location", "city", "place", "town"}:
        if words & {"city", "town"} and re.match(r"\W*(remote|hybrid|work from home|anywhere)\b", w["location"] or "", re.I):
            return None, "unknown"  # no town
        # That job's place, never where the operator lives.
        return (w["location"], "fill") if w["location"] else (None, "unknown")
    if is_from:
        text = _ym_text(w["start"], part, f)
        return (text, "fill") if text else None
    if is_to:
        if w["current"]:
            return None, "skip"  # "I currently work here" is ticked instead
        text = _ym_text(w["end"], part, f, end=True)
        return (text, "fill") if text else None
    return None


_DEVICE = ["Mobile", "Mobile Phone", "Cell", "Cell Phone", "Cellular", "Personal Mobile", "Mobile (Personal)"]


_BUDGET = re.compile(r"\b(ectc|ctc|salary|budget|compensation|package|pay)\b.*\b\d+(\.\d+)?\s*(lpa|lakhs?|lacs?|l)\b|"
                     r"\b\d+(\.\d+)?\s*(lpa|lakhs?|lacs?)\b.*\b(ctc|salary|budget|compensation|package)\b")


_CONSENT = re.compile(r"\b(consent|privacy|agree|declare|declaration|acknowledg\w*|terms|accept|authori[sz]e|certify|attest|"
                      r"confirm that|true and (correct|accurate|complete)|best of my knowledge|i understand|"
                      r"(allow|permit) (us|[\w&.]+( [\w&.]+)?) to (process|collect|store|use|hold|keep|retain)\b.{0,40}\b(data|details|information))\b", re.I)
_AGREE_ASK = re.compile(r"(have you (read|reviewed|understood)|do you (agree|accept|consent|acknowledge|understand)|"
                        r"did you (read|review)|will you (agree|accept))\b")
_POLICY = re.compile(r"\b(privacy|policy|policies|notice(?! period)|terms|conditions|statement|data protection|gdpr)\b")
_AGREE_STATEMENT = re.compile(r"(i |we )?(hereby )?(agree|consent|acknowledge|accept|authori[sz]e|give (my )?consent)\b")
_CONSENT_OPTION = re.compile(r"\b(i )?(consent|agree|accept|acknowledge|confirm|declare|yes|authori[sz]e)\b|^\W*(i )?opt[ -]?in\b", re.I)
#: The employer's own use of AI on the application, told or asked: a compliance notice like EarnIn's.
_THEIR_AI = re.compile(r"\b(may|might|will|to) use\b.{0,30}\b(automated|ai|a i|artificial intelligence)\b.{0,80}\b(review|recruit\w*|hiring|screen\w*|application|selection)\b", re.I)
_REFUSE = re.compile(r"\b(not|don.t|do not|disagree|decline|no)\b", re.I)
_ACK_WORD = re.compile(r"\b(acknowledg\w*|consent|agree|accept|confirm|understood|i understand)\b", re.I)
_MARKETING = re.compile(r"\b(sms|text messages?|whatsapp updates|newsletters?|marketing|promotional|job alerts?|"
                        r"(updates?|alerts?|information|e-?mails?|notifications?) (about|on|for|of) (new |other |similar |future )?(job|career|employment) (opportunit\w+|openings?|vacanc\w+)|job information, updates|"
                        r"talent (community|network)|future (job )?(opportunities|openings) (emails?|updates)|"
                        r"subscribe)\b", re.I)
_PLACEHOLDER_OPTION = re.compile(r"^\s*(-+\s*)?(select|choose|please (select|choose))\b.*$|^\s*-+\s*$|^\s*$", re.I)


#: Texts from the recruiter about this very application are agreed to (operator, 2026-12-28): a saved answer's or the AI's Yes.
_ABOUT_THIS_APPLICATION = re.compile(r"\b(?:regarding|about|related to|concerning|on|with) (?:the status of )?(?:your|my|this) (?:job |employment )?application\b"
                                     r"|\brecruit(?:ing|er|ment) (?:sms|text)", re.I)


def _opt_out(f: dict[str, Any]) -> str | None:
    """The option that declines (a "No" / "I do not consent" among the choices), if there is one."""
    opts = [str(o) for o in f.get("options") or [] if not _PLACEHOLDER_OPTION.match(str(o))]
    no = [o for o in opts if re.search(r"^\s*no\b|\b(do not|don.t|decline|opt out|unsubscribe)\b", o, re.I)]
    return no[0] if len(no) == 1 and len(opts) > 1 else None


_NOTICE = re.compile(
    r"\b(privacy (policy|notice|statement)|may be recorded|recorded in various formats|note on (ai|artificial intelligence)|"
    r"artificial intelligence .{0,40}(tools|hiring)|background check|spam filter|lie detector|"
    r"data (protection|processing|transfer)|terms (and conditions|of use)|applicant (privacy|notice)|"
    r"i acknowledge|please acknowledge|acknowledg\w+ (that|receipt|this))\b", re.I)
_COMPLIANCE = re.compile(r"\b(privacy (policy|notice|statement)|may be recorded|recorded in various formats|recorded interview|"
                         r"note on (ai|artificial intelligence)|artificial intelligence|data (protection|processing|transfer)|"
                         r"lie detector|applicant (privacy|notice))\b", re.I)
_ASKS_ABOUT_YOU = re.compile(r"^\W*((are|do|did|have|has|were|was|will|would|can|could|is) you\b(?!.{0,40}\b(read|agree|acknowledg\w*|accept|consent|understand)\b)"
                             r"|(what|which|how|describe|tell|please describe|list)\b)", re.I)


def _is_notice(text: str) -> bool:
    """A notice or policy to acknowledge, not a question about the candidate ("Are you ...?")."""
    return bool(_NOTICE.search(text or "")) and not _ASKS_ABOUT_YOU.search(text or "")


def _only_acknowledgement(f: dict[str, Any]) -> bool:
    """A required choice whose every real option agrees ("I acknowledge this"), about consent or the
    options say so themselves: the one answer a compliance question allows."""
    opts = [str(o) for o in f.get("options") or [] if not _PLACEHOLDER_OPTION.match(str(o))]
    if not opts or len(opts) > 2 or any(_REFUSE.search(o) or not _CONSENT_OPTION.search(o) for o in opts):
        return False
    about = " ".join([f.get("label") or "", f.get("context") or ""])
    return bool(_CONSENT.search(about) or all(_ACK_WORD.search(o) for o in opts))


_REFERRER_NAME = re.compile(r"\breferr(ed|al|er)\b.*\b(name|who|list|mention|specify|provide)\b|"
                            r"\b(name|who)\b.*\breferr(ed|al|er)\b")
# The question's own instruction for "not applicable": "if not, please enter N/A".
_SAYS_NA = re.compile(r"\b(?:enter|write|type|put|mention|fill(?: in)?|answer|say)\s+[\"'“]?(?P<val>n\s*/\s*a|na|none|nil|not applicable)\b", re.I)


def _na_form(said: str) -> str:
    """The "not applicable" word as the question spells it ("N/A", "NA", "None")."""
    s = said.strip()
    return re.sub(r"\s+", "", s).upper() if "/" in s or s.lower() == "na" else s.capitalize()


#: "Are you currently in Chennai?": a capitalised place right after "in"/"at"
#: (case-sensitive, so "in your notice period" is not one).
_CURRENTLY_IN = re.compile(
    r"\b[Aa]re you (?:currently |presently |now )?(?:in|at) (?!Notice\b|Position\b|Agreement\b|Need\b)[A-Z][a-z]+\b")

_BASED_IN = re.compile(r"\b(are|do) you (currently )?(based|located|living|residing|reside|staying|stay|live)\b"
                       r".{0,12}\b(out of|in|at|near|around)\b\s+\w")


#: "Which of these cities are you based in?" / "Are you located in any of these locations?"
_WHICH_PLACE = re.compile(r"\b(which|what|any) (one )?(of )?(these |the following |below )?"
                          r"(cities|city|locations?|places?|offices?|hubs?)\b")
#: "Are you local to the Hyderabad area?": a location filter too, Yes (operator, 2026-12-10).
_LOCAL_TO = re.compile(r"\b(are you|you are|is your|currently) (currently |based )?(local|nearby|close) (to|in)\b")
_PLACE_WORDS = re.compile(r"\b(based|located|location|living|live|reside|residing|staying|work from|currently)\b")
_NO_PLACE = re.compile(r"^(no|none|not|neither|other|others|prefer|n a|na)\b|\bnot (located|based|in)\b|\bnone of\b")
#: The same city by its other names.
_PLACE_ALIASES = (("bengaluru", "bangalore", "bangaluru"), ("gurugram", "gurgaon"), ("mumbai", "bombay"),
                  ("chennai", "madras"), ("kolkata", "calcutta"), ("delhi", "new delhi", "ncr"),
                  ("thiruvananthapuram", "trivandrum"), ("kochi", "cochin"), ("pune", "poona"),
                  ("mysuru", "mysore"), ("vadodara", "baroda"))


_FITS_EXPECTATIONS = re.compile(r"\b(fit|fits|align|aligns|match|matches|meet|meets|suit|suits|within|in line with)\b"
                                r".{0,40}\b(your )?expectat\w*")  # "expectatons" (Miter) too


def is_place_filter(question: str, options: Any = ()) -> bool:
    """A location screening question: "Are you based out of Bengaluru?", "Are you currently in
    Chennai?", or a list of places to be in ("Are you located in any of these locations?").
    Answered from the job's own place, never saved (operator, 2026-12-03 and 2026-12-10)."""
    n = norm(question)
    if _BASED_IN.search(n) or _CURRENTLY_IN.search(question or "") or _LOCAL_TO.search(n):
        return True
    places = [o for o in options or () if not _NO_PLACE.search(norm(str(o)))
              and norm(str(o)) not in ("yes", "no", "select", "select an option", "")]
    return bool(places) and bool(_WHICH_PLACE.search(n)) and bool(_PLACE_WORDS.search(n))


def _same_place(option: str, where: str) -> bool:
    o, w = f" {norm(option)} ", f" {norm(where)} "
    if not o.strip() or not w.strip():
        return False
    for names in _PLACE_ALIASES:
        if any(f" {a} " in o for a in names) and any(f" {a} " in w for a in names):
            return True
    return any(f" {word} " in w for word in norm(option).split() if len(word) >= 4)


#: "Preferred work location", "Location preference", "Which office would you like to work from?".
_PREFERRED_PLACE = re.compile(
    r"\b(prefer(red|ence|ences)?|desired)\b( [a-z]+){0,4} (locations?|offices?|city|cities|sites?|places?|located)\b|"
    r"\b(locations?|office|city|site) (preferences?|of choice)\b|"
    r"\b(which|what|where)\b.{0,40}\b(would|do) you (like|prefer|want)\b.{0,20}\b(work|based|located)\b")
_NOT_PREFERRED_PLACE = re.compile(r"\b(relocat\w*|if (yes|no|so)|hybrid|remote|travel|current|commut\w*|shift|contact\w*|reach)\b")


def asks_preferred_place(f: dict[str, Any]) -> bool:
    n = norm(f.get("label") or f.get("context") or "")
    return bool(_PREFERRED_PLACE.search(n)) and not _NOT_PREFERRED_PLACE.search(n) and len(n.split()) <= 25 \
        and not {"yes", "no"} & {norm(str(o)) for o in f.get("options") or []}


def _city(place: str) -> str:
    """"Pune" of "Pune, Maharashtra, India"; "" for a country, a state's worth or "Remote"."""
    first = re.split(r"[,(|]| - ", place or "")[0].strip()
    return "" if not first or countries_in(first) or re.search(r"\b(remote|anywhere|multiple|various)\b", first, re.I) else first


def preferred_place(f: dict[str, Any], job: dict[str, Any] | None, cities: list[str], known_only: bool = False) -> tuple[Any, str] | None:
    """The job's own city whenever it is offered; else a city the operator likes; else any (operator, 2026-12-28:
    fine with being anywhere, "Pune" had gone to a job in Hyderabad). None: neither is known; ``known_only``: or no
    option is the job's place, a liked one or one in India."""
    places = [p.strip() for p in re.split(r"[;|/\n]| or ", str((job or {}).get("location") or "")) if _city(p)]
    options = [str(o) for o in f.get("options") or [] if not re.match(r"\W*(select|choose|please)\b|\W*$", str(o), re.I)]
    if not options:
        if places:
            return Answer(places[0], [places[0], _city(places[0])]), "fill"
        return (Answer(", ".join(cities), list(cities)), "fill") if cities else None
    if not places and not cities:
        return None
    here = next((o for p in places for o in options if _same_place(o, _city(p))), None)
    liked = [o for c in cities for o in options if _same_place(o, c)]
    if here is None and liked and (f.get("type") or "") in ("checkbox_group", "multiselect"):
        return Answer(liked[0], list(dict.fromkeys(liked))), "fill"
    pick = here or next(iter(liked), None) or next((o for o in options if "india" in countries_in(o)), None)
    if pick is None and known_only:
        return None
    pick = pick or next((o for o in options if re.search(r"\b(any|anywhere|no preference|flexible|open to all)\b", o, re.I)), None) \
        or next((o for o in options if not _NO_PLACE.search(norm(o))), options[0])
    return Answer(pick, [pick]), "fill"


def each_its_own_place(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """"Preferred Location 1", "2", "3" with the same list: the later ones no longer offer what an earlier one gets
    (all three got the same town, UST 2026-12-31). The town each gets is worked out in order, so the fields say which they are."""
    out, count = [], {}
    for f in fields:
        m = _NUMBERED_PLACE.fullmatch(norm(question_text(f)))
        if m and f.get("options"):
            key = (m.group(1), tuple(map(str, f["options"])))
            f = {**f, "_place_no": count.get(key, 0)}
            count[key] = count.get(key, 0) + 1
        out.append(f)
    return out


#: A state of the US by its name ("Denver / Colorado"); Georgia is a country too, and left out.
_US_STATE = re.compile(
    r"\b(Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|"
    r"Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New (?:Hampshire|Jersey|Mexico|York)|(?:North|South) (?:Carolina|Dakota)|"
    r"Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|Tennessee|Texas|Utah|Vermont|(?:West )?Virginia|Washington|Wisconsin|Wyoming)\b", re.I)
_NUMBERED_PLACE = re.compile(r"((?:preferred|desired) (?:work |job )?(?:location|city|place))s? ?(?:choice |option |preference )?(?:\d|one|two|three|first|second|third)")


def _based_in_answer(question: str, v: dict[str, Any], f: dict[str, Any] | None = None,
                     job: dict[str, Any] | None = None) -> tuple[Any, str] | None:  # noqa: ARG001
    """Yes, whatever the place: "Are you based out of Bengaluru?" is a screening
    filter, and the operator relocates for the job (operator's rule, 2026-12-03;
    it was answered from where the operator lives, so every other city got No).
    A list of places: the job's own place when listed, else the first place, never "No"
    (operator, 2026-12-10: the job in Bengaluru gets "Bengaluru", the next in Gurugram
    "Gurugram"; nothing saved from one job serves the next)."""
    options = [str(o) for o in (f or {}).get("options") or []]
    places = [o for o in options if not _NO_PLACE.search(norm(o))
              and norm(o) not in ("yes", "no", "select", "select an option", "")]
    if places and "yes" not in {norm(o) for o in options}:
        where = str((job or {}).get("location") or "")
        pick = next((o for o in places if _same_place(o, where)), None)
        if pick is None:
            abroad = [o for o in places if (said := countries_in(o)) and "india" not in said or not said and _US_STATE.search(o)]
            if abroad and "india" in countries_in(where) | _job_countries(job or {}):
                places = [o for o in places if o not in abroad]  # lives in India and the job is there: not in Denver
            if not places:
                none = next((o for o in options if _NO_PLACE.search(norm(o))), None)
                return (Answer(none, [none]), "fill") if none else None
            pick = places[0]
        return Answer(pick, [pick]), "fill"
    # Another country, on a job that isn't there ("Are you located in US?", HP in India), is a
    # statement of fact beside an Indian address, not a filter to relocate past (operator, 2026-12-26).
    asked = countries_in(question)
    if asked and "india" not in asked and not asked & countries_in(str((job or {}).get("location") or "")):
        return Answer("No", ["No", "N", "False"]), "fill"
    return Answer("Yes", ["Yes", "Y", "True"]), "fill"


_GRAD_YEARS = re.compile(r"graduat\w*|pass(ed)?[ -]?out|batch of|year of (passing|completion)|"
                         r"\b(19[89]\d|20[0-4]\d)( \w+)? batch(es)?\b", re.I)


def _graduation_years_answer(question: str, v: dict[str, Any]) -> tuple[Any, str] | None:
    years = {int(y) for y in re.findall(r"\b(19[89]\d|20[0-4]\d)\b", question)}
    if len(years) >= 1 and (m := re.search(r"\b(20[0-4]\d)\s*(?:-|–|to)\s*(20[0-4]\d)\b", question)):
        years |= set(range(int(m.group(1)), int(m.group(2)) + 1))
    ends = [e["end"][0] for e in v.get("_education") or [] if e.get("end")]
    if not years or not ends:
        return None
    grad = max(ends)
    return ("Yes" if grad in years else "No"), "fill"


_INSTITUTE = re.compile(r"\b(iits?|nits?|iisc|iiits?|iims?|bits|tier (1|i|one))\b")
_STUDIED = re.compile(r"\b(graduat\w*|post ?graduat\w*|degree|stud(y|ied)|alum\w*|college|institut\w*|programme|b ?tech|m ?tech|campus)\b")
_COURSE = re.compile(r"\b(certificat\w*|certified|course\w*|nptel)\b")
_HOLDS = re.compile(r"^(do|did|have|has|are) you\b.{0,40}\b(have|hold|holds|held|completed?|possess|obtain(ed)?|earned|got|pursued)\b")
_HIGHER = re.compile(r"\b(master s|masters|m ?tech|m ?sc|m ?s degree|mca|mba|ph ?d|doctorate|post ?graduat(e|ion))\b")
_BACHELOR = re.compile(r"\b(bachelor s?|bachelors|b ?tech|b ?e|b ?sc|bca|undergraduate|graduate degree|equivalent)\b")
_STUDY_WORD = r"(college|degree|education|university|graduation|b ?tech|bachelor s?|undergraduate|studies)"
_STUDY_START = re.compile(rf"\b{_STUDY_WORD}( \w+)? (start|from|joining|admission)( date| year)?$|\b(start|begin|began|joined|join)( \w+){{0,3}} {_STUDY_WORD}$")
_STUDY_END = re.compile(rf"\b{_STUDY_WORD}( \w+)? (end|completion)( date| year)?$|\b(finish|complete|end)( \w+){{0,2}} {_STUDY_WORD}$")
_YEARS_AGO = re.compile(r"(\d+)\D{1,4}(\d+) years? ago|(less|more) than (\d+) years? ago", re.I)


_IN_CLASS = re.compile(r"(regular|full ?time|on campus|in person)\b(?!.*\b(distance|part time)\b)")


def _education_answer(question: str, f: dict[str, Any], v: dict[str, Any], today: date | None = None) -> Any:
    """What the education entries say of a question no single box holds: an institute by name, a degree above the one held,
    when it began and ended, how long ago. None: not such a question. ``v`` empty: only whether it is one ("" then)."""
    n = norm(question)
    options = [str(o) for o in f.get("options") or []]
    yes_no = bool(_ASKS_YES_NO.match(n)) and (not options or {norm(o) for o in options} & {"yes", "no"})
    rows = [e for e in v.get("_education") or [] if e.get("end")]
    top = max(rows, key=lambda e: e["end"]) if rows else {}
    held = norm(f"{top.get('degree_full') or ''}")
    if yes_no and (m := _INSTITUTE.search(n)) and (_STUDIED.search(n) or _COURSE.search(n)):
        if not v:
            return ""
        if _COURSE.search(n):  # a certificate of theirs is no degree of theirs, nor the other way round
            certs = norm(" ".join(str(c) for c in v.get("_certificates") or []))
            return "Yes" if re.search(rf"\b{m.group(1).rstrip('s')}\b", certs) else "No"
        return "Yes" if top and re.search(rf"\b{re.escape(m.group(1))}\b", norm(top.get("institution") or "")) else "No"
    if yes_no and _HOLDS.search(n) and _HIGHER.search(n) and not _BACHELOR.search(n) and not re.search(r"\b(experience|data|years?)\b", n):
        return "" if not v else "Yes" if _HIGHER.search(held) else "No" if held else None
    if yes_no and _HOLDS.search(n) and re.search(r"\b(bachelor s?|bachelors) degree\b", n) and len(n.split()) <= 14:
        return "" if not v else "Yes" if re.search(r"\bb ?(tech|e|sc|a|com|ca|ba)\b|bachelor", held) else None
    if re.match(r"(when|what year|which year) did you graduate\b", n) and any(_YEARS_AGO.search(o) for o in options):
        if not v or not top:
            return "" if not v else None
        now, (year, month) = today or date.today(), top["end"]
        ago = (now.year - year) + (now.month - month) / 12
        for o in options:
            m = _YEARS_AGO.search(o.lower())
            if m and (m.group(1) and int(m.group(1)) <= ago < int(m.group(2)) or m.group(3) == "less" and ago < int(m.group(4))
                      or m.group(3) == "more" and ago >= int(m.group(4))):
                return Answer(o, [o])
        return None
    if {norm(o) for o in options} >= {"yes", "no"} and re.search(r"\b(is|was) (it|this|that) (your )?(the )?highest (level|degree|qualification|education)\b", n):
        return "" if not v else "No" if re.search(r"\b[2-9]$", norm(f.get("group") or "")) else "Yes" if rows else None  # the highest is the first one given
    if options and re.fullmatch(r"(mode|type) of (education|study|course|degree|attendance)|(education|study|course) mode|(regular|full time) or (distance|part time|correspondence)", n) \
            and any(_IN_CLASS.match(norm(o)) for o in options):
        return "" if not v else Answer("Regular", [o for o in options if _IN_CLASS.match(norm(o))]) if rows else None
    if not options and len(n.split()) <= 9 and "expected" not in n:
        for pattern, end in ((_STUDY_START, "start"), (_STUDY_END, "end")):
            if pattern.search(n):
                if not v or not top.get(end):
                    return "" if not v else None
                return str(top[end][0]) if "year" in n.split() else date_answer(date(*top[end], 1), f)
    return None


_SKILL_YES = re.compile(
    r"^(do|did|have|has|are|can) you (have |possess |got )?(any )?(hands on |prior |practical |working |strong |good |solid |"
    r"proven |relevant |professional |real world |production )*(experience|exposure|knowledge|expertise|proficiency|familiarity|"
    r"worked|work with|implemented|built|developed|designed|used|deployed|managed|handled|delivered|created|written|"
    r"familiar|proficient|skilled|comfortable|experienced|certified|knowledgeable)\b")
_SKILL_WORDS = re.compile(r"\b(experience|experienced|knowledge|proficiency|proficient|expertise|hands on|familiarity|exposure)\b")
_NOT_SKILL = re.compile(
    r"\b(sponsor\w*|visa|relocat\w*|criminal|convicted|felony|relative\w*|related to|disabilit\w*|veteran|military|armed forces|"
    r"notice period|serving (your |the )?notice|relieved|graduat\w*|degree|backlog\w*|bond|night shift|shift|travel|age|gender|"
    r"currently employed|worked (for|at|with) (us|this company)|previously (worked|employed)|employee of|"
    r"non compete|offer|interviewed|applied|in the past|ever (worked|been)|formerly|former|"
    r"worked (with|for|at) [a-z0-9 ]{1,40} before)\b")


def _up_to_eleven(f: dict[str, Any]) -> bool:
    """A list of months that ends at 11: what is left beside the years, wherever those are asked."""
    figures = [int(o) for o in map(str, real_options(f.get("options"))) if o.strip().isdigit()]
    return len(figures) >= 10 and max(figures) in (11, 12)


def _experience_unit(question: str) -> str:
    """"month" when the question wants the figure in months, "year" in years, "" unsaid."""
    if re.search(r"\(\s*months?\s*\)|\bin months\b|\bhow many months\b|\bmonths of\b|\bno\.? of months\b|\bnumber of months\b",
                 question, re.I):
        return "month"
    if re.search(r"\(\s*years?\s*\)|\bin years\b", question, re.I):
        return "year"
    return ""


_NUMERIC_ASK = re.compile(r"^\s*(in )?how (many|much|long)\b|\b(expected|current|desired)\s+(annual\s+)?(ctc|salary|compensation|package)\b"
                         r"|\bscale of\b|\bout of \d+|\brate (yourself|your)\b|\bnotice period\b.*\bdays\b", re.I)


def _own_address(v: dict[str, Any]) -> list[str]:
    """The places the applicant's own address names, the town's other names first: a list that lacks the town
    ("Kochi") may hold it as "Cochin", or the district it lies in."""
    town = str(v.get("city") or "").strip()
    alike = [n for names in _PLACE_ALIASES if norm(town) in names for n in names if n != norm(town)]
    parts = [x.strip() for x in re.split(r"[,\n]", str(v.get("address_line2") or "")) if re.fullmatch(r"[A-Za-z .'-]{3,40}", x.strip())]
    return [x for x in dict.fromkeys([town, *(a.title() for a in alike), *parts[::-1]]) if x]


def _computed(key: str, f: dict[str, Any], v: dict[str, Any], job: dict[str, Any],
              today: date) -> tuple[Any, str] | None:
    """(value, action) for answers worked out per form, or None when ``key`` isn't one."""
    question = question_text(f)
    if key == "phone_with_code":
        code, number = re.sub(r"\D", "", str(v.get("phone_country_code") or "")), re.sub(r"\D", "", str(v.get("phone") or ""))
        return (f"+{code}{number[-10:]}", "fill") if code and len(number) >= 10 else (None, "unknown")
    if key == "on_a_break_fact":
        return ("No", "fill") if any(w.get("current") for w in v.get("_work") or []) else (None, "unknown")
    if key == "experienced_fact":
        return Answer("Experienced", ["Experienced", "Experience"] if v.get("_work") else ["Fresher", "Freshers", "Fresh"]), "fill"
    if key == "district_fact":
        mine = _own_address(v)
        return (Answer(mine[0], mine), "fill") if mine else (None, "unknown")
    if key == "notice_period" and (_date_part(f) or f.get("type") == "date"):
        # "When are you available to start? Please account for any notice period": a date is asked
        # (Dow, 2026-12-24: "15 days" in its three boxes was taken as 12/15/2015).
        key = "start_date"
    if key == "notice_period" and not f.get("options") and v.get("notice_days") is not None and _NOTICE_AND_LESS.match(norm(question)):
        return f"{int(v['notice_days'])} days, and it is negotiable.", "fill"
    if key == "notice_period" and v.get("notice_period") is not None:
        return v["notice_period"], "fill"  # written out in the answers file
    if key == "today_fact":
        return date_answer(today, f), "fill"
    if key in ("notice_period", "start_date"):
        days = v.get("notice_days")
        if days is None:
            return None, "unknown"
        days = int(days)
        opts_n = {norm(str(o)) for o in f.get("options") or []} - {"", "select one", "select"}
        if opts_n == {"yes", "no"}:
            # "Is your notice period within 0-30 days?": the days against the limit it names.
            m = _NOTICE_LIMIT.search(norm(question))
            return ("Yes" if days <= int(m.group(1)) else "No", "fill") if m else (None, "unknown")
        if key == "start_date" and opts_n and re.search(r"\bnotice\b", norm(question)) and not any(re.search(r"\d{4}", o) for o in opts_n):
            key = "notice_period"  # "notice period, or earliest start date": offered as lengths of time
        if key == "notice_period":
            # The option that fits the notice (operator, 2026-12-10; "Immediate" was picked
            # whenever offered before): the exact days, the band holding them ("15 to 30 days",
            # "Less than 1 month"), the nearest step ("2 weeks" for 15 days), else the smallest
            # step above; "Immediate" only when no option fits.
            choose: list[Any] = [days, f"{days} days"]
            opts = [str(o) for o in f.get("options") or []]
            if opts:
                fit = _duration_option(opts, float(days)) or _bucket_up(opts, float(days) - 1)
                if fit:
                    choose.insert(0, fit)
            choose += ["Immediate", "Immediately", "Immediate joiner"]
            # "Notice Period (Days required to Join)" is a box for the number, though it is type=text: "0 days" was
            # refused as empty (athenahealth, 2026-12-25).
            in_days = not opts and re.search(r"\b(in days|days required|(number|no) of days|how many days|notice period days)\b", norm(question))
            # "... in number of weeks what how long of a notice is required" (MUFG, 2026-12-26: it got "15 days").
            if not opts and re.search(r"\b(in weeks|(number|no) of weeks|how many weeks(?! or months)|weeks required)\b", norm(question)):
                return Answer(str(round(days / 7)), choose), "fill"
            if (f.get("type") or "") == "number" or in_days:
                return Answer(str(days), choose), "fill"
            return Answer(f"{days} days", choose), "fill"
        return date_answer(today + timedelta(days=days), f), "fill"
    if key == "adverts_certificates":
        # The advert names none: "Not applicable" (operator, 2026-12-25). It names one, or was not read: asked.
        na = [o for o in f.get("options") or [] if norm(str(o)) in ("not applicable", "n a", "na")]
        if job.get("asks_certificates") is False and na:
            return Answer(str(na[0]), na), "fill"
        return None, "unknown"
    if key == "current_job_start":
        rows = v.get("_work") or []
        start = rows[0]["start"] if rows else None
        if start is None or (start[1] is None and _date_part(f) != "year"):
            return None, "unknown"
        # A profile knows the month: the 1st, where a day is asked.
        return date_answer(date(start[0], start[1] or 1, 1), f), "fill"
    if key in ("date_of_birth", "age", "adult"):
        born = _as_date(v.get("date_of_birth"))
        if born is None:
            return None, "unknown"
        if key == "date_of_birth":
            words = set(norm(f.get("label") or "").split())
            if "month" in words:
                return Answer(str(born.month), [born.strftime("%B"), born.strftime("%b"), f"{born.month:02d}", born.month]), "fill"
            if "day" in words:
                return Answer(str(born.day), [f"{born.day:02d}", born.day]), "fill"
            if "year" in words:
                return str(born.year), "fill"
            return date_text(born, f), "fill"
        age = age_on(born, today)
        if key == "adult":
            # "Are you younger than 18 years old?" (GE HealthCare, 2026-12-25) was answered Yes.
            # "Are you 18 or older? (If you are under 18, a permit is needed)" asks for 18 or older.
            asked = norm(_without_asides(question_text(f)))
            under = _UNDER_AGE.search(asked)
            if under and not re.match(r"are you\b", asked):
                return None, "unknown"      # "If you are under 18, can you ...?"
            return ("Yes" if (age >= 18) != bool(under) else "No"), "fill"
        said = _age_statement([str(o) for o in f.get("options") or []], age)
        return Answer(str(age), [said, age] if said else [age]), "fill"
    if key == "not_citizen_fact":
        if norm(str(v.get("citizenship") or "")) not in countries_in(question):
            return None, "unknown"
        return Answer("Not applicable", ["Not applicable", "N/A", "NA", "No"]), "fill"
    if key == "jobs_country_fact":
        # "Are you a citizen / resident of the country you are applying to?": true only when that is home.
        # The job's country unknown: not answered, a Yes would be a guess.
        kind = _of_the_jobs_country(f.get("label") or f.get("context") or "")
        home = norm(str(v.get("citizenship" if kind == "citizen" else "country") or ""))
        # The whole label: question_text() ends after 300 characters, in the middle of HPE's list of 31 countries.
        # With no country left to read, the job's own was taken: "Yes" to an export control question (2026-12-29).
        asked = f.get("label") or f.get("context") or ""
        named = _citizens_of(asked) if kind == "citizen" else set()
        there = named or _job_countries(job)
        if home and named:
            return ("Yes" if home in there else "No"), "fill"
        if not home or not there or (home in there and len(there) > 1):
            return None, "unknown"
        return ("Yes" if home in there else "No"), "fill"
    if key in ("work_authorization", "sponsorship", "permit_fact", "permit_needed"):
        home = norm(str(v.get("citizenship") or ""))
        if not home:
            return None, "unknown"
        # The countries the question names ("the United States or Canada": abroad when none of
        # them is home), else the job's.
        # One only in an example ("e.g. U.S. F-1, H-1B") is not where the job is: New Relic's in Bangalore got
        # "needs sponsorship: Yes" (2026-12-28, not sent).
        named = countries_in(_EXAMPLES.sub(" ", question)) or _job_countries(job) or countries_in(question)
        sure = bool(named) and (home not in named or len(named) == 1)
        abroad = sure and home not in named
        if key == "permit_needed":
            if abroad:
                return "Yes", "fill"
            return Answer("No", ["No", "Not Applicable", "N/A"]), ("fill" if sure else "review")
        if key == "permit_fact":
            if abroad:
                return "No", "fill"
            na = next(o for o in f.get("options") or [] if norm(str(o)) in ("not applicable", "n a", "na"))
            return Answer(str(na), [str(na)]), ("fill" if sure else "review")
        if key == "work_authorization":
            value = "No" if abroad else "Yes"
            # Asked as a list of grounds ("National of the country for which I am submitting the
            # application", "I hold a work visa"; Dow, 2026-12-24): at home, the citizen's own.
            opts = [str(o) for o in f.get("options") or []]
            own = [o for o in opts if re.search(r"\b(national|citizen)\b.*\b(the|this) country\b", norm(o))
                   and not _NEGATIVE.search(norm(o)) and not re.search(r"\b(need|require)\b", norm(o))]
            if sure and not abroad and len(own) == 1:
                return Answer("Yes", own), "fill"
            # Several kinds of Yes ("Yes, I hold a work visa" / "Yes, I am a citizen"): the citizen's, or
            # the one that needs nothing more; never the first.
            yes = [o for o in opts if re.match(r"yes\b", norm(o))]
            if value == "Yes" and len(yes) > 1:
                mine = [o for o in yes if re.search(r"\b(citizen|national)\b", norm(o)) and not _NEGATIVE.search(norm(o))]
                fits = [o for o in mine if re.search(rf"\b{re.escape(home)}", norm(o))] \
                    or [o for o in mine if not re.search(r"\b(citizen|national) of (?!the\b|this\b)", norm(o))] \
                    or [o for o in yes if re.search(r"\b(without|not|no)\b.*\b(sponsor\w*|visa|permit|restrict\w*)\b", norm(o))] \
                    or [o for o in yes if norm(o) == "yes"]
                return (Answer("Yes", fits), "fill" if sure else "review") if len(fits) == 1 else (None, "unknown")
        else:
            value = "Yes" if abroad and v.get("sponsorship_abroad", True) else "No"
            # "Indicate all countries for which you require sponsorship ... If this does not apply,
            # indicate not applicable (N/A)" (HPE, 2026-12-24): a list of countries, never "No".
            if value == "No" and not f.get("options") and re.search(r"\bindicate not applicable\b|\b(enter|write|indicate|put|type) n a\b",
                                                                        norm(f"{f.get('label') or ''} {f.get('context') or ''}")):  # the whole label: the question is cut at 300
                return "N/A", "fill"
            # "I will not need sponsorship for employment now or in the future" beside "Yes, J1", "Yes, H1-B": the No in words.
            none = [str(o) for o in f.get("options") or [] if re.search(r"\b(not|never|don t|no) (\w+ )?(need|require)\b.*\bsponsor", norm(str(o)))]
            if value == "No" and len(none) == 1 and not any(re.match(r"no\b", norm(str(o))) for o in f.get("options") or []):
                return Answer("No", none), ("fill" if sure else "review")
        # No country in the question or the job: home is assumed, and outlined.
        return value, ("fill" if sure else "review")
    if key == "can_do_job":
        return Answer("Yes", ["Yes"]), "fill"
    if key == "contract_staff":
        return Answer("No", ["No"]), "fill"
    if key == "visa_if_needed":
        home = str(v.get("citizenship") or "").strip()
        if not home or f.get("options") or (countries_in(question_text(f)) or _job_countries(job)) != {norm(home)}:
            return None, "unknown"
        return f"Not applicable (citizen of {home})", "fill"
    if key == "how_heard":
        # Always the company's own site, wherever the job was found (operator, 2026-12-28); the board only where no such choice is left.
        site = str(job.get("site") or "").lower()
        board = [name for k, name in _BOARDS.items() if k in site]
        prefs = [v["how_heard"]] if v.get("how_heard") else [_HEARD_DEFAULTS[0]]
        # The employer's own careers page by name, before the generic "Careers page", which
        # also sits inside other options ("College Careers Page / Event" on MongoDB's form, #290).
        for company in _company_names(str(job.get("company") or "")):
            prefs += [f"{company} careers page", f"{company} com careers", f"{company} careers website", f"{company} career site",
                      f"{company} careers", f"{company} website"]
        # Its own site by address ("wellsfargojobs.com", 2026-12-31): no board's address holds the company's name.
        own = [re.sub(r"[^a-z0-9]", "", c.lower()) for c in _company_names(str(job.get("company") or ""))]
        prefs += [o for o in map(str, f.get("options") or []) if (d := re.match(r"\W*(?:https?://)?(?:[\w-]+\.)*([\w-]+)\.(?:com|in|org|net|io|ai|co|jobs|careers)\b", o, re.I))
                  and any(len(c) > 2 and d.group(1).lower().replace("-", "").startswith(c) for c in own)]
        # The careers-page kinds, then Workday's "Other > Not Listed" (Accenture's tree has no careers
        # page), before the loose words: a bare "Website" matched Accenture's "Ad on Website".
        loose = ("Website", "Online", "Internet")
        prefs += [h for h in _HEARD_DEFAULTS if h not in prefs and h not in loose and h != "Other"]
        prefs += [h for h in (*board, "Not Listed", "Other", "Others", *loose, "LinkedIn") if h not in prefs]
        return Answer(prefs[0], prefs), "fill"
    if key == "phone_country_code" and v.get("phone_country_code"):
        code, country = str(v["phone_country_code"]), str(v.get("country") or "")
        alts = [f"{country} ({code})", f"{country} {code}", country, code.lstrip("+")] if country else [code.lstrip("+")]
        return Answer(code, [code] + alts), "fill"
    if key == "phone_device_type":
        return Answer("Mobile", _DEVICE), "fill"
    if key == "has_work_experience":
        return ("Yes" if v.get("_work") else "No"), "fill"
    if key == "attended_university":
        degrees = [e for e in v.get("_education") or [] if re.search(r"\b(b|m)\.? ?(tech|e|sc|a|com|ca|ba)\b|bachelor|master|phd|degree",
                                                                       e.get("degree_full") or "", re.I)]
        return ("Yes" if degrees else None), ("fill" if degrees else "unknown")
    if key == "meet_requirement":
        # Only requirements the operator answered in general: work mode, relocation, shifts, travel.
        around = norm(f.get("context") or "")
        if re.search(r"\b(hybrid|onsite|on site|remote|office|working arrangement|work arrangement|work mode)\b", around):
            return "Yes", "fill"
        if re.search(r"\b(relocat\w*|shifts?|travel\w*)\b", around) and v.get("willing_to_relocate"):
            return "Yes", "review"
        return None, "unknown"
    if key == "pay_basis":
        pick = _pay_basis(f)
        return (Answer(pick, [pick]), "fill") if pick else (None, "unknown")
    if key == "salary_currency":
        cur = str(v.get("salary_currency") or "INR")
        names = {"INR": ["INR", "Indian Rupee", "INR - Indian Rupee", "Indian Rupee (INR)", "Rupee", "Rupees", "₹"]}
        return Answer(cur, names.get(cur.upper(), [cur])), "fill"
    if key == "ctc_within":
        nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:lpa|lakhs?|lacs?|l)\b", question, re.I)]
        exp = v.get("_expected_lpa")
        if not nums or exp is None:
            return None, "unknown"
        top = max(nums)
        return ("Yes" if float(exp) <= top else "No"), "fill"
    if key == "marketing_opt_out":
        pick = _opt_out(f)
        return (Answer(pick, [pick]), "fill") if pick else (None, "unknown")
    if key == "consent_box":
        # Tick the consent option(s): a box about the privacy notice / terms is always agreed to.
        opts = [str(o) for o in f.get("options") or []]
        picks = [o for o in opts if _CONSENT_OPTION.search(o) and not re.search(r"\b(not|don.t|do not|disagree|decline)\b", o, re.I)]
        if (f.get("type") or "") == "checkbox_group":
            return (Answer(picks, picks), "fill") if picks else (None, "unknown")
        if (f.get("type") or "") in ("select", "combobox", "radio", "button"):
            if not opts:  # a list not read: the usual agreeing answers, tried in this order
                ack = ["Yes", "I acknowledge", "Acknowledge", "Acknowledged", "I agree", "Agree", "I understand",
                       "I accept", "Accept", "Confirm", "I confirm"]
                return Answer("Yes", ack), "fill"
            return (Answer(picks[0], picks), "fill") if picks else (None, "unknown")
        return True, "fill"
    if key == "fits_expectations":
        return Answer("Yes", ["Yes", "Y", "True"]), "fill"
    if key == "was_referred":
        return Answer("No", ["No", "N", "False"]), "fill"  # the bot applies directly: no referral
    if key == "referrer_name":
        # Not referred (the operator applies alone): the question's own "N/A" form.
        m = _SAYS_NA.search(question)
        return (_na_form(m.group("val")) if m else "N/A"), "fill"
    if key == "preferred_place":
        from src.autofill.reading import own_facts

        liked = (own_facts().get("preferred_location") or {}).get("value") or []
        liked = [str(c) for c in (liked if isinstance(liked, list) else [liked])]
        got = preferred_place(f, job, liked)
        for _ in range(int(f.get("_place_no") or 0)):  # the second and third choice: what is left after the first
            taken = {norm(str(x)) for x in ([got[0].text, *got[0].choose] if got and isinstance(got[0], Answer) else [got[0]] if got else [])}
            f = {**f, "options": [o for o in f["options"] if norm(str(o)) not in taken]}
            got = preferred_place(f, job, liked) if any(not _PLACEHOLDER_OPTION.match(str(o)) for o in f["options"]) else None
        return got or (None, "unknown")
    if key == "based_in_place":
        return _based_in_answer(question, v, f, job) or (None, "unknown")
    if key == "education_fact":
        said = _education_answer(question, f, v)
        return (said, "fill") if said not in (None, "") else (None, "unknown")
    if key == "applied_role":
        role = str((job or {}).get("role") or "").strip()
        return (role, "fill") if role else (None, "unknown")
    if key == "graduation_year_in":
        return _graduation_years_answer(question, v) or (None, "unknown")
    if key == "skill_experience":
        return Answer("Yes", ["Yes", "Y", "True"]), "fill"
    if key == "employed_here":
        return Answer("No", ["No", "N", "False"]), "fill"
    if key == "employed_there":
        return Answer("Yes", ["Yes", "Y", "True"]), "fill"
    if key == "employed_here_followup":
        opts = [str(o) for o in f.get("options") or []]
        none = [o for o in opts if re.match(r"\s*(none|no\b|not applicable|n/?a\b|never|i have not|i haven.t|does not apply)", o, re.I)]
        if none:
            return Answer(none[0], [none[0]]), "fill"
        if not f.get("required"):
            return None, "skip"
        # Required: a typed box says it doesn't apply; a list with no "none" option is asked.
        return (Answer("N/A", ["N/A"]), "fill") if not opts and (f.get("type") or "text") in ("text", "textarea", "") \
            else (None, "unknown")
    if key == "self_rating":
        # Always one below the top (the operator's rule): 9 of 1-10, 4 of 1-5, Advanced of
        # Beginner-Expert. Options that are a scale say where the top is; else the question does.
        if f.get("options"):
            pick = scale_pick([str(o) for o in f["options"]])
            return (Answer(pick, [pick]), "fill") if pick else (None, "unknown")
        m = re.search(r"(\d+)\s*(?:-|–|—|to)\s*(\d+)", question) or re.search(r"out of\s*(\d+)", question)
        top = int(m.group(m.lastindex)) if m else 10
        low = int(m.group(1)) if m and m.lastindex == 2 else 1
        n = max(low, top - 1)
        return Answer(str(n), [n]), "fill"
    if key == "years_experience" and v.get("years_experience") is not None:
        # Whole years, rounded up, from whatever source (the operator's call: 2, never 1.5).
        years = float(max(2, math.ceil(float(v["years_experience"]))))  # never below 2 (the operator's call)
        # "(Only Whole Numbers Allowed)": no decimals -- rounded UP (1.5 -> 2; the operator's call).
        if re.search(r"whole number|integer|no decimal|without decimal|digits only", question, re.I) \
                or (f.get("type") or "") == "number" and re.search(r"\bwhole\b", f.get("placeholder") or "", re.I):
            whole = math.ceil(years)
            return Answer(str(whole), [whole]), "fill"
        unit = _experience_unit(question)
        if unit == "month":
            # Beside a Years box ("Total experience (Years)" / "(Months)") it is the remainder:
            # 0 with whole years. Asked alone ("how many months of experience ..."), all of it: 24.
            months = round((years - int(years)) * 12) if f.get("_years_box") or _up_to_eleven(f) else int(years) * 12
            return Answer(str(months), [months, f"{months} months"]), "fill"
        whole = int(years)
        return Answer(str(whole), [whole, f"{whole} years", f"{whole} year"]), "fill"
    if key == "prefix":
        if not v.get("prefix"):
            return None, "unknown"
        pre = str(v["prefix"])
        return Answer(pre, list(dict.fromkeys([pre, pre.rstrip("."), pre.rstrip(".") + "."]))), "fill"
    if key == "degree" and v.get("degree"):
        return degree_answer(str(v["degree"]), str(v.get("degree_full") or "")), "fill"
    if key == "field_of_study" and v.get("field_of_study"):
        return _study_answer(str(v["field_of_study"])), "fill"
    if key == "university" and v.get("university"):
        # A school list is searched by name: the plain name, its short form, the name as written,
        # then a list's own "Other" (Accenture's Workday knew no "... (UTES), Nagpur", 2026-12-18).
        return school_answer(str(v["university"])), "fill"
    if key == "willing_to_relocate" and norm(str(v.get(key) or "")) == "yes":
        return Answer("Yes, I'm open to relocating.", ["Yes"]), "fill"
    return None


def _value_for(key: str, f: dict[str, Any], facts: Facts, job: dict[str, Any],
               form_has_code: bool, today: date | None = None) -> tuple[Any, str]:
    """(value, action) for a matched key; value None means unknown."""
    v = facts.values
    label = question_text(f)
    ftype = f.get("type") or ""
    if key == "graduation_year" and ftype in ("", "text", "date") and v.get("graduation_month"):
        # "Graduation Date (mm/yyyy)": the year alone is turned down there (Cornerstone, 2027-01-01).
        shape = re.search(r"\b(mm\s*[/.-]\s*yyyy|yyyy\s*[/.-]\s*mm)\b(?!\s*[/.-]\s*d)", f"{f.get('label') or ''} {f.get('placeholder') or ''}", re.I)
        if shape and not re.search(r"\bdd?\s*[/.-]\s*$", f"{f.get('label') or ''} {f.get('placeholder') or ''}"[:shape.start()], re.I):
            month, year = v["graduation_month"].split("/")
            return re.sub("yyyy", year, re.sub("mm", month, shape[1].lower())), "fill"
    if key == "education_type_fact":
        # A degree from a university: "University" if offered, else "College" (Wipro: College, ITI,
        # Institute, Polytechnic, ...); never a diploma school.
        opts = [str(o) for o in f.get("options") or []]
        pick = next((o for w in ("university", "college", "graduation", "degree") for o in opts if norm(o) == w), None)
        if pick or not opts:
            return (pick or "College"), "fill"
        return None, "unknown"
    if key == "salutation_fact":
        # Mr. / Ms. from the operator's gender (the gender fact's own source).
        entry = next((a for a in facts.answers if a.get("key") == "gender"), None)
        g = norm(str(v.get("gender") or (entry or {}).get("answer") or ""))
        want = {"male": "mr", "man": "mr", "m": "mr", "female": "ms", "woman": "ms", "f": "ms"}.get(g)
        pick = next((o for o in f.get("options") or [] if want and norm(str(o)) == want), None)
        return (str(pick), "fill") if pick else (None, "unknown")
    if key == "nationality_fact":
        # The citizenship fact: a list of countries has it ("India"), a list of nationalities its
        # people ("Indian": the option starting with the country's name).
        home = str(v.get("citizenship") or "").strip()
        if not home:
            return None, "unknown"
        opts = [str(o) for o in f.get("options") or [] if str(o).strip()]
        pick = next((o for o in opts if norm(o) == norm(home)), None) or \
            next((o for o in opts if norm(o).startswith(norm(home)) and len(norm(o)) - len(norm(home)) <= 3), None)
        if opts and pick is None:
            return None, "unknown"
        return Answer(pick or home, [x for x in (pick, home) if x]), "fill"
    if key == "citizen_status_fact":
        home = str(v.get("citizenship") or "").strip()
        said = f"Citizen ({home})"
        opts = [str(o) for o in f.get("options") or [] if not _PLACEHOLDER_OPTION.match(str(o))]
        pick = next((o for o in opts if norm(o) == norm(said)), None) or next((o for o in opts if norm(o) == norm(home)), None)   # never "Non Citizen (India)"
        if pick is None and _job_countries(job) == {norm(home)}:  # "Citizen" / "Non-citizen" of where the job is
            pick = next((o for o in opts if norm(o) == "citizen"), None)
        if not home or (opts and pick is None):
            return None, "unknown"
        return Answer(pick or said, [pick or said]), "fill"
    if key == "gender_fact":
        # Male, from any list ("Male", "Man", "M"), never "Female": whole words. A dropdown that
        # leaves the picked option out of its list still gets "Male" to type and match.
        # The operator's own gender: the answers file's `gender` entry (or a `gender:` override).
        entry = next((a for a in facts.answers if a.get("key") == "gender"), None)
        g = v.get("gender") or (entry or {}).get("answer")
        if not g:
            return None, "unknown"
        # The operator's own answer fills; one only learned from a submitted form is checked first.
        act = "fill" if v.get("gender") or (entry or {}).get("trusted", True) or (entry or {}).get("asked") else "review"
        g = str(g)
        mine = r"\b(male|man|men|he him|masculine|mr)\b" if norm(g) in ("male", "man", "m") else \
            r"\b(female|woman|women|she her|feminine|ms|mrs)\b" if norm(g) in ("female", "woman", "f") else re.escape(norm(g))
        other = r"\b(female|woman|women|she her)\b" if norm(g) in ("male", "man", "m") else \
            r"\b(male|man|men|he him)\b" if norm(g) in ("female", "woman", "f") else r"$^"
        short = {"male": ("male", "man", "m", "mr"), "female": ("female", "woman", "f", "ms")}.get(norm(g), (norm(g),))
        opts = [str(o) for o in f.get("options") or [] if str(o).strip()]
        pick = next((o for o in opts if norm(o) in short), None) \
            or next((o for o in opts if re.search(mine, norm(o)) and not re.search(other, norm(o))), None)
        if opts and pick is None:
            if any(re.search(other, norm(o)) for o in opts):
                # Female listed, Male not: a dropdown that shows its picked option outside its list
                # (the ~10 gender questions re-asked on 2026-12-10). Already filled: left as it is.
                return None, "skip"
            return None, "unknown"  # no option names a man at all: asked, never skipped silently
        return Answer(pick or g, [x for x in (pick, g, *short) if x]), act
    worked = _computed(key, f, v, job, today or date.today())
    if worked is not None:
        return worked
    # "Current Location?" in a box that takes only digits (LinkedIn: "numeric" in its id):
    # the PIN code is the location a number can say.
    if key in ("location", "city") and digits_only(f):
        return (str(v["postal_code"]), "fill") if v.get("postal_code") else (None, "unknown")
    if key == "phone":
        if "phone" not in v:
            return None, "unknown"
        first = str(v["phone"] if form_has_code else v.get("phone_full", v["phone"]))
        # A numbers-only box rejects "+91-..." : the same number as digits, national then full.
        digits = re.sub(r"\D", "", str(v.get("phone_full") or v["phone"]))
        national = re.sub(r"\D", "", str(v["phone"]))[-10:]
        forms = [first, national, digits, "+" + digits]
        return Answer(first, [f for i, f in enumerate(forms) if f and f not in forms[:i]]), "fill"
    if key in ("current_ctc", "expected_ctc", "ctc_both"):
        # The salary is the same for every company (operator, 2026-12-10): the answers file's
        # current and expected amounts (expected: the middle of a range the company states).
        # Filled, never asked as a doubt.
        if key in v:  # an operator override wins
            return v[key], "fill"
        cur = facts.salary.current
        # A range the question itself states ("Our budget is 8-12 LPA") beats the advert's.
        lo, hi = ctc_range(label) or (job.get("salary_min_lpa"), job.get("salary_max_lpa"))
        exp = facts.salary.expected(lo, hi)
        if key == "ctc_both":
            # One number can't hold both (LinkedIn's digits-only boxes): ask, never put one of them.
            if ftype == "number" or cur is None or exp is None or _OTHER_CURRENCY.search(label):
                return None, "unknown"
            return f"Current CTC: {_num(cur)} LPA; Expected CTC: {_num(exp)} LPA", "fill"
        lpa = cur if key == "current_ctc" else exp
        if lpa is None:
            return None, "unknown"
        if _IN_THOUSANDS.search(label) and not _OTHER_CURRENCY.search(label) and not f.get("options"):
            whole = round(lpa * 100)
            return _num(whole % 100 if f.get("_lakhs_box") else whole), "fill"
        if ftype in _CHOICE_TYPES:
            options = [str(o) for o in f.get("options") or []]
            if not options:
                return lpa, "fill"
            shown = " ".join([label, *options])
            if _OTHER_CURRENCY.search(shown) and not _RUPEES.search(shown):
                return None, "unknown"  # dollar bands were read as lakhs: converted by known_facts, or asked
            pick = salary_option(options, lpa, "current" if key == "current_ctc" else "expected")
            return (pick, "fill") if pick is not None else (None, "unknown")
        text, _why = salary_text(lpa, label, ftype, str(f.get("placeholder") or ""))
        if key == "expected_ctc" and facts.salary.usd_times != 1 and _why.endswith("USD, as the label asks"):
            text, _why = salary_text(lpa * facts.salary.usd_times, label, ftype)
        if not text:
            return None, "unknown"
        # The same figure in the other forms forms ask for; a form that rejects the first
        # ("Invalid input") gets the next (jab.user.js __jabNextForm).
        # Not for another currency: rupee figures there would be false.
        forms = [text] if _OTHER_CURRENCY.search(label) else [text, str(round(lpa * 100000)), _num(lpa), f"{_num(lpa)} LPA"]
        return Answer(text, [f for i, f in enumerate(forms) if f not in forms[:i]]), "fill"
    if key == "resume":
        return True, "resume"
    if key == "cover_letter":
        return None, "unknown" if f.get("required") else "skip"
    if key == "ats_helper":
        return None, "skip"
    if key not in v:
        return None, "unknown"
    return v[key], "fill"


def _number(value: Any) -> str | None:
    m = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return m.group() if m else None


#: A dropdown that showed this many options may hold more than it drew (it draws more on scrolling).
_PARTIAL_LIST = 100
#: The operator's own country's three-letter code, for code lists written "IND (+91)".
_ISO3 = {"india": "IND", "united states": "USA", "united kingdom": "GBR", "united arab emirates": "ARE",
         "singapore": "SGP", "canada": "CAN", "australia": "AUS", "germany": "DEU"}


def _typed_answer(key: str | None, wanted: list[Any], options: list[str], facts: Facts) -> str | None:
    """What to type into a long list's search when the answer is past what it drew."""
    if key == "phone_country_code":
        code = str(facts.values.get("phone_country_code") or "").strip()
        iso = _ISO3.get(norm(str(facts.values.get("country") or "")))
        if code and iso and any(re.fullmatch(r"[A-Z]{3} \(\+\d+\)", o.strip()) for o in options):
            return f"{iso} ({code})"
        return code or None
    if key in ("country", "nationality_fact", "state"):
        first = next((str(w) for w in wanted if w and isinstance(w, str)), None)
        return first
    return None


_TONGUES = ("spanish", "french", "german", "portuguese", "italian", "dutch", "arabic", "mandarin", "chinese", "japanese",
            "korean", "russian", "polish", "turkish", "hebrew", "swedish", "tagalog", "vietnamese", "thai", "indonesian")


def _closest_words(wanted: list[Any], options: list[str], question: str, facts: Facts) -> tuple[list[Any], list[str]]:
    """The answers and options with those left out that share a word and say something else: "Fluent" took
    "fluent in both Spanish and English" (Globalli), "Asian" took "East Asian (Chinese / Japanese ...)" (Smartsheet)."""
    known = norm(" ".join([question, str(facts.values.get("languages") or ""), *map(str, wanted)]))
    left = [o for o in options if not any(re.search(rf"\b{t}\b", norm(o)) and t not in known for t in _TONGUES)] \
        if re.search(r"\b(languages?|english|fluen\w*)\b", norm(question)) else options
    options = left or options
    if any(norm(str(w)) == "asian" for w in wanted) and not any(norm(o) == "asian" for o in options):
        south = [o for o in options if re.search(r"\bsouth asian\b|\bindian\b(?! (or alaska|ocean))", norm(o)) and "american indian" not in norm(o)]
        wanted = [*south, *wanted]
        options = [o for o in options if not re.match(r"(east|south ?east|central|west) asian\b", norm(o))] or options
    return wanted, options


_OTHER_SUBJECT = re.compile(r"\b(bachelors?|masters?|associates?|doctor(ate)?)( s)?( degree)? (of|in) (?!.*\b(technology|engineering|computer|computing|information|science)\b)\w+")


#: Words too loose to name a source: each sits in the name of a board or event that was never used.
_LOOSE_SOURCE = re.compile(r"others?|online|internet|website|web|(job|online job|internet job) (board|site|portal)s?|not listed")
_PLAIN_SOURCE = re.compile(r"(others?|online|internet|web|website|not listed)( (sources?|website|web|site|search|not listed|not specified|unspecified|"
                           r"please (specify|explain|describe)|specify|methods?|channels?|means|ways?|reason|option|or))*"
                           r"|(other |online |internet |external )?(job|career) (board|site|portal|search|website)s?( (or )?(other|(job|career) (board|site|portal)s?))*|.*\bother (online )?job (board|site|portal)s?")


def _true_source(options: list[str], wanted: list[Any]) -> str | None:
    """"How did you hear about us?" from a list. A loose word is taken only for an option that says no
    more than it does: "Internet" had picked "Internet Job Board - CareerBuilder" (Ecolab, sent
    2026-12-25), as "Other" would pick "Other Advertisement"."""
    for w in wanted:
        if _LOOSE_SOURCE.fullmatch(norm(str(w))):
            exact = [o for o in options if norm(o) == norm(str(w))]
            head = norm(str(w)).split()[0]
            hit = (exact or [o for o in options if head in norm(o).split() and _PLAIN_SOURCE.fullmatch(norm(o))] or [None])[0]
        else:
            hit = pick_option(options, [w])
        if hit:
            return hit
    return None


_BACHELOR = re.compile(r"bachelor|under ?grad|\bb ?(tech|eng?|e)\b|engineering graduate")


def _own_degree(wanted: list[Any], options: list[str]) -> tuple[list[Any], list[str]]:
    """A plain "Bachelor" is never a degree in another subject: a B.Tech was sent as "Bachelor of Music"
    (Vanguard, 2026-12-25). With no plain one listed, the nearest true kind, then "Other"."""
    options = [o for o in options if not _OTHER_SUBJECT.search(norm(o))]
    if any(re.search(r"\bbachelor|\bb ?tech\b", norm(str(w))) for w in wanted):
        plain = [w for w in wanted if norm(str(w)) in ("bachelor", "bachelors", "bachelor s", "undergraduate")]
        named = [w for w in wanted if w not in plain]
        # India's words for it: "Graduation" beside "Post Graduation" (KPMG, 2026-12-26: "Others" was picked).
        if not any("bachelor" in norm(o) for o in options):
            named = [*named, *[o for o in options if norm(o) in ("graduation", "graduate", "under graduation", "ug")]]
        else:  # one word of the degree's name is not the degree: "Specialization", then "Technology", were
            # picked beside "Bachelor's" (Cummins, 2026-12-26); a bare "Graduate" there is the one after it.
            options = [o for o in options if _BACHELOR.search(norm(o))]
        plain_listed = [o for o in options if "bachelor" in norm(o) and not re.search(r"\bbachelors?( s)?( degree)? (of|in)\b", norm(o))]
        wanted = [*named, *plain_listed[:1], *[o for o in options if re.search(r"\bbachelors?( s)?( degree)? (of|in) (computer |information )?science\b", norm(o))][:1], *plain, *[o for o in options if norm(o) in ("other", "others", "other not listed", "not listed")][:1]]
    return wanted, options


def _shape(decision: dict[str, Any], f: dict[str, Any], value: Any, action: str, key: str | None,
           facts: Facts) -> bool:
    """Put ``value`` into ``decision`` as this field takes it. False: it doesn't fit."""
    ftype = f.get("type") or ""
    ans = value if isinstance(value, Answer) else Answer(value)
    options = [str(o) for o in f.get("options") or []]
    if ftype in _CHOICE_TYPES and options:
        text = ans.text if isinstance(ans.text, list) else [ans.text]
        wanted = list(ans.choose) + [t for t in text if t not in ans.choose]
        if key == "phone_country_code":
            wanted = [facts.values.get("phone_country_code"), facts.values.get("country")]
            digits = re.sub(r"\D", "", str(wanted[0] or ""))
            # Taleo writes "+ 91", between "+ 90" and "+ 92" (Dassault, 2026-12-31).
            if digits and (bare := next((o for o in options if re.fullmatch(r"\W*\d[\d\W]*", o) and re.sub(r"\D", "", o) == digits), None)):
                wanted.insert(0, bare)
        if ftype in ("checkbox_group", "multiselect") and (isinstance(ans.text, list) or ans.choose):
            picks: list[str] = []
            for w in wanted:
                hit = pick_option(options, [w])
                if hit and hit not in picks:
                    picks.append(hit)
            if not picks:
                decision.update(action="unknown", reason="no answer is among the options")
                return False
            decision.update(action=action, value=picks)
            return True
        # A notice / start answer against ranges: by its days, never by its digits (a learned "15"
        # took "More than 2 months after offer acceptance" from Micron's list, 2026-12-18).
        if key in ("notice_period", "start_date"):
            for t in text:
                days = _as_days(str(t))
                if days is None and re.fullmatch(r"\s*\d+(\.\d+)?\s*", str(t)):
                    days = float(str(t))
                fit = None
                if days is not None:
                    fit = _duration_option(options, days) or _bare_days_option(options, days)
                if fit:
                    wanted = [fit] + wanted
                    break
        wanted, options = _closest_words(wanted, options, decision.get("question") or "", facts)
        if key == "degree":
            wanted, options = _own_degree(wanted, options)
        if key == "field_of_study" and wanted:  # a list's own spelling of it (Cummins: "Computer Sciences")
            wanted = [*wanted, *(f"{wanted[-1]}{more}" for more in ("s", " and Engineering", " & Engineering"))]
        pick = _true_source(options, wanted) if key == "how_heard" else pick_option(options, wanted)
        if pick is None and key == "years_experience" and {norm(o) for o in options} <= {"yes", "no"}:
            # "How many years of X?" offered only Yes / No (Graphient): the form means "any
            # experience of X?", and the years rule never answers under 2, so Yes (#290).
            pick = pick_option(options, ["Yes"])
        if pick is None and key == "city":
            held = {norm(o): o for o in reversed(options)}
            pick = next((held[norm(x)] for x in _own_address(facts.values) if norm(x) in held), None)
        if pick is None and key in ("location", "city", "current_location") and len(options) <= 12:
            # A list of the company's places that doesn't hold the operator's city ("San Francisco
            # Bay area / New York City area / Remote", Miter): the operator works from India, so Remote.
            pick = next((o for o in options if re.search(r"\bremote\b", norm(o)) and not _NEGATIVE.search(norm(o))), None)
        if pick is None and key in ("location", "city", "current_location") and _WORK_LOCATION.match(norm(decision.get("question") or "")):
            pick = next((o for o in options if norm(o) in ("other", "others", "not listed")), None)
        if pick is None and ftype == "combobox" and len(options) >= _PARTIAL_LIST:
            # A long list drawn in part (Wipro's countries stop before India at 100): the answer
            # is typed into its search and the suggestion it shows is picked (2026-12-16).
            pick = _typed_answer(key, wanted, options, facts)
        if pick is None:
            decision.update(action="unknown", reason="the answer is not among the options")
            return False
        decision.update(action=action, value=pick)
        return True
    if ftype == "checkbox":
        # A lone checkbox (consent, "I agree") is ticked only on an explicit yes.
        # The answer or any of its choices: "Yes, I'm open to relocating." chooses "Yes".
        yes = any(x is True or norm(str(x)) in ("yes", "true", "i agree", "agree") for x in [ans.text, *ans.choose])
        decision.update(action=action, value=bool(yes))
        return True
    if ftype == "file":
        decision["action"] = "unknown"
        return False
    if ans.only_if_required and not f.get("required"):
        decision["action"] = "skip"
        return True
    v = ans.text
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    v = str(v)
    if _date_part(f) and not re.fullmatch(r"\d{1,4}", v.strip()):
        # Typed into one box of a split date, any other text leaves its digits there: a wrong date.
        decision.update(action="unknown", reason="the answer is not a part of a date")
        return False
    if ftype == "number":
        # "+91 90000 00000" in a box for digits is the whole number, not the "91" it begins with (2027-01-01).
        v = re.sub(r"\D", "", v)[-10:] or None if key == "phone" else _number(v)
        if v is None:
            decision.update(action="unknown", reason="the answer is not a number")
            return False
    decision.update(action=action, value=v)
    if ans.choose and ftype in ("combobox", "prompt", "text", "search", ""):
        # A dropdown whose options load only when opened: the page tries these in order.
        alts = [str(x) for x in ans.choose if str(x) != v]
        if alts:
            decision["alts"] = alts
    # A type-ahead location box finds "Pune" where it may not find the
    # whole "Pune, Maharashtra, India"; the userscript searches with this.
    if key == "location" and facts.values.get("city"):
        decision["search"] = str(facts.values["city"])
    return True


def _named_company(question: str, names: Any) -> bool:
    """The question names the hiring company (masked to "company" more times than the word occurs)."""
    return norm(mask_company(question, names)).split().count("company") > norm(question).split().count("company")


#: Places under sanctions or embargo: a legal declaration, never "I'm based there, yes".
_SANCTIONED = re.compile(r"\b(sanction(s|ed)?|embargo(es|ed)?|restricted countr(y|ies)|north korea|crimea|donetsk|luhansk|cuba|iran|syria)\b")

#: Asked by the company itself: is or was the applicant its employee ("company" is its name, masked).
_EMPLOYED_HERE = re.compile(
    r"^(are|have|were|do|did) you (currently |ever |previously |presently |now |already )?(been )?"
    r"(employed|working|work|worked|an employee|a current employee|a former employee|an ex employee|a former|an ex)"
    r"( (earlier|before|previously))?( (at|for|with|by|in|of))? (the )?company\b(?!.*\bcompetitors?\b)")


#: Both tenses in one: "Are you currently or have you previously been directly employed, accepted an
#: offer, or contracted with Intel or an Intel subsidiary?" (Intel's Workday, 2026-12-24).
_EMPLOYED_HERE_EITHER = re.compile(
    r"^(are|have|were|do) you (currently |presently |now |ever |previously |been )*or (have|were|are|did) you (ever |previously |formerly |currently |now )*"
    r"(been )?(directly )?(employed|worked|work|contracted|an employee)\b"
    r"(?!.*\b(competitors?|customers?|clients?|vendors?|partners?|auditors?|government)\b)[\w ]{0,60}? ?\b(at|for|with|by|of) (the )?company\b")

#: Employment at a company named outright ("employed by Concentrix or a subsidiary?" on a job listed as
#: "CNX", 2026-12-24). The name as written: its capital tells it from "a competitor" or "any agency".
_EMPLOYED_BY_NAMED = re.compile(
    r"^\W*(?:[Aa]re|[Hh]ave|[Ww]ere) you (?:(?:currently|presently|now|ever|previously|formerly|been|or|are|have|were|you|directly),? ?)*"
    r"employed (?:by|at|with) (?:the )?([A-Z][\w&.'-]+)")


#: Asked about today only ("Are you currently employed by ...?"), nothing about the past.
_PAST_TOO = re.compile(r"\b(ever|previous\w*|former\w*|before|past|have you|were you|did you|been|ex)\b")
#: Someone else's employer, or another company measured against the one named ("a competitor of Acme").
_OTHER_PARTY = re.compile(r"\b(competitors?|customers?|clients?|vendors?|suppliers?|partners?|auditors?|relatives?|family|spouse)\b", re.I)


def _employer_named(text: str, facts: Any) -> tuple[bool, bool] | None:
    """(surely, is it the current one) for the profile's employer that ``text`` names, else None. Not
    surely: only the start of the name is there, or more follows it ("Acme" / "Acme Analytics")."""
    rows = facts.values.get("_employers")
    if rows is None:
        rows = [{"company": w.get("company"), "current": w.get("current")} for w in facts.values.get("_work") or []]
    rows = [*rows]
    now = str(facts.values.get("current_company") or "")
    if now and not any(norm(str(r["company"])) == norm(now) for r in rows):
        rows.append({"company": now, "current": True})
    maybe = None
    for r in rows:
        names = [n for n in _company_names(str(r.get("company") or "")) if norm(n)]
        for name in names:
            words = r"\W+".join(re.escape(w) for w in re.findall(r"\w+", name))
            for m in re.finditer(rf"(?<!\w){words}(?!\w)", text or "", re.I):
                if not m.group(0)[:1].isupper() and not m.group(0)[:1].isdigit():
                    continue  # "target" the word, not Target the company
                after = re.match(r"[ \t]+([A-Z][\w&.-]*)", text[m.end():])
                if after is None or _LEGAL.fullmatch(" " + after.group(1)):
                    return True, bool(r.get("current"))
                maybe = maybe or (False, bool(r.get("current")))
        first = re.match(r"\w+", names[-1]) if names else None
        if first and len(first.group(0)) >= 3 and re.search(rf"(?<!\w){re.escape(first.group(0))}(?!\w)", text or "") and first.group(0)[:1].isupper():
            maybe = maybe or (False, bool(r.get("current")))
    return maybe


def _employed_by(question: str, facts: Any) -> str | None:
    """Asked whether the applicant is or was employed by a company it names: "employed_there" for any
    employer in the profile, "employed_here" (No) for none of them, None when it can't be told.
    "Currently employed by ...?" is about the current employer only."""
    m = _EMPLOYED_BY_NAMED.match(question or "")
    if not m or not (facts.values.get("current_company") or facts.values.get("_employers")):
        return None
    asked = re.split(r"[?;]|\.\s", question[m.start(1):])[0]
    if _OTHER_PARTY.search(asked):
        return None
    known = _employer_named(asked, facts)
    if known is None:
        return "employed_here"
    sure, current = known
    if not _PAST_TOO.search(norm(question)):
        return "employed_here" if sure and not current else None
    return "employed_there" if sure else None


#: Past outside work for the company: "In the past 24 months, have you held any independent contractor
#: or consultant roles with Blue Yonder?" (2026-12-24: the work-mode rule had said Yes).
_CONTRACTED_HERE = re.compile(
    r"^(in the (past|last) [\w ]{1,20}? )?(have|had|did) you (ever |previously |currently )?"
    r"(been |held |hold |work |worked |consulted |contracted |provided |performed |acted )"
    r"[\w ]{0,60}?\b(contractor|consultant|consulted|contracted|consulting|contracting|freelancer?)\b[\w ]{0,30}? (with|for|at|to) (the )?company\b"
    r"|^(have|did) you (ever |previously )?(consulted?|contracted?|freelanced?) (with|for|at) (the )?company\b")

#: The same without its name: "Did you work here before?" (Littelfuse's Workday, 2026-12-18),
#: "Have you ever worked for us?", "Are you a former employee of this company?".
_EMPLOYED_HERE_PRONOUN = re.compile(
    r"^(are|have|were|do|did) you (currently |ever |previously |presently |now |already )?(been )?"
    r"(employed|working|work|worked|an employee|a current employee|a former employee|an ex employee|a former|an ex)"
    r"( (at|for|with|by|in|of))? (here|us|this company|our company|this organi[sz]ation|our organi[sz]ation|this firm|our firm)\b(?!.*\bcompetitors?\b)")

#: A question only for someone who is or was the hiring company's employee ("company" is its name, masked).
_EMPLOYED_FOLLOWUP = re.compile(
    r"\bif (yes|so|applicable)?,? ?you (are |were |have |had )?(currently |ever |previously |formerly )?"
    r"(or (previously|formerly|currently) )?(been )?(worked|work|working|employed|an employee)( (at|for|with|by))? "
    r"(the )?company\b"
    r"|\bcompany (or [\w ]{2,30} )?(full |work |official |corporate )?(email|e mail|alias|employee id|employee number)\b.*\bif applicable\b"
    r"|\bif applicable\b.*\bcompany (or [\w ]{2,30} )?(full |work |official |corporate )?(email|e mail|alias|employee id)\b")


_IN_LAKHS = re.compile(r"\b(?:in|lpa|\() ?\(?(?:lakhs?|lacs?|lpa)\b", re.I)
_IN_THOUSANDS = re.compile(r"\b(?:in|\() ?\(?(?:thousands?|k)\b(?! ?(?:rupees )?per)", re.I)
#: Keys whose answer is Yes or No.
_YES_NO_KEYS = {"work_authorization", "sponsorship", "permit_needed", "jobs_country_fact", "employed_here", "employed_there", "adult", "relocate", "relocation", "willing_to_relocate"}


#: The ID an ex-employee is asked for, only "if yes" (the employed-here question just before it).
_EMPLOYEE_ID_IF_YES = re.compile(r"^if (yes|so)\b.{0,40}\b(employee|emp|staff|associate) ?(id|number|no|code)\b")


#: A file box's label that only says how to upload, not what: "Drop or select (.doc / .docx / .pdf)".
_UPLOAD_ONLY = re.compile(r"^((drag|drop|select|choose|browse|upload|attach|click|or|and|n|to|here|a|an|the|your|"
                          r"file|files|document|documents|from|computer|device|max|maximum|size|limit|it|mb|kb|\d+(mb|kb)?|doc|"
                          r"docx|pdf|rtf|odt|txt|allowed|types?|formats?|accepted|supported)\b ?)*$")


#: "If yes, please describe": for a parent answered Yes.
_IF_YES = re.compile(r"^if (yes|so)\b|^if you (have )?(answered|selected|said|chose|chosen|replied) (\w+ )?yes\b")
#: "If No, then please provide further detail below": the mirror of "If yes, ...", for a parent answered No.
_IF_NO = re.compile(r"^if (your answer (is|was) |you (answered|selected|said|chose) |answered )?no\b")


def _upload_question(f: dict[str, Any]) -> dict[str, Any]:
    context = f.get("context") or ""
    if context and not _UPLOAD_ONLY.match(norm(context)):
        return {**f, "label": context}
    return {**f, "label": "Resume"}


_LANGUAGE_BOX = re.compile(r"(select )?(a |your )?language( name)?( \d+)?")
_ABILITY = r"(speaking|spoken|reading|writing|written|listening|comprehension|understanding|translation)"
_ABILITY_BOX = re.compile(_ABILITY + r"((,| and| or| &)? " + _ABILITY + r")*"
                          r"( (skills?|level|proficiency|ability))?")
_LEVEL_BOX = re.compile(r"overall( (level|proficiency|rating))?|proficiency( level)?|fluency( level)?|language level")
_LANGUAGE_SCALE = re.compile(r"\b(a1|a2|b1|b2|c1|c2|native|mother tongue|fluent|bilingual)\b", re.I)
_ANY_SCALE = re.compile(r"\b(beginner|basic|elementary|intermediate|advanced|proficient|fluent|native|fair|good|excellent|poor)\b", re.I)


def _language_question(f: dict[str, Any]) -> dict[str, Any]:
    """A Languages section's boxes carry one word each: "Language" over a list of languages, then
    "OVERALL" / "Speaking" over a list of levels (Genpact's Workday, 2026-12-24: the first was sent
    to Telegram, and the AI read the second as work experience: "Intermediate - B1"). They are read
    as the questions the operator's answers know: which languages (English first), English level."""
    if (f.get("type") or "") not in _CHOICE_TYPES:
        return f
    label = norm(f.get("label") or "")
    options = [str(o) for o in f.get("options") or []]
    asks = None
    if _LANGUAGE_BOX.fullmatch(label) and any(norm(o).startswith("english") for o in options):
        asks = "Languages"
    else:
        levels = sum(bool(_ANY_SCALE.search(o)) for o in options)
        if levels >= 2 and (_ABILITY_BOX.fullmatch(label)
                            or _LEVEL_BOX.fullmatch(label) and any(_LANGUAGE_SCALE.search(o) for o in options)):
            asks = "English proficiency"
    return {**f, "label": asks, "context": asks, "_english_level": asks == "English proficiency"} if asks else f


def _english_level(options: list[str], facts: Facts) -> str | None:
    """The level of English the operator saved, on this form's scale: their answer or its other names in
    their order, else the scale's top short of "Native". It was read as a rating of a skill, and went out as
    "Intermediate" (Bank of America's "Written and Spoken", 2026-12-25)."""
    saved = next((a for a in facts.answers if a.get("key") == "english" and a.get("answer")), None)
    if saved is None:
        return None
    for want in [saved["answer"], *(saved.get("choose") or [])]:
        if (hit := next((o for o in options if norm(o) == norm(str(want))), None)) is not None:
            return hit
    for want in [saved["answer"], *(saved.get("choose") or [])]:  # "Advanced - C1", "3 - Advanced"
        if (hit := next((o for o in options if re.search(rf"\b{re.escape(norm(str(want)))}\b", norm(o))
                         and not re.search(r"\bnative\b", o, re.I)), None)) is not None:
            return hit
    ranked = [(r, o) for o in options if not re.search(r"\b(native|mother tongue)\b", o, re.I)
              and (r := max((v for k, v in _SCALE_RANK.items() if re.search(rf"\b{re.escape(k)}\b", norm(o))), default=None)) is not None]
    return max(ranked)[1] if ranked else None


_FLUENT_BOX = re.compile(r"i am fluent in this language", re.I)


#: "Have you ever worked for us? If yes, please provide your email and ID": what a Yes would have to add.
_IF_YES_TAIL = re.compile(r"(?<=\?)\s*\(?\s*if\s+(?:yes|so)\b[^?]*$", re.I)
_BARE_SELECT = re.compile(r"(?:please )?(?:select|choose)(?: one| an option)?")


def _plain_choice(f: dict[str, Any], facts: Facts) -> dict[str, Any]:
    """A list read by what it offers: a Yes / No list asks only the question before "If yes, please provide
    ..." (Rakuten's relatives went to the details' rule, Johnson & Johnson's to the email's, 2026-12-25), and
    "Please Select One" over Male / Female asks the gender (NVIDIA). One answered before under its whole
    text stays as it is."""
    offered = {norm(str(o)) for o in f.get("options") or []}
    label = str(f.get("label") or "")
    if {"yes", "no"} <= offered and len(cut := _IF_YES_TAIL.sub("", label).strip()) >= 12 and cut != label.strip() \
            and not any(norm(a) == norm(label) for x in facts.answers for a in x.get("asks") or []):
        return {**f, "label": cut}
    if {"male", "female"} <= offered and _BARE_SELECT.fullmatch(norm(label)) and not (f.get("context") or "").strip():
        return {**f, "label": "Gender"}
    return f


def _last_question(f: dict[str, Any], facts: Facts) -> dict[str, Any]:
    """A page of policy that ends in its question ("... Are you a relative of a current Public Official?",
    State Street, 2026-12-25): that question is the field's; the words before it matched an address box.
    A shorter preamble too, when its one question comes after all that is read of a label (300 letters): "... may include
    a criminal records check ... Will you consent to a background check? By consenting ..." got the No of a clean record
    (2027-01-01). One answered before under its whole text stays as it is."""
    whole = (f.get("label") or f.get("context") or "").strip()
    late = len(whole) > 300 and whole.count("?") == 1 and whole.index("?") > 300
    if len(whole) <= 1000 and not late:
        return f
    m = re.search(r"(?:^|[.!:;)\]]\s+|\s)((?:Are|Do|Does|Did|Have|Has|Is|Will|Would|Can|Were|Was|If|Please|What|Which)\b[^.!?]{12,300}\?)" + ("" if late else r"[\s*]*$"), whole)
    if not m or any(question_score(whole, a) >= 2 for x in facts.answers for a in x.get("asks") or [] if len(a) > 200):
        return f
    return {**f, "label": m.group(1), "context": ""}


# ---------------------------------------------------------------------------
# Does this kind of answer answer this question? (every sent application read, 2026-12-25)
# ---------------------------------------------------------------------------

#: Asked of the person and answered Yes / No, or in their own words: never with a fact's bare value.
_ASKS_YES_NO = re.compile(r"^(do|did|have|has|are|is|was|were|will|would|can|could|should) (you|your|any|there|this|the)\b")
_ASKS_TO_BE_GIVEN = re.compile(r"^(can|could|may|would|will) (you|we|i) (please |kindly )?(share|provide|tell|have|confirm|state|specify|mention|let|give|know)\b")
_ASKS_IN_WORDS = re.compile(r"^(please |kindly |briefly )*(why|describe|explain|elaborate|tell (us|me)|walk (us|me)|outline|summari[sz]e|"
                            r"how (do|did|would|have) you|what (\w+ )?(motivate[sd]|excite[sd]|interest(s|ed)|drives|drove|attract(s|ed)|made|sparked|drew|draws|inspire[sd]) )|"
                            r"\b(what motivates|anything else|any other information|in your own words)\b")
#: Facts that are a name, a number or a place, put in a box that asks for just that.
_BARE_FACTS = frozenset({"full_name", "first_name", "last_name", "middle_name", "preferred_name", "email", "phone", "current_company",
                         "current_title", "field_of_study", "years_experience", "how_heard", "notice_period", "salary_currency",
                         "graduation_year"})
_ASKS_QUANTITY = re.compile(r"\b(how (many|much|long)|years?|yrs?|months?|number of|duration|total|overall|length)\b")
_PHONE_BOX = re.compile(r"\b(phone|telephone|whatsapp|(mobile|cell|contact|cellular)( phone| telephone)? (number|no|num))\b")
#: "Supervisor Title" got the applicant's own title (Oracle, 2026-12-27), "Previous job title" the current one.
_SOMEONE_ELSES = re.compile(r"\b(supervisors?|managers?|reporting|referees?|references?|recruiters?)( s)?( \w+)? (job )?(title|designation|position|role)\b")
#: "May we contact your current employer?" got the employer's name.
_MAY_CONTACT = re.compile(r"\b(may|can|could|should) (we|i|the company)\b.{0,30}\bcontact\b|\b(permission|consent|ok|okay) to contact\b")
_EARLIER = re.compile(r"\b(previous|prior|former|past)\b")
_EARLIER_NAME = re.compile(r"(\w+ ){0,2}(previous|prior|former|past) (\w+ )?(company|employer|organi[sz]ation|title|designation|position|role)( name)?")
_OR_NOW = re.compile(r"\b(current|present|recent|last|latest)\b")
_ANOTHER_DAY = re.compile(r"\b(last|final) (working |work )?(day|date)\b|\blwd\b|^(if .{0,40} )?when\b")


#: Somebody else's name, phone or email is asked: "the name and contact information for at least one past
#: supervisor" got the operator's own (Comcast, 2026-12-25).
_SOMEBODY_ELSE = re.compile(r"\b(supervisors?|managers?|references?|referees?|referrers?|emergency contact|next of kin|guardians?|spouse)\b")
_OWN_CONTACT = {"full_name", "first_name", "last_name", "preferred_name", "email", "phone"}


_LINK_FACTS = {"portfolio", "github", "linkedin", "website"}
#: To be told in words; "tell us your GitHub link" is still only the link.
_TELL_IN_WORDS = re.compile(r"^(please |kindly |briefly )*(tell (us|me)|describe|explain|walk (us|me))\b(?! (your|the) (\w+ ){0,3}(link|url|profile|website|handle)\b)")
_FOUND_JOB = re.compile(r"^(where|how) (did|do|have) you (\w+ )?(find|found|hear|heard|learn|see|come across|discover|get to know)\b")


def _fact_fits(f: dict[str, Any], key: str) -> bool:
    """Whether a box to type in asks for the fact ``key`` at all. A word of the question had been enough:
    the phone number went to "have you built iOS and Android (mobile) apps?", the employer to "what motivates
    you to choose this company?", the field of study to "have you led major incidents?"."""
    if key in _OWN_CONTACT and _SOMEBODY_ELSE.search(norm(question_text(f))):
        return False
    if key in _LINK_FACTS and not f.get("options") and any(_TELL_IN_WORDS.match(s) for s, _ in _sentences(question_text(f))[:2]):
        return False  # "Tell us about a system you built. ... Share a GitHub link if available": the link alone is no answer (ClanX, 2026-12-27)
    if key not in _BARE_FACTS or f.get("options") or (f.get("type") or "text") not in ("text", "textarea", "search", ""):
        return True
    n = norm(question_text(f))
    if (_ASKS_YES_NO.match(n) and not _ASKS_TO_BE_GIVEN.match(n)) or (key != "how_heard" and _ASKS_IN_WORDS.search(n)):
        return False
    if key == "graduation_year" and re.search(r"\bbatch\b", n) and not re.search(r"\bgraduat\w*|\bpass\w*", n):
        return len(n.split()) <= 6  # "Describe a batch pipeline you built" got the graduation year
    if key == "years_experience":
        return bool(_ASKS_QUANTITY.search(n)) or len(n.split()) <= 5
    if key == "phone":
        return bool(_PHONE_BOX.search(n)) or len(n.split()) <= 6
    if key in ("current_company", "current_title"):
        return not _ANOTHER_DAY.search(n) and not _MAY_CONTACT.search(n) and not _SOMEONE_ELSES.search(n) and not (_EARLIER.search(n) and not _OR_NOW.search(n))
    if key == "preferred_name":
        return not _ACCOUNT_NAME.search(n) and not re.match(r"(do|does|have) you (have|go by|use|got)\b", n)  # "Do you have a preferred name?": Yes or No, not the name
    if key == "how_heard":
        return not re.search(r"\bfamiliar with\b", n)
    return True


#: "What base salary range in local currency are you looking for?", "Current Base Salary (incl. currency)": the amount.
_AMOUNT_WITH_CURRENCY = re.compile(r"\b(in|incl|including|include|with|mention|specify|and)( \w+){0,3} currency\b")
_WHICH_CURRENCY = re.compile(r"\b(which|what|select|choose|pick)( is)?( the| your)?( \w+)? currency\b")
#: Able to do the work itself. "... with or without reasonable accommodation" had got the No saved for "do you need one?".
_CAN_DO_JOB = re.compile(r"\b((are|will|would|you) (you )?(be )?(\w+ )?(able|capable)|have the ability|can you)\b.{0,60}\b(perform|fulfil\w*|carry out)\b.{0,80}\b(functions?|duties|requirements|responsibilities|tasks|job|role)\b")
# "Do you have a disability that would interfere with your ability to perform this job?" got that Yes (Synechron, sent 2026-12-25).
_CANNOT_ASK = re.compile(r"\b(disabilit\w*|disabled|impair\w*|illness\w*|medical|condition|interfer\w*|hinder\w*|affect\w*|impact\w*|conflict\w*)\b|\b(unable|not able|prevent\w*|limit\w*|restrict\w*|need|require)\b.{0,60}\b(perform|accommodations?)\b")
#: One of the company's own contract staff now ("Are you a current Vendor Worker?", Bank of America).
_CONTRACT_STAFF = re.compile(r"^are you (a |an )?(current(ly)? )?(a |an )?(vendor|contingent|agency|contract|temporary|third party) (worker|staff|labou?r|employee)\b")
#: "Are you currently working, or have you worked, as third party labor ... to PwC?" got "Yes, employed". The company's own
#: only: "as an independent contractor for clients in banking?" is another question.
_CONTRACT_FOR_COMPANY = re.compile(r"^(are|have) you\b.{0,60}\bas (a |an )?(third party (labou?r|worker|contractor)|contingent worker|independent contractor)\b"
                                   r".{0,60}\b(to|for|at|with) (the |this )?(company|us)\b")
#: "If you require visa to work in the location of this job, please indicate your nationalities and visa status" (RIB) got the city.
_VISA_IF_NEEDED = re.compile(r"^if you (will )?(require|need) (a |an )?(\w+ )?(visa|work permit|sponsorship)\b")
_UNDER_AGE = re.compile(r"\b(younger than|under|below|less than)( the)?(( age)?( of)? (18|eighteen)| (minimum )?(legal |working )+age| minimum age)\b")
#: "... do not mention your current salary": not what is asked.
_DO_NOT_SAY = re.compile(r"[,;(]?\s*(and |but )?(please )?(do not|don['’]?t|never|without) (mention|includ\w*|state|provid\w*|shar\w*|giv\w*|disclos\w*|enter\w*|add\w*)[^.?!)]*", re.I)


_WHICH_COUNTRIES = re.compile(r"\b(list|name|specify|state|which|what|enter|provide|select)\b.{0,40}\b(country|countries)\b")


def _asked_for(f: dict[str, Any], key: str | None, names: tuple[str, ...] = ()) -> str | None:
    """``key``, once the question's own words are held against what that key answers."""
    n = norm(question_text(f))
    if _CAN_DO_JOB.search(n) and not _CANNOT_ASK.search(re.sub(r"\bwith or without( an?| any)?( reasonable)? accommodations?\b", " ", n)):
        return "can_do_job"
    if _CONTRACT_STAFF.match(n) or _CONTRACT_FOR_COMPANY.match(norm(mask_company(question_text(f), names))):
        return "contract_staff"
    if _VISA_IF_NEEDED.match(n):
        return "visa_if_needed"
    if key == "work_authorization" and _WHICH_COUNTRIES.search(n) and not {"yes", "no"} <= {norm(str(o)) for o in f.get("options") or []}:
        return None  # wants names of countries, never the "Yes" of being allowed to work (Toro, 2026-12-25)
    if key == "salary_currency" and not f.get("options") and _PAY.search(n) and _AMOUNT_WITH_CURRENCY.search(n) \
            and not _WHICH_CURRENCY.search(n):
        return "current_ctc" if pay_side(n) == "current" else "expected_ctc"
    # "Where did you find this job? ... If someone referred you, mention their name": where, not who (ClanX, 2026-12-27).
    if key in ("referrer_name", "referred", None) and _FOUND_JOB.match(n) and re.search(r"\b(job|role|position|opening|opportunity|vacancy|us)\b", n):
        key = "how_heard"
    # "What is your CTC? Please mention variable pay also": the pay, not its variable part.
    first = _sentences(question_text(f))
    if len(first) > 1 and first[0][1] and (_WHAT_IS_SALARY.match(first[0][0]) or re.match(r"what is your (current|total|expected) (annual )?(ctc|salary|compensation|package)$", first[0][0])) \
            and not f.get("options"):
        return "expected_ctc" if pay_side(first[0][0]) == "expected" else "current_ctc" if pay_side(question_text(f)) != "both" else "ctc_both"
    if key == "location" and re.fullmatch(r"(current )?(location )?(state|province)( or province)?( location)?", n):
        return "state"
    return key if key is None or _fact_fits(f, key) else None


def _says_enough(question: str, value: Any, entry: dict[str, Any], score: float) -> bool:
    """A saved word or two is no answer to an open question ("Is there anything else you'd like us to know
    about your interest in this role?" got "High"), unless given for that very question."""
    if score >= 2.0 and entry.get("asked") and entry.get("by") != "llm" or entry.get("options"):
        return True
    text = norm(str(value if not isinstance(value, Answer) else value.text))
    return not _ASKS_IN_WORDS.search(norm(question)) or len(text.split()) > 3 or text in ("no", "none", "n a", "na", "nil", "not applicable")


def match_form(fields: list[dict[str, Any]], facts: Facts, job: dict[str, Any] | None = None,
               site: str = "", today: date | None = None,
               prefilled: list[str] | None = None, auto: bool = False) -> list[dict[str, Any]]:
    """:func:`_match_form`, with "is a bot or an AI applying?" left to the operator, whatever rule or saved answer fits."""
    from src.autofill.who_applies import asks_who_applies

    def english(f: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
        """The Languages section's level box and its "fluent" tick (its language is English: the first one saved)."""
        g = _language_question(f)
        level = _english_level([str(o) for o in g.get("options") or []], facts) if g.get("_english_level") else None
        if f.get("type") == "checkbox" and _FLUENT_BOX.match((f.get("label") or "").strip()):
            level = True if (_english_level(["Fluent", "Intermediate"], facts) == "Fluent") else None
        if level is None:
            return d
        return {"ref": f.get("ref"), "key": "english", "question": question_text(f), "source": "answers:english",
                "required": bool(f.get("required")), "action": "fill", "value": level}

    def nothing(f: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
        """A bare "Comments" box, or one box for several details: no fact and no saved answer is meant for it."""
        if _asks_nothing(f) or d.get("key") and _SEVERAL_DETAILS.search(norm(f.get("label") or "")) and not f.get("options"):
            return {"ref": f.get("ref"), "action": "unknown", "key": None, "source": None, "question": question_text(f),
                    "required": bool(f.get("required"))}
        return english(f, d)

    fields = [{**f, "options": real_options(f["options"])} if f.get("options") else f for f in fields]
    digits = [digits_only_box(f, site) for f in fields]
    numbers = _match_form([{**f, "type": "number"} if only else f for f, only in zip(fields, digits)], facts, job, site, today, prefilled, auto) \
        if any(digits) else [{}] * len(fields)

    def fitting(f: dict[str, Any], d: dict[str, Any], number: dict[str, Any]) -> dict[str, Any]:
        d = of_its_kind(nothing(f, d), f, facts, job, today)
        return as_digits(d, number, f, facts, site) if digits_only_box(f, site) else years_too(d, f, facts, site)

    out = [{"ref": d.get("ref"), "action": "unknown", "key": None, "question": question_text(f), "required": bool(f.get("required")),
             "reason": "asks who is applying: only the operator answers"}
            if d.get("action") == "fill" and asks_who_applies(question_text(f), ask_ai=auto) else fitting(f, d, n)
            for f, d, n in zip(fields, _match_form(fields, facts, job, site, today, prefilled, auto), numbers)]
    if not auto:
        return out
    from src.autofill.settle import settled

    return settled(fields, out, facts, job, site, today, prefilled)


def of_its_kind(decision: dict[str, Any], f: dict[str, Any], facts: Facts, job: dict[str, Any] | None = None,
                today: date | None = None) -> dict[str, Any]:
    """The answer when it is of the question's own kind (:mod:`src.autofill.kinds`); else the saved answer that is, or none."""
    from src.autofill import kinds

    question = question_text(f) or str(decision.get("question") or "")
    if decision.get("action") == "unknown" and f.get("type") not in ("checkbox", "file"):
        # No rule fits its wording, yet what it is about is certain, and saved.
        why = kinds.certain(question)
    elif decision.get("action") in ("fill", "review"):
        why = kinds.misfit(question, decision.get("key"), decision.get("source"), decision.get("value"), f.get("options"), str(f.get("group") or ""), str(f.get("type") or "text"))
    else:
        why = ""
    if not why:
        return decision
    open_ = {"ref": decision.get("ref"), "action": "unknown", "key": None, "source": None, "question": decision.get("question") or question,
             "required": bool(f.get("required")), "reason": why}
    if why == kinds.YEARS_ENOUGH:  # the same Yes as where the form offers Yes / No
        return {**open_, "action": "fill", "key": "skill_experience", "source": "fact:skill_experience", "value": "Yes", "reason": ""}
    matter = kinds.serious(question)
    if matter and matter[0] == "sponsorship":
        value, action = _value_for("sponsorship", f, facts, job or {}, False, today)
        said = value.text if isinstance(value, Answer) else value
        if f.get("options") and value is not None:
            said = pick_option([str(o) for o in f["options"]], [*(value.choose if isinstance(value, Answer) else []), said])
        if said not in (None, ""):
            return {**open_, "action": action, "key": "sponsorship", "source": "fact:sponsorship", "value": said}
    if matter and matter[0] == "employed_here" and _employer_named(question, facts) is not None:
        return open_  # it names one of the applicant's own employers: never the No kept for all others
    names = matter[1] if matter else ()
    if why == kinds.ASKS_LEAVE:  # never the same No again
        names = ("background_check",) if re.search(r"\b(background|criminal|record)\b[^.?]*\b(check|investigation|verification|screening)", question, re.I) else ()
    for name in names:
        entry = next((a for a in facts.answers if a.get("key") == name and not a.get("company") and a.get("answer") not in (None, "")), None)
        if entry is None or not entry.get("trusted", True):
            continue
        said = [*(entry.get("choose") or []), entry["answer"]]
        value = pick_option([str(o) for o in f["options"]], said) if f.get("options") else entry["answer"]
        if value is not None:
            return {**open_, "action": "fill", "key": name, "source": f"answers:{name}", "value": value}
    return open_


#: What a box that refuses words may want in numbers other than years.
_OTHER_NUMBER = re.compile(r"\b(e?ctc|salary|pay|compensation|package|lpa|notice|days?|weeks?|months?|dates?|join\w*|phone|mobile|contact|number|pin|zip|postal|"
                           r"percent\w*|cgpa|gpa|marks|score|rat(e|ing)|scale|age|location|city|state|country|address|name|email|link|url|website|"
                           r"company|employer|designation|title|school|college|university|degree|reason|why)\b")


def years_too(decision: dict[str, Any], f: dict[str, Any], facts: Facts, site: str) -> dict[str, Any]:
    """On LinkedIn a one-line box under a skill can take digits only and not say so: "Infrastructure as Code using
    Terraform" refused a sentence, "Have you worked on Transformer models?" refused Yes (2026-12-30), and three jobs
    waited. The years come last among the forms tried, so only a box that refused the words gets them."""
    value, years = decision.get("value"), facts.values.get("years_experience")
    if "linkedin" not in (site or "").lower() or decision.get("action") not in ("fill", "review") or years is None \
            or (f.get("type") or "text") != "text" or f.get("options") or not isinstance(value, str) or re.search(r"^\W*\d", value) \
            or decision.get("key") not in (None, "skill_experience", "years_experience") \
            or _OTHER_NUMBER.search(norm(question_text(f) or decision.get("question") or "")):
        return decision
    asked = norm(question_text(f) or decision.get("question") or "")
    skill = _SKILL_YES.search(asked) or _SKILL_WORDS.search(asked) or re.search(r"\bexp\b", asked)
    bare = len(asked.split()) <= 9 and not re.match(r"(what|which|why|how|who|when|where|are|do|did|have|is|will|would|can)\b", asked)
    if norm(value) == "no" or _NOT_SKILL.search(asked) or _WORK_TERMS.search(asked) or re.search(r"\blanguages?\b", asked) or not (skill or bare):
        return decision  # "Are you comfortable with night shifts?", "What is your motivation?": no number of years
    two = str(int(max(2, math.ceil(float(years)))))
    return {**decision, "alts": [*(a for a in decision.get("alts") or [] if a != two), two]}


#: An answer that is one number, with its unit or not: "15 days", "6 LPA", "600000".
_ONE_NUMBER = re.compile(r"\W*(\d+(?:\.\d+)?)\s*(?:days?|weeks?|months?|years?|yrs?|lpa|lakhs?|%|percent)?\W*", re.I)


def digits_only_box(f: dict[str, Any], site: str) -> bool:
    """LinkedIn's one-line box with a 20-character counter takes numbers only and doesn't say so: of 2,849 recorded
    steps it took 1,406 numbers and refused 97 answers in words. Its boxes for words allow 50 or more."""
    return "linkedin" in (site or "").lower() and f.get("max_chars") == 20 and (f.get("type") or "text") == "text" and not f.get("options")


def as_digits(decision: dict[str, Any], number: dict[str, Any], f: dict[str, Any], facts: Facts, site: str) -> dict[str, Any]:
    """``decision`` as a numbers-only box takes it: its own number, the amount the rules give for a number box
    (``number``), or the years where a skill is asked. None of these: no answer, never words the box refuses."""
    value = decision.get("value")
    known = decision.get("action") in ("fill", "review")
    if known and isinstance(value, str) and (m := _ONE_NUMBER.fullmatch(value)):
        text = str(number["value"]) if number.get("action") in ("fill", "review") and number.get("value") else m.group(1)
        alts = [str(a) for a in decision.get("alts") or [] if re.fullmatch(r"\d+(\.\d+)?", str(a))]
        return {**decision, "value": text, "alts": [a for a in alts if a != text]}
    q = norm(question_text(f))
    asked = {**decision, "action": "fill", "value": "Yes", "key": None} if not known and (_SKILL_YES.search(q) or _SKILL_WORDS.search(q)) else decision
    years = (years_too({**asked, "alts": []}, f, facts, site).get("alts") or [None])[-1]
    if years is None and not known and facts.values.get("years_experience") is not None and re.match(r"(how many|number of|no of) years\b", q) \
            and not re.search(r"\b(manag\w*|lead\w*|people|team|supervis\w*|old|age)\b", q):
        years = str(int(max(2, math.ceil(float(facts.values["years_experience"])))))  # "How many years have you worked on Power BI"
    if years is not None:
        return {**asked, "key": "years_experience", "source": "fact:years_experience", "value": years, "alts": []}
    return {**{k: v for k, v in decision.items() if k not in ("value", "alts")}, "action": "unknown",
            "reason": "the box takes only a number, and the answer is none"}


def _name_parts(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """"First" and "Last", side by side with nothing else said, are the two parts of a name."""
    said = [norm(f.get("label") or "") if (f.get("type") or "text") == "text" else "" for f in fields]
    out = list(fields)
    for i, word in enumerate(said):
        near = said[max(0, i - 2):i + 3]
        if word in ("first", "middle", "last") and {"first", "last"} <= set(near):
            out[i] = {**fields[i], "label": f"{word.capitalize()} name"}
    return out


def _match_form(fields: list[dict[str, Any]], facts: Facts, job: dict[str, Any] | None = None,
               site: str = "", today: date | None = None,
               prefilled: list[str] | None = None, auto: bool = False) -> list[dict[str, Any]]:
    """One decision per field, in the order sent.

    Each decision carries ``source``: where its answer came from ("fact:email",
    "answers:notice", "learned:l7"), which the userscript sends back at submit
    so a correction lands on the answer it corrects.
    """
    job = job or {}
    fields = each_its_own_place([_plain_choice(_last_question(f, facts), facts) for f in fields])
    if not _job_countries(job):
        # The advert says "Remote": the form's own questions say where. Wellth's asked "authorized to work in the
        # United States?" (No) and then plain "require sponsorship?", answered No: together, untrue.
        said = set().union(*(countries_in(question_text(f)) for f in fields if _RIGHTS.search(norm(question_text(f)))), set())
        if len(said) == 1:
            job = {**job, "location": next(iter(said))}
    names = company_names(job, site)
    keys = field_keys()
    extra: dict[str, list[str]] = {}
    key_entry: dict[str, dict[str, Any]] = {}
    for entry in facts.answers:
        if entry.get("key") in keys:
            extra.setdefault(entry["key"], []).extend(entry["asks"])
            if entry.get("answer") is not None and entry["key"] not in facts.values:
                facts.values[entry["key"]] = entry["answer"]
                key_entry[entry["key"]] = entry

    # LinkedIn's one-line boxes for "how many ...", salaries and ratings take digits only
    # ("Invalid input" otherwise) though they are type=text: answer them as numbers.
    if "linkedin" in (site or "").lower():
        fields = [{**f, "type": "number"} if (f.get("type") or "text") == "text"
                  and _NUMERIC_ASK.search(question_text(f)) and pay_side(question_text(f)) != "both" else f for f in fields]
    # An upload box whose label is only the drop zone's own words ("Drop or select (.doc / .pdf)",
    # Rippling) asks what the words around it say ("... Résumé", "... Cover letter").
    # One whose words around say nothing either (SmartRecruiters: "Choose a file or drop it here",
    # "10MB size limit", its "Resume" heading out of reach in a web component) is the resume: what
    # a bare upload box on an application form is for.
    fields = [_upload_question(f) if (f.get("type") or "").lower() == "file"
              and _UPLOAD_ONLY.match(norm(f.get("label") or "")) else f for f in fields]
    fields = [_language_question(f) for f in fields]
    fields = _name_parts(fields)
    # The amount's box after the one asking its basis, sent together or once the basis is filled in.
    asks_wanted = any(_wanted_pay_basis(t) for t in prefilled or [])
    # The currency may stand between them (NCR).
    fields = [{**f, "_after_pay_basis": True} if asks_wanted or any(_wanted_pay_basis(question_text(g)) for g in fields[max(0, i - 2):i]) \
              or any(_wanted_pay_basis(q) for q in f.get("before") or []) else f
              for i, f in enumerate(fields)]
    def asked_key(f: dict[str, Any]) -> str | None:
        """By the question itself first; what it only adds for some ("If you are serving notice, your last day?") comes after."""
        if SAVED_ONLY.get():
            return None
        label = str(f.get("label") or "")
        first = _without_asides(label)
        return first != label and _key_for({**f, "label": first}, extra) or _key_for(f, extra)

    matched = [(f, asked_key(f)) for f in fields]
    matched = [(f, _asked_for(f, k, names)) for f, k in matched]
    # A visa's or work permit's country is not where the operator lives ("Country - Visa", HCLTech
    # 2026-12-16): the operator holds none, so it stays empty. Nor is a professional licence's
    # ("If licensed outside the US, please provide the Country in which you are licensed", Regeneron).
    matched = [(f, None if k == "country" and re.search(r"\b(visa|permit|passport|licen[sc]e[ds]?|licensure)\b", norm(question_text(f))) else k)
               for f, k in matched]
    # A list of choices is a question, never the upload: "I certify that all information in my ... resume
    # is true" (I agree / I do not agree) was taken for the resume box and never asked (Palo Alto, 2026-12-24).
    matched = [(f, None if k == "resume" and f.get("options") and (f.get("type") or "") in _CHOICE_TYPES else k)
               for f, k in matched]
    # A Yes / No about a number is not the number's box ("Is your Aadhaar linked with your mobile
    # number?", Concentrix 2026-12-24): the saved answers have it.
    matched = [(f, None if k == "phone" and {"yes", "no"} <= {norm(str(o)) for o in f.get("options") or []} else k) for f, k in matched]
    # "Are you living in or currently located in any of the sanctioned countries or regions?" (Amazon,
    # 2026-12-24) got the "based in any place: Yes" rule: a false declaration. Never by that rule.
    matched = [(f, None if k in ("based_in_place", "relocate", "relocation", "willing_to_relocate")
                and _SANCTIONED.search(norm(f"{question_text(f)} {f.get('context') or ''}")) else k) for f, k in matched]
    # A date box is never a Yes / No question: "Start Date of Work Permit" got "Yes" from the work
    # permit words (HCLTech, 2026-12-16), and the site marked it invalid.
    matched = [(f, None if k in _YES_NO_KEYS and ((f.get("type") or "") == "date"
                                                 or re.search(r"\b(date|dates|dd mm|mm dd|yyyy)\b", norm(question_text(f))))
                else k) for f, k in matched]
    # "Have you worked with Nielsen?" asked by Nielsen is about the company, not a skill: never the
    # skills rule's Yes (a false declaration, SmartRecruiters 2026-12-11).
    # "Have you worked earlier with Foo?": a tool nobody knows, or a firm. Which one is for the AI to read, never a Yes by rule.
    from src.autofill.kinds import names_an_employer
    matched = [(f, None if k == "skill_experience" and names_an_employer(question_text(f)) is None else k) for f, k in matched]
    if names:
        matched = [(f, None if k == "skill_experience"
                    and _named_company(question_text(f), names) else k) for f, k in matched]
        # "Are you currently employed at CoverGo?", "Have you worked with Nielsen in the past?",
        # asked by that company: always No (the operator never worked at a company applied to).
        matched = [(f, "employed_here" if k in (None, "skill_experience", "current_company")
                    and (_EMPLOYED_HERE.match(said := norm(mask_company(question_text(f), names)))
                         or _EMPLOYED_HERE_EITHER.match(said) or _CONTRACTED_HERE.match(said))
                    and _named_company(question_text(f), names) else k) for f, k in matched]
        # "If you previously worked at LinkedIn or Microsoft, give your last date / company email /
        # employment type": a follow-up to a No -- left empty, or its "None" / "Not applicable" option.
        matched = [(f, "employed_here_followup" if _EMPLOYED_FOLLOWUP.search(norm(mask_company(question_text(f), names)))
                    and _named_company(question_text(f), names) else k) for f, k in matched]
    matched = [(f, _employed_by(question_text(f), facts) or k if k in (None, "current_company")
                and {"yes", "no"} <= {norm(str(o)) for o in f.get("options") or []} else k) for f, k in matched]
    matched = [(f, "employed_here" if k in (None, "skill_experience", "current_company")
                and _EMPLOYED_HERE_PRONOUN.match(norm(question_text(f))) else k) for f, k in matched]
    # The company applied to can be a past employer: "worked here before?" is then Yes, and what it asks
    # its former employees is the operator's to say.
    was = _employer_named(str(job.get("company") or ""), facts) if names else None
    if was is not None and was[0]:
        def here(f: dict[str, Any], k: str | None) -> str | None:
            q = question_text(f)
            if k == "employed_here_followup":
                return None
            if k != "employed_here" or not (_named_company(q, names) or _EMPLOYED_HERE_PRONOUN.match(norm(q))):
                return k
            if _PAST_TOO.search(norm(q)):
                return "employed_there" if not _CONTRACTED_HERE.match(norm(mask_company(q, names))) else None
            return None if was[1] else k
        matched = [(f, here(f, k)) for f, k in matched]
    # "If Yes, then provide your employee ID, else enter N/A" after "Have you worked with HCL in the
    # past?" (HCLTech, 2026-12-16): the same follow-up, though it doesn't name the company, and it may
    # come alone (each field is sent by itself). The operator never worked at a company applied to.
    if names or any(k == "employed_here" for _, k in matched):
        matched = [(f, "employed_here_followup" if not k and _EMPLOYEE_ID_IF_YES.search(norm(question_text(f))) else k)
                   for f, k in matched]
    # Consent boxes: the Easy Apply bot ticks them (an unticked one fails the application); in the
    # operator's own browser they stay for the operator to tick.
    if not auto:
        matched = [(f, None if k == "consent_box" else k) for f, k in matched]
    # A form with an experience box in years: its months box is the remainder, not the total.
    if any(k == "years_experience" and _experience_unit(question_text(f)) == "year" for f, k in matched):
        matched = [({**f, "_years_box": True} if k == "years_experience" else f, k) for f, k in matched]
    # "Current CTC in lacs" and "Current CTC in thousands": the second holds what is left over (2027-01-01).
    for pay in ("current_ctc", "expected_ctc"):
        if any(k == pay and _IN_LAKHS.search(question_text(f)) for f, k in matched):
            matched = [({**f, "_lakhs_box": True} if k == pay else f, k) for f, k in matched]
    # A country-code field, even one the page filled itself: the phone number goes without the code.
    form_has_code = any(k == "phone_country_code" for _, k in matched) or any(
        _key_for({"label": label}, extra) == "phone_country_code" for label in prefilled or [])
    out = []
    parent: str | None = None  # what the Yes / No question above was answered
    parent_asked = ""
    for f, key in matched:
        ref = f.get("ref")
        if _MACHINERY.search(" ".join(str(f.get(a) or "") for a in ("name", "id", "label"))):
            out.append({"ref": ref, "action": "skip", "reason": "page machinery"})
            continue
        question = question_text(f)
        ftype = f.get("type") or ""
        value, action, source = (None, "unknown", None)
        own_used: dict[str, Any] | None = None  # the saved answer taken, when one was
        # The operator's answer when the bot asked them (questions bot): for this wording it
        # beats the facts -- it is what a form rejected the facts' answer for.
        # A location filter (from the job's place), "fits your expectations?" (Yes) and a consent
        # box (always ticked: required acknowledgements, operator 2026-12-15) are answered by
        # their rules, never from a saved answer.
        # Where the job is decides ("authorized to work in the country where this position is based?"):
        # the bot's own saved Yes from a job at home is no answer for one elsewhere. At home, with no
        # rule that fits, it still serves.
        by_place = key in _BY_COUNTRY_KEYS or bool(_RIGHTS.search(norm(question)) and _JOB_PLACE.search(norm(question))
                                                   and not countries_in(question))
        at_home = by_place and _job_countries(job) == {norm(str(facts.values.get("citizenship") or ""))}
        not_bots = (by_place and not at_home) or key in _DATED_KEYS
        asked, asked_score = _operator_answer(question, f.get("options"), facts, site, asked_only=True, companies=names,
                                              own_only=not_bots or key in _BY_COUNTRY_KEYS or key == "pay_basis") \
            if question and key not in ("based_in_place", "preferred_place", "fits_expectations", "consent_box") else (None, 0.0)
        if asked is not None and ftype in _CHOICE_TYPES and f.get("options") and asked.get("answer") != LEAVE_EMPTY \
                and pick_option([str(o) for o in f["options"]], [*(asked.get("choose") or []), asked["answer"]]) is None:
            # The saved answer isn't one of this field's options ("360000" saved over a Yes/No
            # "ECTC upto 32LPA"): it steps aside and the rules answer (#290).
            asked = None
        if asked is not None and asked.get("by") == "llm" and key in _BARE_FACTS and not f.get("options") and len(norm(question).split()) <= 5 \
                and facts.values.get(key) not in (None, "", []):
            asked = None  # what the profile says of the applicant, before what the AI once made of it: "-None-" went in as a first name (2027-01-01)
        if asked is not None and asked.get("by") == "llm" and key in ("skill_experience", "can_do_job", "contract_staff", "degree"):
            asked = None  # the operator's rule for every such question, before the AI's one-off guess
        if asked is not None and not f.get("options") and not _says_enough(question, asked["answer"], asked, asked_score):
            asked = None
        if asked is not None and key in ("employed_there", "visa_if_needed") and norm(question) not in {norm(a) for a in asked["asks"]}:
            asked = None  # a No given about another company: this one is in the profile
        f = _as_entry_field(f, facts.values)
        what_done = bool(_ENTRY_DESCRIPTION.fullmatch(norm(f.get("label") or ""))
                         and _SECTION.match(norm(f.get("group") or "")))
        if what_done:
            asked = None
        grouped = None if asked is not None and asked_score >= SAME else _group_answer(f, facts.values)
        if asked is not None and asked_score >= SAME:
            value = Answer(asked["answer"], asked.get("choose") or [], False)
            action, source = "fill", asked.get("source")
            if key == "how_heard":
                # One company's list ("Job Portal" from WNS's) is not every company's: Workday's
                # search-and-pick shows no options to check it against, and Accenture's has no
                # "Job Portal" (2026-12-18). The operator's answer first, then the rule's.
                rule = _computed(key, f, facts.values, job or {}, today or date.today())
                if rule is not None and isinstance(rule[0], Answer):
                    seen: list[Any] = []
                    for x in [*value.choose, asked["answer"], *rule[0].choose]:
                        if x and x not in seen:
                            seen.append(x)
                    value.choose = seen
        elif grouped is not None:
            (value, action), source = grouped, "fact:profile"
            if key == "university" and action == "fill" and value:
                value = school_answer(value.text if isinstance(value, Answer) else str(value))  # an education entry's school: searched by its other names too
            if action == "skip":
                out.append({"ref": ref, "key": key, "question": question, "source": source, "action": "skip"})
                continue
        elif key == "employed_here" and (here := _operator_answer(question, f.get("options"), facts, site,
                                                                  companies=names))[0] is not None \
                and here[0].get("company") == site and here[1] >= SAME:
            # A Yes the operator gave this company itself ("previously worked at Acme?" on Acme's form) stays.
            value = Answer(here[0]["answer"], here[0].get("choose") or [], False)
            action, source = "fill", here[0].get("source")
        elif key:
            value, action = _value_for(key, f, facts, job, form_has_code, today)
            if value is not None:
                own = key_entry.get(key)
                source = own.get("source") if own else f"fact:{key}"
                if own and not own.get("trusted", True) and action == "fill":
                    action = "review"
                if action == "review":
                    # A doubt the operator settled once on Telegram is never a doubt again (#290):
                    # their own answer to this question, else the rule they confirmed.
                    mine, score = _operator_answer(question, f.get("options"), facts, site, companies=names,
                                                   own_only=not_bots) if question else (None, 0)
                    if mine is not None and score >= SAME and mine.get("trusted", True) and mine.get("asked"):
                        value = Answer(mine["answer"], mine.get("choose") or [], mine.get("only_if_required", False))
                        action, source = "fill", mine.get("source")
                    elif key in confirmed_rules():
                        action = "fill"
        if value is None and action == "unknown" and question and ftype in ("text", "textarea", "") \
                and (m := _SAYS_NA.search(question)):
            # Nothing better known, and the question says what to enter when it doesn't apply.
            value, action, source = _na_form(m.group("val")), "review", "rule:says_na"
        if value is None and action == "unknown" and question and not what_done:
            # Not a known key, or a known key with no value: the operator's own answers.
            own, score = _operator_answer(question, f.get("options"), facts, site, companies=names, own_only=not_bots)
            if own is not None and (f.get("options") or _says_enough(question, own["answer"], own, score)):
                own_used = own
                value = Answer(own["answer"], own.get("choose") or [], own.get("only_if_required", False))
                action = "fill" if score >= SAME and own.get("trusted", True) else "review"
                source = own.get("source")
        if value is not None and _DENIAL.match(norm(question)) and {"yes", "no"} <= _option_set(f.get("options")) \
                and _says_no(value) and not _asked_as_denial(asked or own_used, question):
            # "I confirm that I have not been convicted ...": the saved No to "have you been convicted?" is a
            # Yes here. "No" would say the opposite (NCR, 2026-12-25).
            value = Answer("Yes", ["Yes"])
        if _IF_NO.match(norm(f.get("label") or "")) and parent != "no" and (parent or value is None or action != "fill"):
            # Its parent was not answered No, as far as this page tells: left empty and not asked. One that
            # must hold something says it doesn't apply, when the parent's Yes is known.
            if not f.get("required"):
                out.append({"ref": ref, "key": None, "question": question, "source": None, "action": "skip",
                            "reason": "only for a No above"})
                continue
            if parent:
                value, action, source = (Answer("N/A", ["N/A", "Not Applicable", "None"]), "fill", "rule:if_no")
        if parent == "no" and (value is None or action != "fill") and _IF_YES.match(norm(f.get("label") or "")):
            # Nothing to tell: the question it follows was answered No.
            if not f.get("required"):
                out.append({"ref": ref, "key": None, "question": question, "source": None, "action": "skip",
                            "reason": "only for a Yes above"})
                continue
            value, action, source = Answer("N/A", ["N/A", "Not Applicable", "None", "None of the above"]), "fill", "rule:if_yes"
        decision: dict[str, Any] = {"ref": ref, "key": key, "question": question, "source": source}
        if f.get("required"):
            # Told back: a box the page shows as optional can be required by the bot (a site that
            # refused to leave it empty, src/atsapply/demanded.py), and an unknown one is asked.
            decision["required"] = True
        if isinstance(value, Answer) and value.text == LEAVE_EMPTY:
            # The operator said "Leave it empty" on the questions bot: an optional box stays blank;
            # a form that requires it is asked again (an empty required box is refused).
            if f.get("required"):
                value, action = None, "unknown"
                decision["source"] = None
            else:
                decision["action"], decision["reason"] = "skip", "left empty, as the operator said"
                out.append(decision)
                continue
        if action in ("resume", "skip") or value is None:
            decision["action"] = action
            if action == "unknown" and parent == "yes" and _IF_YES.match(norm(f.get("label") or "")):
                decision["follows"] = parent_asked  # what the Yes was to: the AI can't explain it otherwise
            out.append(decision)
            continue
        ok = _shape(decision, f, value, action, key, facts)
        if not ok and key and source and source.startswith("fact:") and ftype in _CHOICE_TYPES:
            # A field the table read as a profile fact whose value is no option here
            # ("relatives working at the company?": Yes/No): try the operator's answers.
            own, score = _operator_answer(question, f.get("options"), facts, site, companies=names, own_only=not_bots)
            if own is not None:
                retry = {"ref": ref, "key": None, "question": question, "source": own.get("source")}
                act = "fill" if score >= SAME and own.get("trusted", True) else "review"
                if _shape(retry, f, Answer(own["answer"], own.get("choose") or [],
                                           own.get("only_if_required", False)), act, None, facts):
                    decision = retry
        out.append(decision)
        if {"yes", "no"} <= _option_set(f.get("options")):
            parent, parent_asked = norm(str(decision.get("value") or "")) or None, question
    return _one_resume_box(fields, out)


_RESUME_WORDS = re.compile(r"\b(resume|résumé|cv|curriculum vitae)\b", re.I)
_NOT_RESUME_FILE = re.compile(r"\b(cover(ing)? letter|motivation letter|photo|picture|transcript|certificate|portfolio)\b", re.I)


def _one_resume_box(fields: list[dict[str, Any]], out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The resume goes in one upload box: the one that says resume / CV, else the first. A box read
    only as "Attach" can be the cover letter's (Greenhouse's new layout put the resume in both, 2026-12-23),
    and one whose words name another document never gets it."""
    boxes = [i for i, d in enumerate(out) if d.get("action") == "resume"]
    about = {i: " ".join(str(fields[i].get(k) or "") for k in ("label", "context", "name", "id")) for i in boxes}
    for i in boxes:
        if _NOT_RESUME_FILE.search(about[i]) and not _RESUME_WORDS.search(str(fields[i].get("label") or "")):
            out[i] = {**out[i], "action": "skip", "reason": "an upload for another document, not the resume"}
    boxes = [i for i in boxes if out[i].get("action") == "resume"]
    if len(boxes) > 1:
        keep = next((i for i in boxes if _RESUME_WORDS.search(about[i])), boxes[0])
        for i in boxes:
            if i != keep:
                out[i] = {**out[i], "action": "skip", "reason": "the resume goes in one upload box"}
    return out
