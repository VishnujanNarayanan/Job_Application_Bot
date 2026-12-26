"""The expected salary, asked without the word "salary" (Invesco on Workday, 2026-12-26)."""
import pytest

from src.autofill.matcher import _key_for


def _key(label, kind="text"):
    return _key_for({"label": label, "type": kind, "options": []}, {})


@pytest.mark.parametrize("label", [
    "What would you expect to earn per year in the position for which you have applied? Please provide a numerical value.",
    "How much do you want to be paid in this role?",
    "What do you expect to earn per month?",
])
def test_it_is_the_expected_salary(label):
    assert _key(label) == "expected_ctc"


@pytest.mark.parametrize("label", [
    "What do you expect to earn from this training?",
    "What would you want to make better about our product?",
])
def test_other_things_earned_or_made_are_not(label):
    assert _key(label) != "expected_ctc"
