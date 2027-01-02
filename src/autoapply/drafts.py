"""Suggested answers for the questions bot (#330).

A question with no saved answer still goes to the operator, but now with a suggestion
they can take in one tap. Nothing is saved, and no job is applied, until they tap.

How a suggestion is made:

* **Never** for what only the operator knows or what must not leave the laptop:
  demographics, pay, IDs and nationality, offers held, notice and last working
  day, conflict and legal declarations, broken fields (a note, an upload). Those
  are asked exactly as before.
* **Essay naming a tool the profile proves** (operator, 2026-12-15): "In <role or
  project>: <bullet as written>", the bullet carrying the most asked tools
  (comparable tools count). No LLM.
* **Anything else**: the free LLMs (Groq, gemini-free; never the paid key) get the
  question, the exact options the form showed (the same buttons Telegram shows),
  and only the relevant context: the closest saved answers, a few non-private
  profile facts, the work history, the bullets nearest the question, and for
  "why us" questions the advert. An answer to a list must be one of its options
  (checked here); with no support in the context there is no suggestion. Essays
  are 1-2 sentences, from the profile only.

Every suggestion carries its source ("bullet: ...", "saved answer: ...",
"profile", "advert"), shown to the operator under it.
"""

from __future__ import annotations

import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import structlog
import yaml
from pydantic import BaseModel, Field

from src.autofill.kinds import too_short
from src.autofill.settle import standing
from src.autofill.who_applies import FOR_THE_AI, asks_who_applies

log = structlog.get_logger()

ROOT = Path(__file__).resolve().parents[2]
PROFILE_YAML = ROOT / "master_profile.yaml"
FREE = ["groq", "gemini-free", "openrouter"]  # free tiers only, never the paid account (PR #147); OpenRouter (openrouter/free) last

# What the LLM never answers: facts only the operator holds, private data, declarations.
_NEVER = re.compile(
    r"\b(gender|pronoun|sex\b|sexual|orientation|race|racial|ethnic\w*|veteran|disabilit\w*|religio\w*|caste|"
    # Where the applicant was born: "City of Birth" (PwC, 2026-12-25) was guessed from the address.
    r"(city|town|place|country|state|region|territory|province|district) of birth|birth ?(place|city|country)|(were you|you were) born|"
    r"date of birth|\bage\b|national id|aadha?a?r|\bpan\b|passport|ssn|social security|nationality|citizenship|"
    # Another person's name or contact is never made up ("at least one past supervisor", Comcast 2026-12-25).
    r"(supervisor|manager|referee|reference)s?( s)? (full )?(name|email|contact|number|details)|name\b.{0,80}\b(supervisor|manager|referee|reference)s?|emergency contact|next of kin|"
    r"employee id|uan|username|user name|telegram|chess|email|e mail|phone|mobile|address|pin ?code|zip|"
    r"salary|ctc|cctc|ectc|compensation|bonus|stipend|pay\b|package|lpa|usd|inr|leaves?\b|encash\w*|"
    r"offers?\b|currently (working|employed)|employed (outside|elsewhere)|notice|last work\w* day|lwd|serving|"
    r"related to (anyone|someone|any|an)|relatives?|relationship with|family members?|their name|outside employment|consulting|business (interests|activities)|"
    r"moonlight\w*|post employment|obligation|non ?compete|non ?solicit|conflict of interest|criminal|convict\w*|"
    r"felony|lawsuit|litigation|background check|clearance|visa|sponsor\w*|work (permit|authori[sz]ation)|"
    r"right to work|accommodations?|referr\w*|referred|computer(?! (science|engineering|applications?|vision|systems?|related))|laptop|ram\b|ssd|post employment)\b", re.I)
# Of those, what no AI may work out either, however well it knows the applicant: who they are, how to reach them, pay, other
# people's names, the law. The rest (a visa, a relative, a contract, notice) is a saved fact in other words, and goes to the AI
# with the facts and the standing rules when no single fact fits (operator, 2027-01-01).
_HELD_BACK = re.compile(
    r"\b(gender|pronoun\w*|sex\b|sexual|orientation|race|racial|ethnic\w*|veteran|disabilit\w*|religio\w*|caste|"
    r"(city|town|place|country|state|region|territory|province|district) of birth|birth ?(place|city|country|day|date)|(were you|you were) born|"
    r"date of birth|\bage\b|national id|aadha?a?r|\bpan\b|passport|ssn|social security|"
    r"(supervisor|manager|referee|reference)s?( s)? (full )?(name|email|contact|number|details)|name\b.{0,80}\b(supervisor|manager|referee|reference|relative|employee)s?|"
    r"emergency contact|next of kin|their name|employee id|uan|username|user name|telegram|chess|email|e mail|phone|mobile|address|pin ?code|zip|"
    r"salary|ctc|cctc|ectc|cost to company|compensation|bonus|stipend|pay\b|package|lpa|usd|inr|encash\w*|"
    r"criminal|convict\w*|felony|lawsuit|litigation|clearance|accommodations?)\b", re.I)
