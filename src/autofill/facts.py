"""What the autofill knows about the operator, and where each fact comes from.

Facts already in the codebase are never typed twice:

    master_profile.json   name, email, phone, location, GitHub, LinkedIn,
                          certificates link, current employer and title (the
                          ``employment`` entry still ``present``), education
    config.yaml           portfolio URL, years of experience, relocation
    data/ats_answers.yaml everything else: salary, notice period, work
                          authorisation, survey answers... (gitignored: this
                          repo is public, so no answer may live in it)

The answers file is the operator's. Code only ever APPENDS to it (new questions
under ``unanswered:``), so their comments and layout survive; see :mod:`.bank`.

What the operator types into a form and submits is kept apart, in
``data/ats_learned.yaml`` (gitignored, rewritten by code; see :mod:`.learn`).
A learned answer either answers a new question or replaces one from the
answers file (``replaces:``). It is outlined for checking until it has been
submitted unchanged twice.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.config import settings

_ROOT = Path(__file__).resolve().parents[2]
PROFILE_JSON = _ROOT / "master_profile.json"
ANSWERS_PATH = _ROOT / "data" / "ats_answers.yaml"
# JAB_LEARNED gives a practice run its own copy, so its guesses never reach the live bots' file.
LEARNED_PATH = Path(os.environ.get("JAB_LEARNED") or _ROOT / "data" / "ats_learned.yaml")
#: Rules the operator confirmed once on Telegram ("keep" its guess, #290): the bots fill them
#: without asking again (salary from the CTC rule, work rights with no country named, ...).
CONFIRMED_PATH = _ROOT / "data" / "ats_confirmed.yaml"


def confirmed_rules() -> set[str]:
    try:
        data = yaml.safe_load(CONFIRMED_PATH.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return set()
    return {str(k) for k in data.get("rules") or []}


def confirm_rule(key: str) -> None:
    rules = sorted(confirmed_rules() | {key})
    CONFIRMED_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIRMED_PATH.with_suffix(".part")
    tmp.write_text(yaml.safe_dump({"rules": rules}, sort_keys=False))
    tmp.replace(CONFIRMED_PATH)
#: Submitted unchanged this many times, a learned answer is filled without an outline.
TRUSTED_AFTER = 2
#: The operator's "Leave it empty" on the questions bot: an optional question left blank (#290).
LEAVE_EMPTY = "(leave empty)"


@dataclass
class Salary:
    """CTC in LPA. ``expected_min`` is a floor, never a target."""

    current: float | None = None
    expected_min: float | None = None
    #: The expected salary asked for in US dollars is this many times the rupee one (operator, 2026-12-25).
    usd_times: float = 1.0

    def expected(self, advert_min: float | None, advert_max: float | None) -> float | None:
        """Expected CTC for one advert: the middle of its range, never below the floor.

        Only a stated range has a middle. A lone lower bound ("8+ LPA") is taken as
        it is; a lone upper bound ("up to 20 LPA") says nothing about where the
        band sits, so the floor stands.
        """
        if advert_min and advert_max and advert_max >= advert_min:
            target = (advert_min + advert_max) / 2
        elif advert_min and not advert_max:
            target = advert_min
        else:
            target = None
        candidates = [v for v in (target, self.expected_min) if v]
        return max(candidates) if candidates else None


@dataclass
class Facts:
    """Every answer the autofill can give, keyed as in config/ats_fields.yaml."""

    values: dict[str, Any] = field(default_factory=dict)
    salary: Salary = field(default_factory=Salary)
    #: Operator answers keyed by field key, plus free-form ones matched on wording:
    #: each ``{"key", "asks", "answer", "choose", "only_if_required", "options",
    #: "company", "source", "trusted"}``. ``answer`` None: asked, not answered yet.
    answers: list[dict[str, Any]] = field(default_factory=list)


def _split_name(full: str) -> tuple[str, str]:
    parts = full.split()
    if len(parts) < 2:
        return full, ""
    return " ".join(parts[:-1]), parts[-1]


def _split_phone(phone: str) -> tuple[str, str]:
    """("+91", national digits) from "+91-98xx-xxx-xxx"; ("", digits) when no code."""
    m = re.match(r"^\s*\+(\d{1,3})[\s\-().]*(.*)$", phone or "")
    if not m:
        return "", re.sub(r"\D", "", phone or "")
    return f"+{m.group(1)}", re.sub(r"\D", "", m.group(2))


def _year(text: str) -> str:
    years = re.findall(r"(?:19|20)\d{2}", text or "")
    return years[-1] if years else ""


def _degree_parts(degree: str) -> tuple[str, str]:
    """("B.Tech", "Computer Science (Big Data)") from "B.Tech in Computer Science (Big Data)"."""
    head, sep, tail = (degree or "").partition(" in ")
    return (head.strip(), tail.strip()) if sep else (degree.strip(), "")


def profile_facts(profile: dict[str, Any]) -> dict[str, Any]:
    """Facts from the canonical profile JSON and config.yaml."""
    personal = profile.get("personal") or {}
    out: dict[str, Any] = {}
    name = personal.get("name") or settings.operator.full_name
    out["full_name"] = name
    out["first_name"], out["last_name"] = _split_name(name)
    if personal.get("email"):
        out["email"] = out["email_confirm"] = personal["email"]
    if personal.get("phone"):
        code, national = _split_phone(personal["phone"])
        out["phone"] = national or personal["phone"]
        out["phone_full"] = personal["phone"]
        if code:
            out["phone_country_code"] = code
    loc = personal.get("location") or ""
    if loc:
        out["location"] = loc
        bits = [b.strip() for b in loc.split(",") if b.strip()]
        if bits:
            out["city"] = bits[0]
        if len(bits) >= 3:
            out["state"] = bits[1]
        if len(bits) >= 2:
            out["country"] = bits[-1]
    for key in ("linkedin", "github"):
        if personal.get(key):
            out[key] = personal[key]
    if personal.get("certificates_link"):
        out["certificates"] = personal["certificates_link"]
    header = settings.operator.get("resume_header") or {}
    portfolio = header.get("portfolio_url") if hasattr(header, "get") else None
    portfolio = portfolio or personal.get("portfolio")
    if portfolio:
        out["portfolio"] = portfolio
    years = settings.operator.get("years_experience")
    if years is not None:
        # Whole years, rounded up, on every form (1.5 is 2; none is 0).
        import math

        out["years_experience"] = math.ceil(float(years))

    current = [w for w in profile.get("work_experience") or []
               if w.get("employment_type", "employment") == "employment"
               and str(w.get("end_date", "")).lower() == "present"]
    if current:
        out["current_company"] = current[0].get("company")
        out["current_title"] = current[0].get("actual_title")

    education = profile.get("education") or []
    if education:
        # Listed newest first in the profile; the first is the highest degree.
        top = education[0]
        out["degree"], study = _degree_parts(top.get("degree", ""))
        out["degree_full"] = top.get("degree", "")
        if study:
            out["field_of_study"] = study
        out["university"] = top.get("institution")
        if _year(top.get("dates", "")):
            out["graduation_year"] = _year(top.get("dates", ""))
            end = _ym(re.split(r"\s+[-–]\s+", str(top["dates"]).strip())[-1])
            if end and end[1]:
                out["graduation_month"] = f"{end[1]:02d}/{end[0]}"

    if settings.get("relocation", {}).get("enabled"):
        out["willing_to_relocate"] = "Yes"
    out["_work"] = work_entries(profile)
    out["_employers"] = employers(profile)
    out["_education"] = education_entries(profile)
    out["_certificates"] = [str(c.get("name") or "") for c in profile.get("certifications") or [] if isinstance(c, dict)]
    return {k: v for k, v in out.items() if v not in (None, "")}


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _ym(text: Any) -> tuple[int, int | None] | None:
    """(year, month) from "2025-06", "Jun 2025", "2025"; None for "present" or nothing."""
    t = str(text or "").strip().lower()
    if m := re.fullmatch(r"((?:19|20)\d{2})-(\d{1,2})(?:-\d{1,2})?", t):
        return int(m.group(1)), int(m.group(2))
    if m := re.fullmatch(r"([a-z]{3})[a-z]*\.?\s+((?:19|20)\d{2})", t):
        return int(m.group(2)), _MONTHS.get(m.group(1))
    if m := re.fullmatch(r"(?:19|20)\d{2}", t):
        return int(t), None
    return None


def _bullets(entry: dict[str, Any], most: int = 4) -> list[str]:
    """The first bullets of a job as the profile has them, word for word."""
    blocks = entry.get("role_blocks") or []
    texts = [str(b.get("text") or "") for b in (blocks[0].get("bullets") or [] if blocks else []) if isinstance(b, dict)]
    return [t for t in (re.sub(r"\*\*|__", "", t).strip() for t in texts) if t][:most]


def work_entries(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Jobs with dates, newest first: what a form's "Work Experience 1, 2..." asks for."""
    rows = []
    for w in profile.get("work_experience") or []:
        start = _ym(w.get("start_date"))
        if start is None:
            continue
        current = str(w.get("end_date", "")).strip().lower() == "present"
        location = str(w.get("location") or "")
        rows.append({"title": w.get("actual_title") or "", "company": w.get("company") or "",
                     "location": "" if location.lower() in ("none", "") else location,
                     "start": start, "end": None if current else _ym(w.get("end_date")), "current": current,
                     "bullets": _bullets(w)})
    rows.sort(key=lambda r: (r["current"], r["end"] or (9999, 12), r["start"]), reverse=True)
    return rows


