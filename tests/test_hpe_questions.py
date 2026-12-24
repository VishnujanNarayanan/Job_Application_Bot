"""HPE's Workday (2026-12-24): permits and sponsorship for someone applying in their own country."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

PERMIT = "Do you possess a valid residency permit in the country for which the position resides?"
WHERE = ("For those locations or countries in which you are seeking employment, indicate all locations or countries for which you now, "
         "or in the future, require sponsorship for employment with HPE. Separate each response with a comma. For example, France, India, "
         "Mexico. If this does not apply, indicate not applicable (N/A).")


def _ask(q: str, location: str, options=(), kind: str = "combobox"):
    f = {"ref": "r", "label": q, "context": q, "type": kind, "options": list(options), "required": True}
    return match_form([f], Facts(values={"citizenship": "India"}), {"company": "HPE", "location": location}, site="workday/hpe", auto=True)[0].get("value")


@pytest.mark.parametrize("location, want", [("Bangalore, Karnataka, India", "Not Applicable"), ("Berlin, Germany", "No")])
def test_a_citizen_needs_no_permit_at_home(location, want) -> None:
    assert _ask(PERMIT, location, ["Select One", "Yes", "No", "Not Applicable"]) == want


def test_countries_needing_sponsorship_is_not_a_no() -> None:
    assert _ask(WHERE, "Bangalore, Karnataka, India", kind="textarea") == "N/A"


def test_an_ordinary_sponsorship_question_is_unchanged() -> None:
    assert _ask("Will you require sponsorship?", "Bangalore, Karnataka, India", ["Yes", "No"]) == "No"