# A follow-up ("If yes, please describe"): its parent question is not shown, so it is not guessed at.
_FOLLOW_UP = re.compile(r"^\W*(if (yes|so|no|applicable|any|other|you (have|are|answered|selected|chose)))\b|"
                        r"^\W*(please )?(provide|give|add|enter|specify)( us)?( with)?( any| the| more| further| additional)* (details?|explanation|information)( below| here)?\W*$|"
                        # One box of a date ("To month" got 6, the month the job began, Jabil 2026-12-25).
                        r"^\W*(from|to|start|end)( date)? (day|month|year|date)\W*$", re.I)
# The bullet answers "experience with X" asks, not "how would you design" or "how many years".
_EXPERIENCE = re.compile(r"\b(experience\w*|used|using|worked|work with|hands on|familiar\w*|proficien\w*|knowledge|exposure|expertise)\b", re.I)
_HOW_MANY = re.compile(r"\bhow (many|much|long)\b|\byears?\b", re.I)
_ESSAY_ASK = re.compile(
    r"^\s*(describe|tell|walk|explain|share|give|provide|briefly|please (describe|share|tell|explain)|"
    r"what (excites|interests|attracts|motivates|makes|aspect|experience|specific)|why\b|how (do|did|would|have)\b)",
    re.I)
_WHY_US = re.compile(r"\bwhy\b.*\b(join|work|interested|apply|us|company|role)\b|\bexcit\w*|\binterest\w* (you|in)\b|"
                     r"\battract\w*|\bmotivat\w*|\bfit for\b|\bright fit\b", re.I)


class Draft(BaseModel):
    """The LLM's reply."""

    can_answer: bool = Field(description="False when the context does not support an answer.")
    answer: str = Field(default="", description="The answer: for a list, exactly one option's text.")
    picks: list[str] = Field(default_factory=list, description="Several options, only for a tick-all question.")
    source: str = Field(default="", description="What in the context the answer comes from.")


def kind(q: dict[str, Any]) -> str | None:
    """"choice", "essay", "short" or None (never suggested)."""
    from src.autofill.matcher import pay_side

    text = q.get("question") or ""
    if q.get("note") or (q.get("type") or "") in ("file", "checkbox") or len(text.strip()) < 4:
        return None  # a broken field, an upload, a single consent box: code bugs or code rules
    from src.autofill.matcher import norm

    if _NEVER.search(text) or _NEVER.search(norm(text)) or _FOLLOW_UP.search(text) or pay_side(text):
        return None
    return _shape(q)


def _with_the_rules(q: dict[str, Any]) -> str | None:
    """How a question that :func:`kind` leaves alone is written by the AI after all, when no one saved fact answered it."""
    from src.autofill.matcher import norm, pay_side

    text = q.get("question") or ""
    if q.get("note") or (q.get("type") or "") in ("file", "checkbox") or len(text.strip()) < 8:
        return None
    if _HELD_BACK.search(text) or _HELD_BACK.search(norm(text)) or _FOLLOW_UP.search(text) or pay_side(text):
        return None
    return _shape(q)


def _shape(q: dict[str, Any]) -> str | None:
    """What kind of answer the box takes, or None where its options were not read right."""
    text = q.get("question") or ""
    opts = [str(o) for o in q.get("options") or [] if o]
    if opts:
        if len(set(opts)) < len(opts) or len(opts) == 1 and len(opts[0]) < 3:
            return None  # options read wrong (four "SVGs not supported by this browser."): a broken field
        letters = [o.strip(" .()").lower() for o in opts if re.fullmatch(r"\W*[A-Za-z]\W*", o)]
        if len(letters) >= 2 and not all(re.search(rf"(?<!\w){c}[).:]", text, re.I) for c in letters):
            return None  # "A" / "B" / "C", and the question doesn't say what each means
        return "choice"
    if (q.get("type") or "") in ("combobox", "select", "radio"):
        return None  # a list whose options weren't read: an answer could not be checked against it
    if (q.get("type") or "") == "textarea" or _ESSAY_ASK.search(text) or len(text) > 90:
        return "essay"
    return "short"


