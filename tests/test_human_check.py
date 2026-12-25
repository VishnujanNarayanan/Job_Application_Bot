"""Is a bot or an AI applying? Never answered by the bot: the job goes to the operator, by hand."""

import pytest

from src.atsapply.sites import HUMAN_CHECK


@pytest.mark.parametrize("q", [
    "Are you a robot?", "Are you a human or an AI?", "Are you an AI?", "Did you use AI tools to complete this application?",
    "Was this application submitted by an automated tool or bot?", "I confirm I am a real person and not a bot",
    "Did you use ChatGPT or another AI to write your answers?", "Were your responses generated using AI?"])
def test_asked_who_is_applying(q: str) -> None:
    assert HUMAN_CHECK.search(q)


@pytest.mark.parametrize("q", [
    "What is your experience using AI tools in software development?", "Have you built bots or AI agents?",
    "Do you use AI coding tools like Cursor or Copilot every day in your actual work?", "Are you an AI engineer with 2 years of experience?",
    "Do you consent to the use of AI in reviewing applications?", "Using AI capabilities, we analyze your application. Do you consent?", "Describe an application you built using AI",
    "Which statement best describes how you use AI tools in your analytics work?"])
def test_ordinary_ai_questions_are_answered(q: str) -> None:
    assert not HUMAN_CHECK.search(q)


def test_no_draft_is_made_for_it() -> None:
    from src.autoapply import drafts

    for q in ("Are you a robot?", "Did you use AI tools to complete this application?"):
        assert drafts.draft({"question": q, "options": ["Yes", "No"], "type": "radio"}, {}) is None
