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
