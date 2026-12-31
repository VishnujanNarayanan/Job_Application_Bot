"""A start within a named time is Yes when joining at once is; a skill's bare name is never answered No (#443)."""
import pytest

from src.autoapply import drafts
from src.autofill import answering
from src.autofill.facts import Facts
from src.autofill.reading import Label


def facts(start="Yes"):
    saved = {"key": "start_immediately", "asks": ["Can you start immediately?"], "answer": start, "trusted": True, "source": "answers:start_immediately"}
    return Facts(values={"notice_days": 20}, answers=[saved] if start else [])


@pytest.mark.parametrize("question", [
    "Would you be able to start the new role within the next 1\u20132 weeks?", "Are you available to join within 15 days?",
    "Can you join in 30 days?", "Can you start immediately?", "Are you available to join within 30 days if selected?".replace(" if selected", "")])
def test_starting_within_a_time_is_yes(question):
    assert answering.starts_soon({"label": question, "options": ["Yes", "No"]}, facts()) == "Yes"


@pytest.mark.parametrize("question", [
    "Is your notice period less than 2 weeks?", "How soon can you join us, in days?", "Have you worked in the last 2 weeks?",
    "Are you unable to start within 2 weeks?", "When can you start?", "Available To Join (in days)",
    "Will you require sponsorship (visa / work permit) before joining or within 12 months of joining?", "Do you have experience starting projects in 2 weeks?"])
def test_other_questions_are_left_alone(question):
    assert answering.starts_soon({"label": question, "options": ["Yes", "No"]}, facts()) is None


def test_nothing_is_made_up_without_the_saved_answer():
    question = {"label": "Can you start within 2 weeks?", "options": ["Yes", "No"]}
    assert answering.starts_soon(question, facts(None)) is None
    assert answering.starts_soon(question, facts("No")) is None


def test_the_reading_and_the_draft_both_use_it(monkeypatch):
    f = {"label": "Can you start within 2 weeks?", "type": "radio", "options": ["Yes", "No"]}
    assert answering.answer(Label(fact="notice_days", number=2, unit="weeks"), f, facts()).value == "Yes"
    monkeypatch.setattr("src.autofill.facts.load_facts", facts)
    monkeypatch.setattr(drafts, "asks_who_applies", lambda q: False)
    monkeypatch.setattr(drafts, "_llm", lambda *a: pytest.fail("no AI is needed"))
    assert drafts.draft({"question": f["label"], "options": f["options"], "type": "radio"})["answer"] == "Yes"


@pytest.mark.parametrize("question,tools,want", [
    ("semantic modeling(OBIEE/OAC)", ["semantic modeling"], "Yes"), ("Security clearance", [], "No"),
    ("AWS certification", ["AWS"], "No"), ("JEE Advanced Rank", ["Advanced"], "No"),
    ("Set alert for similar jobs as Python Developer", ["Python"], "No"), ("Have you been employed by Snowflake?", ["Snowflake"], "No")])
def test_a_bare_skill_is_never_no(monkeypatch, question, tools, want):
    monkeypatch.setattr("src.autofill.facts.load_facts", facts)
    monkeypatch.setattr(drafts, "asks_who_applies", lambda q: False)
    monkeypatch.setattr(drafts, "_tools", lambda text, company="": tools)
    monkeypatch.setattr(drafts, "_draft", lambda q, job: {"answer": "No", "source": "bullets", "by": "llm"})
    assert drafts.draft({"question": question, "type": "text"})["answer"] == want