#: A question answered from this job or its place: true here, not on the next job.
_THIS_JOB = re.compile(
    r"\b(this|the|our|your) ([a-z]+ )?(job|role|position|opening|vacancy|opportunity|posting|advert\w*|requisition|location|office|site|"
    r"country|city|region|shift|team|hours|schedule)\b|\bappl(y|ying|ied) (for|to)\b|\brelevant\b|\brelocat\w*|\bcommut\w*|"
    r"\b(on ?site|on site|in office|hybrid|remote\w*|office|wfo|wfh|work from)\b|\b(work|working|job|office) (location|city|place|mode|model)s?\b|"
    r"\b(prefer\w*|desired|choice of|which|what) ([a-z]+ )?(location|office|site|branch|city to work)s?\b|\blocation prefer\w*|"
    r"\b(based|located|live|living|reside|residing|work|working) (in|near|within|from|out of|at) [a-z]|\bwithin \d+ (miles?|km|kilomet\w+)\b|"
    r"\b(shifts?|night|weekends?|time ?zone|working hours)\b", re.I)
_THIS_COMPANY = re.compile(r"\b(us|our|we)\b|\b(this|the|your) (company|organi[sz]ation|firm|employer|group|business)\b", re.I)


_NAMES_JOB = re.compile(r"\b(this|the|our) ([a-z]+ )?(job|role|position|opening|vacancy|opportunity|posting)\b")


def about_this_job(question: str) -> bool:
    """Whether a question to write about names the job itself ("the right fit for the position?"). Narrower than
    :func:`scope`: "relevant certifications" and "experience working remotely" are the same for every job."""
    from src.autofill.matcher import norm

    return bool(_NAMES_JOB.search(norm(question)))


def scope(question: str, answer: Any, job: dict[str, Any] | None = None, url: str = "") -> str:
    """How far an AI answer holds: "job" (it depends on the job or its place: "Preferred work
    location"), "company" (on who is asking), or "any" (every later form)."""
    from src.autofill.learn import company_scope
    from src.autofill.matcher import _IF_YES, ats_of, company_names, mask_company, norm

    job, n = job or {}, norm(question)
    if _IF_YES.match(n):
        return "job"  # "If yes, please explain": about another question on the next form
    role = norm(str(job.get("role") or ""))
    if _THIS_JOB.search(n) or (len(role) >= 5 and role in n):
        return "job"
    site = ats_of(url)
    names = company_names(job, site)
    said = " ".join(str(a) for a in (answer if isinstance(answer, list) else [answer]))
    if _THIS_COMPANY.search(n) or company_scope(question, job, site or "?") \
            or any(names and "company" in mask_company(t, names).split() and "company" not in norm(t).split() for t in (question, said)):
        return "company"
    return "any"


# ---------------------------------------------------------------- bullets (no LLM)

def _clean(text: str) -> str:
    return re.sub(r"\*\*|__", "", str(text or "")).strip()


