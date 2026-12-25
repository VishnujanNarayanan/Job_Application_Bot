"""Is a bot or an AI applying? Never answered by the bot: the job goes to the operator, by hand."""

import pytest

from src.autofill import who_applies
from src.autofill.who_applies import asks_who_applies


@pytest.mark.parametrize("q", [
    "Are you a robot?", "Are you a human or an AI?", "Are you an AI?", "Did you use AI tools to complete this application?",
    "Was this application submitted by an automated tool or bot?", "I confirm I am a real person and not a bot",
    "Did you use ChatGPT or another AI to write your answers?", "Were your responses generated using AI?",
    "Was AI used to complete this application?", "Did you use AI for this application?", "Did an AI fill in this form?",
    "Is this application being submitted by a person?", "Did you write these answers yourself, without AI?"])
def test_asked_who_is_applying(q: str) -> None:
    assert asks_who_applies(q)


@pytest.mark.parametrize("q", [
    "What is your experience using AI tools in software development?", "Have you built bots or AI agents?",
    "Do you use AI coding tools like Cursor or Copilot every day in your actual work?", "Are you an AI engineer with 2 years of experience?",
    "Do you consent to the use of AI in reviewing applications?", "Using AI capabilities, we analyze your application. Do you consent?", "Describe an application you built using AI", "Do you use AI tools at work?", "Do you use AI in your day to day work?",
    "How often do you use AI in your workflow?", "Have you used AI to build a web application?", "Did you complete a course in AI?",
    "What is your experience with automation, and how did you use it in this role?",
    "Which statement best describes how you use AI tools in your analytics work?"])
def test_ordinary_ai_questions_are_answered(q: str) -> None:
    assert not asks_who_applies(q)


def test_no_draft_is_made_for_it() -> None:
    from src.autoapply import drafts

    for q in ("Are you a robot?", "Did you use AI tools to complete this application?"):
        assert drafts.draft({"question": q, "options": ["Yes", "No"], "type": "radio"}, {}) is None


def test_no_rule_or_saved_answer_fills_it() -> None:
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form

    saved = {"key": "bot", "asks": ["are you a robot"], "answer": "No", "choose": ["No"], "source": "answers:bot", "trusted": True}
    fields = [{"ref": r, "label": q, "type": "radio", "options": ["Yes", "No"], "required": True}
              for r, q in (("a", "Are you a robot?"), ("b", "Did you use AI for this application?"))]
    assert [d["action"] for d in match_form(fields, Facts(values={}, answers=[saved]), {}, auto=True)] == ["unknown", "unknown"]


def test_the_ai_decides_and_is_asked_once(monkeypatch) -> None:
    said = {"Have you used AI in an application?": False, "Did software help with your submission, or a bot?": True}
    asked = []
    monkeypatch.setattr(who_applies, "_ask", lambda t: asked.append(t) or said[t])
    for _ in range(2):
        assert [asks_who_applies(q) for q in said] == [False, True]
    assert asked == list(said)
    assert not asks_who_applies("What is your notice period?") and len(asked) == 2  # nothing to decide: no call


def test_the_ai_overrules_the_patterns(monkeypatch) -> None:
    q = "Was AI used to complete this application?"
    assert asks_who_applies(q)  # no AI to be had: the patterns
    monkeypatch.setattr(who_applies, "_ask", lambda t: False)
    assert asks_who_applies(q, ask_ai=False)  # the operator's own browser never waits for it
    assert not asks_who_applies(q)