#: An entry's name that is no company: work done alone.
_NO_COMPANY = re.compile(r"(independent|freelanc\w*|self[ -]?employed|consultant|various|confidential|stealth)"
                         r"( (contractor|consultant|consulting|developer|engineer|work|clients?|projects?|startup))?", re.I)


def employers(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Every company the profile names as an employer or client, dated or not, and whether it is the
    current one: "have you ever been employed by ...?" is asked about all of them."""
    out = []
    for w in profile.get("work_experience") or []:
        name = re.sub(r"\s*\([^)]*\)", "", str(w.get("company") or "")).strip()
        if name and not _NO_COMPANY.fullmatch(name):
            out.append({"company": name, "current": str(w.get("end_date", "")).strip().lower() == "present"})
    return out


def education_entries(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Education as listed in the profile (highest first), with start and end."""
    rows = []
    for e in profile.get("education") or []:
        parts = [p.strip() for p in re.split(r"\s+[-–]\s+", str(e.get("dates") or "")) if p.strip()]
        degree, study = _degree_parts(e.get("degree", ""))
        rows.append({"institution": e.get("institution") or "", "degree": degree, "degree_full": e.get("degree", ""),
                     "field": study, "score": e.get("score") or "",
                     "start": _ym(parts[0]) if parts else None, "end": _ym(parts[-1]) if len(parts) > 1 else None})
    return rows


def load_answers_file(path: Path = ANSWERS_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def load_learned(path: Path = LEARNED_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = data.get("learned") if isinstance(data, dict) else None
    return [r for r in rows or [] if isinstance(r, dict) and r.get("id")]


def same_question(a: str, b: str) -> bool:
    """Whether two wordings share most of their words, both ways: one inside a longer one is another question."""
    x, y = (set(re.findall(r"[a-z0-9]+", re.sub(r"\([^)]*\)", " ", t.lower()))) for t in (a, b))
    return a.strip().lower() == b.strip().lower() or bool(x and y) and len(x & y) / len(x | y) >= 0.6


def _entry(key: str | None, asks: list[str], raw: dict[str, Any], source: str) -> dict[str, Any]:
    return {"key": key, "asks": [a for a in asks if a], "answer": raw.get("answer"),
            "choose": list(raw.get("choose") or []), "only_if_required": bool(raw.get("only_if_required")),
            "options": list(raw.get("options") or []), "company": raw.get("company"),
            "source": source, "trusted": True, "asked": bool(raw.get("asked")),
            "by": raw.get("by"),  # who wrote it: "llm" / "bullet" is the bot, None the operator
            "company_name": raw.get("company_name"), "not": [n for n in raw.get("not") or [] if n],
            "this_job": _for_one_job(raw)}


def _for_one_job(raw: dict[str, Any]) -> bool:
    """An essay the AI wrote about one job ("What gets you excited about this role?"): true of that job only."""
    from src.autoapply.drafts import about_this_job

    answer = raw.get("answer")
    return raw.get("by") == "llm" and isinstance(answer, str) and len(answer.split()) > 12 and about_this_job(str(raw.get("ask") or ""))


def load_facts(profile_path: Path = PROFILE_JSON, answers_path: Path = ANSWERS_PATH,
               learned_path: Path | None = None) -> Facts:
    """All facts, read fresh on every call so an edit to any file applies at once."""
    profile = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.exists() else {}
    values = profile_facts(profile)
    data = load_answers_file(answers_path)
    if learned_path is None:
        learned_path = LEARNED_PATH if os.environ.get("JAB_LEARNED") else answers_path.with_name(LEARNED_PATH.name)

    salary_cfg = data.get("salary") or {}
    salary = Salary(current=salary_cfg.get("current_ctc_lpa"),
                    expected_min=salary_cfg.get("expected_min_lpa"),
                    usd_times=float(salary_cfg.get("expected_usd_times") or 1))
    if salary_cfg.get("expected_min_lpa") is not None:
        values["_expected_lpa"] = float(salary_cfg["expected_min_lpa"])  # "ECTC upto 32 LPA?" questions

    answers: list[dict[str, Any]] = []
    for key, entry in (data.get("answers") or {}).items():
        if isinstance(entry, dict):
            answers.append(_entry(key, list(entry.get("asks") or []), entry, f"answers:{key}"))
        elif entry is not None:
            # Shorthand `key: value` overrides a profile fact ("city: Bengaluru").
            values[key] = entry
    for entry in data.get("unanswered") or []:
        if isinstance(entry, dict) and entry.get("ask"):
            answers.append(_entry(None, [entry["ask"]], entry, f"unanswered:{entry['ask']}"))

    by_source = {a["source"]: a for a in answers}
    for row in load_learned(learned_path):
        trusted = int(row.get("confirms") or 0) >= TRUSTED_AFTER
        target = by_source.get(row.get("replaces") or "")
        # Linked to an unanswered question that only shares some words with it, it answers its own question
        # alone: GitLab's "... a visa to remain in your current location?" was linked to "Current Location:",
        # and eight applications said their location was "No" (2026-12-15 to 12-23).
        if target is not None and str(row.get("replaces")).startswith("unanswered:") and not same_question(
                str(row.get("ask") or ""), str(row["replaces"]).split(":", 1)[1]):
            target = None
        # Kept for one company, it stays an entry of its own: written over the unanswered question it lost its company.
        if target is not None and row.get("company") and str(row.get("replaces")).startswith("unanswered:"):
            target = None
        if target is not None:
            # A correction typed into a form beats what the answers file says.
            # The operator's own answer on the questions bot stays theirs: it is never a doubt
            # again (#290; dropping this flag re-asked every answer given for a new question).
            # The wording the operator answered is a wording of this question too.
            if row.get("ask") and row["ask"] not in target["asks"]:
                target["asks"] = [*target["asks"], row["ask"]]
            target.update(answer=row.get("answer"), choose=[], only_if_required=False,
                          source=f"learned:{row['id']}", trusted=trusted,
                          asked=bool(row.get("asked")) or bool(target.get("asked")),
                          by=row.get("by"), this_job=_for_one_job(row),
                          options=list(row.get("options") or target.get("options") or []),
                          company_name=row.get("company_name") or target.get("company_name"))
            continue
        if row.get("ask") and row.get("answer") is not None:
            entry = _entry(None, [row["ask"]], row, f"learned:{row['id']}")
            entry["trusted"] = trusted
            answers.append(entry)
    return Facts(values=values, salary=salary, answers=answers)