@lru_cache(maxsize=1)
def bullets() -> tuple[tuple[str, str], ...]:
    """(heading, bullet) for every bullet in the profile, each text once."""
    try:
        profile = yaml.safe_load(PROFILE_YAML.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return ()
    out, seen = [], set()
    for entry in profile.get("work_experience") or []:
        for block in entry.get("role_blocks") or []:
            title = (block.get("entry_header") or "").split(",")[0].strip()
            head = f"my role as {title}" if " at " in title else f"my role at {entry.get('company')}"
            for b in block.get("bullets") or []:
                t = _clean(b.get("text") if isinstance(b, dict) else b)
                if t and t not in seen:
                    seen.add(t)
                    out.append((head, t))
    for entry in profile.get("projects") or []:
        for block in entry.get("role_blocks") or []:
            for b in block.get("bullets") or []:
                t = _clean(b.get("text") if isinstance(b, dict) else b)
                if t and t not in seen:
                    seen.add(t)
                    out.append((f"my project {entry.get('name')}", t))
    return tuple(out)


@lru_cache(maxsize=1)
def certifications() -> tuple[str, ...]:
    try:
        profile = yaml.safe_load(PROFILE_YAML.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return ()
    return tuple(str(c.get("name")) for c in profile.get("certifications") or [] if isinstance(c, dict) and c.get("name"))


def _tools(text: str, company: str = "") -> list[str]:
    from src.parsing.dictionary import Dictionary, scan_skills
    from src.parsing.employer import drop_employer

    from src.state import registry

    try:
        found = drop_employer(scan_skills(text, Dictionary.load()), company or None, text)
        # Only terms the registry labels a skill or tool: "change", "strategy" or "release" in a
        # question are words, and a bullet "proving" them answers nothing (#188 labels).
        return [t for t in found if registry.load().label(t) in (registry.APPROVE, registry.SENSE)]
    except Exception as exc:  # noqa: BLE001 - no tools found is the safe answer
        log.warning("drafts_tool_scan_failed", error=str(exc)[:200])
        return []


def _keys(tools: list[str]) -> set[str]:
    from src.scorer.comparable import comparables
    from src.scorer.keywords import canonical_key

    out = set()
    for t in tools:
        out.add(canonical_key(t))
        out.update(canonical_key(c) for c in comparables(t))
    return out


@lru_cache(maxsize=1)
def _bullet_keys() -> tuple[frozenset[str], ...]:
    from src.scorer.keywords import canonical_key

    return tuple(frozenset(canonical_key(t) for t in _tools(b)) for _, b in bullets())


def proven_skills(job_id: str, company: str = "", limit: int = 16) -> list[str]:
    """The advert's skills the operator's own bullets name, in the advert's order: for a form's
    "add your skills" box. The skill itself, never a comparable tool: this is a claim."""
    from src.scorer.keywords import canonical_key

    mine = frozenset().union(*_bullet_keys())
    out, seen = [], set()
    for t in _tools(advert([job_id]), company):
        k = canonical_key(t)
        if k in mine and k not in seen:
            seen.add(k)
            out.append(t)
    return out[:limit]


def bullet_answer(question: str, company: str = "") -> tuple[str, str] | None:
    """(answer, source) from the bullet proving the most asked tools; None if none proves one."""
    from src.scorer.keywords import canonical_key

    if not _EXPERIENCE.search(question) or _HOW_MANY.search(question):
        return None
    asked = _tools(question, company)
    if not asked:
        return None
    exact = {canonical_key(t) for t in asked}
    near = _keys(asked)
    best, score = None, (0, 0)
    for (head, text), keys in zip(bullets(), _bullet_keys(), strict=False):
        s = (len(exact & keys), len(near & keys))  # the asked tool itself beats a comparable one
        if s[1] and s > score:
            best, score = (head, text), s
    if best is None:
        return None
    head, text = best
    said = f"In {head}: {text}"
    if re.match(r"([A-Z][a-z]+ed|Built|Wrote|Led|Cut|Ran|Made|Set|Took|Kept|Grew|Drove)\b", text):
        said = f"In {head}, I {text[0].lower()}{text[1:]}"
    if not score[0]:  # only a comparable tool: said, or the answer never touches what was asked (Azure, answered with AWS, 2026-12-31)
        from src.scorer.comparable import comparables
        keys = {canonical_key(t) for t in _tools(text)}
        both = next(((t, c) for t in asked for c in comparables(t) if canonical_key(c) in keys), None)
        if both:
            said = f"My hands-on work is with {both[1]}, which is comparable to {both[0]}. {said}"
    return said, f"bullet ({', '.join(asked)})"


# ---------------------------------------------------------------- context for the LLM

_PRIVATE = {"email", "email_confirm", "phone", "phone_full", "phone_country_code", "address", "address_line1",
            "address_line2", "postal_code", "date_of_birth", "_expected_lpa", "first_name", "last_name",
            "full_name", "preferred_name", "prefix", "citizenship"}


def _facts_lines(facts: Any) -> list[str]:
    out = []
    for k, v in sorted(facts.values.items()):
        if k in _PRIVATE or k.startswith("_") or v in (None, "", []):
            continue
        out.append(f"- {k}: {v}")
    certs = certifications()
    if certs:
        out.append(f"- certifications held: {'; '.join(certs)}")
    for w in facts.values.get("_work") or []:
        out.append(f"- worked as {w.get('title')} at {w.get('company')}, {w.get('start')} to {w.get('end') or 'now'}")
    return out


def _saved_lines(q: dict[str, Any], facts: Any, n: int = 8) -> list[str]:
    from src.autofill.matcher import pay_side, question_score

    scored = []
    for a in facts.answers:
        if a.get("answer") in (None, "") or not a.get("asks"):
            continue
        ask = a["asks"][0]
        if _HELD_BACK.search(ask) or pay_side(ask):
            continue
        s = max(question_score(q["question"], x, q.get("options") or [], a.get("options") or []) for x in a["asks"])
        scored.append((s, ask, a["answer"]))
    scored.sort(key=lambda t: -t[0])
    return [f"- Q: {ask[:200]} -> A: {str(ans)[:300]}" for s, ask, ans in scored[:n] if s > 0.2]


def _near_bullets(q: dict[str, Any], advert: str, n: int = 12) -> list[str]:
    # The options count as much as the question: "which of IAM, CloudTrail... have you used?"
    # needs the bullets naming those tools, wherever they are.
    asked = q["question"] + "\n" + "\n".join(str(o) for o in q.get("options") or [])
    words = set(re.findall(r"[a-z]{4,}", (asked + " " + advert[:1500]).lower()))
    near = _keys(_tools(asked + "\n" + advert[:3000], q.get("company") or ""))
    ranked = []
    for (head, text), keys in zip(bullets(), _bullet_keys(), strict=False):
        s = 3 * len(near & keys) + len(words & set(re.findall(r"[a-z]{4,}", text.lower())))
        ranked.append((s, head, text))
    ranked.sort(key=lambda t: -t[0])
    return [f"- ({head}) {text}" for s, head, text in ranked[:n] if s > 0]


def advert(job_ids: list[str]) -> str:
    """The advert's text for the first of the jobs the database has, or ""."""
    try:
        from src.state.db import session_scope
        from src.state.models import AllJobs

        with session_scope() as db:
            for j in job_ids:
                row = db.get(AllJobs, j)
                if row is not None and row.jd_text:
                    return row.jd_text
    except Exception as exc:  # noqa: BLE001 - the advert only helps
        log.warning("drafts_advert_failed", error=str(exc)[:200])
    return ""


SYSTEM = """You draft answers to job application form questions for one candidate. The candidate reviews every draft before it is used.
Rules:
- Use ONLY the context given. Never invent employers, projects, numbers, years, certifications, tools or opinions the context does not show.
- The CANDIDATE'S STANDING RULES are their own decisions for every form: when one covers the question, answer by it, however the question is worded.
- If the context does not support an answer, set can_answer to false.
- If OPTIONS are given, "answer" must be copied exactly from one option (for a tick-all question, put every option that applies in "picks"). When no option says exactly what the context gives, pick the closest one.
- Consent, acknowledgement, agreement or permission (to a policy, terms, the use of AI or data in hiring, being contacted about jobs, a background check, a drug test, relocation within the posting's own country, working shifts the role names): the candidate is a willing applicant, so answer with the option that consents, agrees or says yes. These need no context; can_answer is true.
- A rating or level question: pick the level the profile's bullets and work history support, never higher.
- "Have you used / do you know / do you have experience with X?" for a skill or tool, as a Yes / No: Yes (the applicant's standing choice). Not for credentials, licences, degrees or employers: Yes only if the context shows them.
- Essays (any question wanting a sentence or more) are ALWAYS answered: can_answer true, 1-2 sentences, first person, plain, from the bullets and facts shown. An approach or design question: the approach their bullets show. "Why us / what excites you / what interests you": tie one thing in the advert to one thing in the profile. An opinion or personal question: a short, friendly, professional answer.
- If an essay asks about a technology (a language, framework or tool) the context does not show, say the applicant knows the basics and is learning it, then give the closest real experience ("I know the basics of Rust and I am learning it; my closest hands-on work is in Python, where I built ..."). Never claim projects, years or production use of it.
- A project ("my project ...") is personal work the candidate did alone, never a job. Say "I built ... as a personal project" and keep to what was built and measured. Never give it a team, a manager or senior, colleagues, stakeholders, customers, users it helped, an outage or an effect on a business, even where its bullet names who it is for ("a risk team", "support staff"). Such stories come only from the jobs and client work.
- Asked for a workplace story (a conflict, an incident, someone they convinced) that no job or client bullet tells: say it has not come up yet, then how they would handle it or the closest real thing. Never make one up, and never mention "my profile" or "the context".
- If it asks about a credential, an event or an experience the context does not show, say so honestly in a few words and give the closest real experience.
- Short answers: as short as the question allows.
- Write as the candidate would type it: everyday words, short sentences, one concrete detail, commas and full stops only (no dashes joining clauses, no list of three). Never restate the question, praise the company in general, or use "excited", "passionate", "leverage", "robust", "seamless", "aligns with", "proven track record", "I believe that", "furthermore" or "in conclusion".
- "source" names what you used: a saved answer, "bullets", "facts", "advert".
- can_answer is false for this: """ + FOR_THE_AI


#: What an AI writes and the candidate wouldn't (#397), each with the plain words that replace it when a second draft
#: still says it. "leverage" is the verb only: "operating leverage" is a term, and a question may be about it.
_AI_WORDS: tuple[tuple[str, str], ...] = (
    (r"\b(?:I am|I['’]m) (?:very |really |most |especially |so |particularly |truly )?(?:excited|thrilled|eager|delighted) to\b", "I want to"),
    (r"\b(?:I am|I['’]m) (?:very |really |most |especially |so |particularly |truly |deeply )?(?:excited|thrilled|passionate|enthusiastic) (?:about|by)\b", "I like"),
    (r"\bWhat (?:excites|thrills) me(?: the)?(?: most)?\b", "What I like"),
    (r"\bpassionate about\b", "interested in"),
    (r"\b(?:I|to|and|by|can|while) (leverag(?:e|ed|ing))\b", ""),
    (r"\b(?:utili[sz])(e|ed|ing)\b", r"us\1"),
    (r"\b(?:robust|seamless|cutting[- ]edge|holistic|world[- ]class) ", ""),
    (r"\bI (?:strongly |firmly |truly )?believe (?:that )?", ""),
    (r"\b(?:Furthermore|Moreover|Additionally|In conclusion|In summary|Overall), ?", ""),
    (r"\b(?:a|my) proven track record (?:of|in)\b", "experience"),
    (r"\b(?:aligns|align) (?:perfectly |closely |directly |well |strongly )*with\b", "fits"),
)
_AI_FORMS = tuple((re.compile(p, re.I), plain) for p, plain in _AI_WORDS)
_LEVERAGE = {"leverage": "use", "leveraged": "used", "leveraging": "using"}


def ai_words(text: str, question: str = "") -> list[str]:
    """The phrases in ``text`` that read as written by an AI; not those the question itself uses."""
    asked = question.lower()
    return [m.group(0).strip() for rx, _ in _AI_FORMS for m in rx.finditer(text) if m.group(0).strip().lower() not in asked]


def typed(text: str) -> str:
    """``text`` with the marks a keyboard has: no long dashes, curly quotes or special hyphens."""
    text = re.sub(r"[\u2010\u2011]", "-", text)
    text = re.sub(r"(?<=\d)\s?[\u2012\u2013\u2014]\s?(?=\d)", "-", text)   # "2021–2025"
    text = re.sub(r"\s*[\u2013\u2014]\s*", ", ", text)
    text = re.sub(r"[\u2018\u2019]", "'", re.sub(r"[\u201c\u201d]", '"', text))
    return re.sub(r"[\u00a0\u202f\u2009]", " ", text)


def plain_words(text: str, question: str = "") -> str:
    """``text`` with each AI phrase put plainly, for a second draft that still has one."""
    asked = question.lower()

    def swap(m: re.Match[str], plain: str) -> str:
        said = m.group(0)
        if said.strip().lower() in asked:
            return said
        if m.lastindex and m.group(1).lower() in _LEVERAGE:
            return said[: m.start(1) - m.start(0)] + _LEVERAGE[m.group(1).lower()]
        return m.expand(plain)

    # The article follows the word that is left: "a robust ETL job" -> "an ETL job".
    text = re.sub(r"\ba (?=(?:robust|seamless|cutting[- ]edge|holistic|world[- ]class) (?!one\b|eu)[aeio])", "an ", text, flags=re.I)
    for rx, plain in _AI_FORMS:
        text = rx.sub(lambda m, plain=plain: swap(m, plain), text)
    text = re.sub(r" {2,}", " ", text).strip()
    return re.sub(r"(^|[.!?] )([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)


def _prompt(q: dict[str, Any], job: dict[str, Any], facts: Any, ad: str, k: str) -> str:
    opts = [o for o in q.get("options") or [] if o and not str(o).lower().startswith("select")]
    parts = [f"QUESTION: {q['question']}",
             f"FORM TYPE: {q.get('type') or 'text'}" + ("  (several answers allowed)" if _multi(q) else "")]
    if q.get("section"):
        parts.append(f"WHERE IT IS ON THE FORM: under the heading {q['section']}. Read the question in that sense; "
                     "when it still isn't clear what is asked, can_answer is false.")
    if opts:
        parts.append("OPTIONS (answer must be exactly one of these):\n" + "\n".join(f"- {o}" for o in opts))
    parts.append(f"JOB: {job.get('role') or '?'} at {job.get('company') or q.get('company') or '?'}")
    saved = _saved_lines(q, facts)
    if saved:
        parts.append("THE CANDIDATE'S SAVED ANSWERS TO SIMILAR QUESTIONS:\n" + "\n".join(saved))
    parts.append("THE CANDIDATE'S STANDING RULES (they come before everything else here):\n" + "\n".join(f"- {x}" for x in standing(facts)))
    parts.append("PROFILE FACTS:\n" + "\n".join(_facts_lines(facts)))
    near = _near_bullets(q, ad)
    if near:
        parts.append("RESUME BULLETS (most relevant first):\n" + "\n".join(near))
    if q.get("refused"):
        r = q["refused"]
        parts.append(f"THE FORM REFUSED THESE ANSWERS: {', '.join(repr(t) for t in r['tried'])}. It said: {r['said']!r}. Give the same fact in a form "
                     "the box takes. Never change the fact to get past the form; when it can't be said that way, can_answer is false."
                     + (" The box takes only a whole number, as digits." if r.get("digits") else "")
                     + (f" At most {r['max_chars']} characters." if r.get("max_chars") else ""))
    if ad and (k == "essay" and _WHY_US.search(q["question"])):
        parts.append("THE ADVERT (start):\n" + ad[:2500])
    return "\n\n".join(parts)


def _multi(q: dict[str, Any]) -> bool:
    from src.autoapply.questions import is_multi

    return is_multi(q)


def _one_of(value: str, options: list[str]) -> str | None:
    """The option the answer names, as the form wrote it. Exact first, then by its words: a
    list may dress its options ("- Yes" / "- No", Greenhouse 2026-12-17: the LLM's "Yes" was
    dropped and the question came without a suggestion)."""
    from src.autofill.matcher import norm

    v = (value or "").strip().lower()
    for o in options:
        if o.strip().lower() == v:
            return o
    nv = norm(value or "")
    hits = [o for o in options if nv and norm(o) == nv]
    if len(hits) == 1:
        return hits[0]
    # The answer is how one option begins ("Yes" for JLL's "Yes, I consent to the use of AI on
    # this job application", 2026-12-18: the answer was dropped and the question asked).
    hits = [o for o in options if nv and norm(o).startswith(nv + " ")]
    return hits[0] if len(hits) == 1 else None


#: One entry each time no free AI answered at all (its limit, a fault): waiting may help, unlike a question it cannot answer.
OUTAGES: list[str] = []
#: When every free AI last said that its day's share is used up. It stays so for a while: no form waits for it.
SPENT: list[float] = []


def spent() -> bool:
    return bool(SPENT) and time.time() - SPENT[-1] < 600


def _llm(q: dict[str, Any], job: dict[str, Any], k: str) -> dict[str, Any] | None:
    from src.autofill.facts import load_facts
    from src.llm.client import LLMBudgetError, LLMError, complete, only_providers

    facts = load_facts()
    ad = advert(list(q.get("jobs") or []) + ([job["job_id"]] if job.get("job_id") else []))
    try:
        with only_providers(FREE):
            prompt = _prompt(q, job, facts, ad, k)
            got = complete(Draft, prompt, system=SYSTEM)
            named = [str(o) for o in q.get("options") or [] if o]
            if got.can_answer and named and not any(_one_of(x, named) for x in [*got.picks, got.answer]):
                # An answer, but none of the form's options: asked once more, told so, while the
                # form is still open (an answer it can't give stays unanswered).
                got = complete(Draft, f"{prompt}\n\nYour last answer, {got.answer[:120]!r}, is not one of the OPTIONS. "
                               "Reply with exactly one of them, or can_answer false.", system=SYSTEM)
    except LLMError as exc:
        OUTAGES.append(str(exc)[:80])
        if isinstance(exc, LLMBudgetError):
            SPENT.append(time.time())
        log.warning("drafts_llm_failed", id=q.get("id"), error=str(exc)[:200])
        return None
    if not got.can_answer and not (k == "essay" and (got.answer or "").strip()):
        return None  # an essay is always answered (operator, 2026-12-16); its text is kept
    opts = [str(o) for o in q.get("options") or [] if o]
    if opts and _multi(q):
        picks = [p for p in (_one_of(x, opts) for x in (got.picks or [got.answer])) if p]
        return {"answer": picks, "source": got.source or "llm", "by": "llm"} if picks else None
    if opts:
        pick = _one_of(got.answer, opts)
        return {"answer": pick, "source": got.source or "llm", "by": "llm"} if pick else None
    text = (got.answer or "").strip()
    if not text:
        return None
    text = typed(text)
    if why := too_short(q, text):
        try:
            with only_providers(FREE):
                again = complete(Draft, f"{prompt}\n\nYour last answer, {text!r}, is not enough: the question {why}. Answer every part of it "
                                 "in one or two sentences, from the facts only.", system=SYSTEM)
        except LLMError as exc:
            log.warning("drafts_llm_failed", id=q.get("id"), error=str(exc)[:200])
            return None
        text = typed((again.answer or "").strip()) if again.can_answer else ""
        if not text or too_short(q, text):
            return None
    found = ai_words(text, q["question"])
    if found:   # #397: said again once in plain words; what is left is put plainly by rule
        try:
            with only_providers(FREE):
                again = complete(Draft, f"{prompt}\n\nYour last answer was: {text}\nIt sounds written by an AI: "
                                 f"{', '.join(repr(w) for w in found[:6])}. Say the same thing in plain everyday words, "
                                 "without those phrases and without adding anything.", system=SYSTEM)
            if again.can_answer and (again.answer or "").strip():
                text = typed(again.answer.strip())
        except LLMError as exc:
            log.warning("drafts_reword_failed", id=q.get("id"), error=str(exc)[:200])
        if ai_words(text, q["question"]):
            text = plain_words(text, q["question"])
    if k == "essay":
        text = " ".join(re.split(r"(?<=[.!?])\s+", text)[:2])  # the operator's 1-2 sentences
    return {"answer": text, "source": got.source or "llm", "by": "llm"}


def about_a_yes(q: dict[str, Any], job: dict[str, Any] | None = None) -> str | None:
    """The question an "If yes, please explain" is about, when that was answered Yes on this form."""
    from src.autoapply.reader import follows
    from src.autofill.matcher import _IF_YES, norm

    text = q.get("question") or ""
    if q.get("note") or not _IF_YES.match(norm(text)):
        return None
    ids = [i for i in ((job or {}).get("job_id"), *(q.get("jobs") or [])) if i]
    return follows(text, ids[0]) if ids else None


def _bare_skill(q: dict[str, Any]) -> bool:
    """Whether the box's label is a skill's name and no more: "semantic modeling(OBIEE/OAC)", "MS Fabric"."""
    from src.autofill.matcher import _NOT_SKILL, norm

    text = norm(q.get("question") or "")
    return bool(text) and "?" not in q["question"] and len(text.split()) <= 9 and not _NOT_SKILL.search(text) \
        and not re.search(r"\b(certifi\w*|licen[cs]e\w*|degree|your|you|name|number|employer|company|rank\w*|rating\w*|score|url|link|profile|alert|jobs?|notice|privacy|salary|ctc|location|date)\b", text) and bool(_tools(q["question"]))


def draft(q: dict[str, Any], job: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """A suggestion for question ``q`` ({"answer", "source", "by"}), or None to ask plainly."""
    job = job or {}
    if q.get("options"):
        from src.autofill.matcher import real_options

        q = {**q, "options": real_options(q["options"])}
    if re.fullmatch(r"\W*((short|your|a|brief) )*bio(graphy)?\W*", q.get("question") or "", re.I) and not q.get("options"):
        q = {**q, "question": "Write a short professional bio: who you are and what you do"}  # three letters were taken for a broken label (2027-01-01)
    if asks_who_applies(q.get("question") or ""):
        return None  # is a bot or an AI applying: only the operator says
    from src.autofill.answering import starts_soon
    from src.autofill.facts import load_facts

    if soon := starts_soon(q, load_facts()):
        return {"answer": soon, "source": "answers:start_immediately", "by": "llm"}
    got = _draft(q, job)
    if got and re.fullmatch(r"\W*no\W*", str(got.get("answer")), re.I) and _bare_skill(q):
        # A skill is always Yes (operator); the AI wrote "No" under "semantic modeling(OBIEE/OAC)" (2026-12-29).
        yes = _one_of("Yes", [str(o) for o in q["options"]]) if q.get("options") else "Yes"
        return {**got, "answer": yes} if yes else None
    return got


def _draft(q: dict[str, Any], job: dict[str, Any]) -> dict[str, Any] | None:
    if about := about_a_yes(q, job):
        # Explained by the AI from the profile (operator, 2026-12-28), with the question it is about before it.
        # A name, a visa, an agreement (_NEVER) is still nobody's to make up.
        from src.autofill.matcher import norm

        rest = re.sub(r"^\W*if [^,:]{0,60}[,:]\s*", "", q["question"], count=1, flags=re.I).strip()
        full = f"{about} My answer: Yes. Now answer only this: {rest or 'please explain'}"
        if _NEVER.search(full) or _NEVER.search(norm(full)):
            return None
        try:
            got = _llm({**q, "question": full}, job, "choice" if q.get("options") else "essay")
        except Exception as exc:  # noqa: BLE001 - only a plain question then
            log.warning("drafts_failed", id=q.get("id"), error=str(exc)[:200])
            return None
        return {**got, "follows": about} if got else None
    k = kind(q)
    if k is None:
        # Never made up; but asked for a fact that is saved, in other words, it is that fact.
        try:
            from src.autoapply import known_facts

            got = known_facts.answer(q, job)
        except Exception as exc:  # noqa: BLE001 - the AI that writes answers may still know
            log.warning("known_facts_failed", id=q.get("id"), error=str(exc)[:200])
            got = None
        k = _with_the_rules(q)
        if k is None or got and not too_short(q, got.get("answer")):
            return got
    if k == "essay":
        got = bullet_answer(q["question"], str(job.get("company") or q.get("company") or ""))
        if got:
            return {"answer": got[0], "source": got[1], "by": "bullet"}
    try:
        return _llm(q, job, k)
    except Exception as exc:  # noqa: BLE001 - a failed draft is only a plain question
        log.warning("drafts_failed", id=q.get("id"), error=str(exc)[:200])
        return None
