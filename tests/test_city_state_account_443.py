"""One box for city and state gets both; a name on another service is not the applicant's name (#443)."""

import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

FACTS = Facts(values={"city": "Pune", "state": "Maharashtra", "country": "India", "location": "Pune, Maharashtra, India", "preferred_name": "Asha"}, answers=[])


def said(label):
    return match_form([{"ref": "1", "label": label, "type": "text", "options": [], "required": True}], FACTS, {"company": "Other"}, auto=True)[0].get("value")


@pytest.mark.parametrize("label, want", [
    ("In what city and state is your primary residence? (e.g. San Jose, CA)", "Pune, Maharashtra, India"), ("City, State", "Pune, Maharashtra, India"),
    ("Current city and state", "Pune, Maharashtra, India"), ("State of residence", "Maharashtra"), ("City", "Pune"),
])
def test_city_and_state(label, want):
    assert said(label) == want


@pytest.mark.parametrize("label", ["City and state of your university", "City and state of your last employer"])
def test_another_place_is_not_the_home(label):
    assert said(label) != "Pune, Maharashtra, India"


@pytest.mark.parametrize("label, want", [("Please provide your Telegram nickname for quick communication", None), ("Nickname", "Asha"), ("Preferred name", "Asha")])
def test_an_account_name_is_not_the_name(label, want):
    assert said(label) == want
