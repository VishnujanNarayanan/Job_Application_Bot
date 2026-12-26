"""Walmart on Workday, 2026-12-26: the notice period, asked as a timeline."""
import pytest

from src.autofill.matcher import _key_for


def _key(label):
    return _key_for({"label": label, "type": "textarea", "options": []}, {})


@pytest.mark.parametrize("label", [
    "What is the approximate timeline for beginning a new position with us?",
    "What is your timeline for starting a new role?",
    "How soon can you start?",
    "How soon could you join us?",
])
def test_it_is_the_notice_period(label):
    assert _key(label) == "notice_period"


@pytest.mark.parametrize("label", [
    "What is your timeline for the project?",
    "What was the timeline to start seeing results?",
])
def test_another_timeline_is_not(label):
    assert _key(label) != "notice_period"


@pytest.mark.parametrize("part", ["month", "day", "year"])
def test_the_earliest_availability_in_a_date_box_is_the_start_date(part):
    """General Mills on Workday, 2026-12-26: only the month was left empty, the day and year were guessed."""
    f = {"label": f"Please indicate your earliest availability to begin employment. {part}", "type": "text", "options": [],
         "automation_id": f"dateSection{part.title()}-input"}
    assert _key_for(f, {}) == "start_date"


def test_the_earliest_availability_in_words_is_the_notice_period():
    assert _key("Please indicate your earliest availability to begin employment.") == "notice_period"
    assert _key("What is your earliest availability for an interview?") not in ("notice_period", "start_date")


@pytest.mark.parametrize("label,value", [
    ("Notice period - Please provide in number of weeks what how long of a notice is required", "2"),
    ("Notice Period (Days required to Join)", "15"),
    ("Notice period", "15 days"),
    ("How many weeks or months is your notice period?", "15 days"),
])
def test_the_notice_period_in_the_unit_asked(label, value, tmp_path):
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form

    bank = tmp_path / "answers.yaml"
    bank.write_text("answers:\n  notice_days: 15\n")
    got = match_form([{"ref": "q", "label": label, "type": "text", "options": [], "required": True}],
                     load_facts(answers_path=bank), {"company": "MUFG"}, site="workday/mufgub", auto=True)[0]
    assert got["value"] == value
