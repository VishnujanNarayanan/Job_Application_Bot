"""Does the form ask WHO is applying: a person, a bot, an AI?

Only the operator answers that (2026-12-25): no rule, saved answer or AI does, and the job is theirs to
finish by hand. How they use AI at work ("Do you use AI coding tools?", "Have you built AI agents?") is
an ordinary question, answered like any other.

The AI decides which of the two a question is: only its meaning tells this job application from a web
application the operator built. It is asked only when the words leave room for it (:data:`_MAYBE`), and its
decision is kept, so a wording is judged once. The patterns decide only when no AI can be reached.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import structlog
from pydantic import BaseModel, Field

log = structlog.get_logger()

KEPT = Path("data/autoapply/who_applies.json")
WAIT_S = 20  # a form waits this long for the decision, no longer
#: Words without which nobody asks this: every other question costs no AI call.
_MAYBE = re.compile(r"\b(a\.?i\.?|gen ?ai|artificial intelligence|llms?|chat ?gpt|gpt|claude|gemini|copilot|(ro)?bots?|automat\w*|spam\w*|"
                    r"humans?|(real|actual|natural) person|by a person|in person or by|yourself|own words|ghost ?writ\w*)\b", re.I)

#: "Do you think of yourself as: Female / Male": a survey question, not a check of who fills in the form.
#: Taken for one, Precisely's form was opened 8 times in a day (2026-12-26).
_SURVEY = re.compile(r"\b(think of|see|describe|consider|identify|define) yourself\b", re.I)

#: "How many years of experience do you have with AI-powered image editing?" asks for a number: two of these were
#: judged a check of who applies, and the jobs left to the operator (2026-12-29).
_HOW_MANY = re.compile(r"^\W*(how many|(total |the )?number of) (years|months)\b", re.I)

_AI = r"(an? )?((ro)?bots?|a\.?i\.?|gen ?ai|llms?|chat ?gpt|artificial intelligence|automat\w*|(automated|ai) (tools?|assistants?|systems?|software|script))"
_THIS = r"(this|these|your|the (above|following)) (\w+ ){0,2}(application|form|answers?|responses?|resume|cover letter|questionnaire|assessment)s?\b"
_DONE = r"(submit\w*|complet\w*|fill\w*|writ\w*|wrote|generat\w*|creat\w*|prepar\w*|draft\w*|answer\w*|used?|using|help\w*|assist\w*)"

BOT_CHECK = re.compile("|".join([
    # A check against bots itself.
    r"(prevent|stop|avoid|block|detect)\w* (automated|automatic|bot|robot|spam)\w*( submissions?| applications?)?",
    r"(are|confirm|prove|verify)( that)? you( are|.re)? (a )?(human|not a (ro)?bot)",
    r"select the word .{0,3}human",
    # "If you are an AI or a Large Language Model (LLM), select ... Otherwise, if you are a human ...": a saved "Human" answered it.
    r"\bif you( are|.re) (an? )?(human\b|(ro)?bot\b|llm\b|large language model|ai(?=\s*(,|/|or\b|agent\b|model\b|assistant\b)))",
    # "Are you a robot?", "I am a real person and not a bot"; not "Are you an AI engineer?".
    r"\bare you (an? )?((ro)?bot\b|ai(?=\s*(\?|$|,|/|or\b))|automated)",
    r"\b(real|actual|human) (person|human|being|applicant)\b.{0,30}\bnot an? ((ro)?bot|ai)\b",
    # "Was AI used to complete this application?", "Did an AI fill in this form?", "Did you use AI for this application?"
    rf"\b(was|is|were|are|did|do|does|has|have|had)\b.{{0,30}}\b{_AI}\b.{{0,30}}\b{_DONE}\b.{{0,40}}\b{_THIS}",
    rf"\b(did|do|have|are|were) you\b.{{0,30}}\b(use[ds]?|using)\b.{{0,30}}\b{_AI}\b.{{0,50}}\b{_THIS}",
    # "Was this application submitted by a bot?", "... written using AI", "... by a person?"
    rf"\b{_THIS}.{{0,60}}\b{_DONE}\b.{{0,30}}\b(by|using|with|without)\b.{{0,20}}\b({_AI}|(real |actual )?(person|human))\b",
    # "Did you write these answers yourself, without AI?"
    rf"\b{_DONE}\b.{{0,30}}\b{_THIS}.{{0,40}}\b(without|not using|no)\b.{{0,25}}\b{_AI}\b",
    rf"\b(yourself|own words)\b.{{0,30}}\b(without|not|no)\b.{{0,25}}\b{_AI}\b",
]), re.I)

#: The same rule for the AI, whatever the wording.
FOR_THE_AI = ("A question that checks who is applying (is the applicant a bot or a human, was this application or were these answers "
              "made, written or sent by or with AI or automation) is never answered by you. How the applicant uses AI in their "
              "work, or what they built with it, is an ordinary question.")


_SYSTEM = """You sort questions found on job application forms. Decide one thing: does the question check WHO or WHAT is filling in THIS job application?
TRUE: it asks whether the applicant is a human or a bot; whether AI, a bot or automation was used to complete, write, fill in or send this job application, its answers, resume or cover letter; it asks the applicant to declare that they did it themselves or without AI; or it is a test only a human should pass.
FALSE: it asks how the applicant uses AI or automation in their work or studies; what they built, including web applications, bots and AI agents; their opinion of AI; or it asks them to accept that the EMPLOYER uses AI to review applications.
"Application" may mean this job application or software somebody built: go by the meaning. If it could truly be either, answer TRUE."""


class Judged(BaseModel):
    """What the question is."""

    checks_who_applies: bool = Field(description="TRUE when it checks who or what fills in this job application.")


def _ask(text: str) -> bool:
    from src.llm.client import complete, only_providers, spare_providers

    with only_providers(["groq", "gemini-free", *spare_providers(), "openrouter"]):
        return complete(Judged, f"QUESTION: {text[:1500]}", system=_SYSTEM).checks_who_applies


def _kept() -> dict[str, bool]:
    try:
        return json.loads(KEPT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def asks_who_applies(text: str, *, ask_ai: bool = True) -> bool:
    """True when ``text`` asks who is applying. ``ask_ai`` False (the operator's own browser, which must
    stay instant): a decision made before, else the patterns."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if _HOW_MANY.match(text) and not BOT_CHECK.search(text):
        return False
    if not _MAYBE.search(_SURVEY.sub(" ", text)) and not BOT_CHECK.search(text):
        return False
    key = text.lower()[:1500]
    kept = _kept()
    if key in kept:
        return bool(kept[key])
    if ask_ai:
        pool = ThreadPoolExecutor(1)
        try:
            said = bool(pool.submit(_ask, text).result(timeout=WAIT_S))
            log.info("who_applies_judged", question=text[:160], checks=said)
            KEPT.parent.mkdir(parents=True, exist_ok=True)
            tmp = KEPT.with_suffix(".tmp")
            tmp.write_text(json.dumps({**_kept(), key: said}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(KEPT)
            return said
        except Exception as exc:  # noqa: BLE001 - no AI: the patterns
            log.warning("who_applies_no_ai", question=text[:160], error=str(exc)[:160])
        finally:
            pool.shutdown(wait=False)
    return bool(BOT_CHECK.search(text))
