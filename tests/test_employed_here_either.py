"""Both tenses in one question (Intel's Workday, 2026-12-24)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form


def _ask(q: str, company: str = "Intel"):
    f = {"ref": "r", "label": q, "context": q, "type": "radio", "options": ["Yes", "No"], "required": True}
    return match_form([f], Facts(), {"company": company}, site="workday/intel", auto=True)[0]


@pytest.mark.parametrize("q", [
    "Are you currently or have you previously been directly employed, accepted an offer, or contracted with Intel or an Intel subsidiary?",
    "Are you currently or have you ever been employed by Intel?"])
def test_never_worked_at_the_company_applied_to(q) -> None:
    assert _ask(q).get("value") == "No"


@pytest.mark.parametrize("q", ["Are you currently or have you previously been employed by a competitor of Intel?",
                               "Are you currently or have you ever been employed by Citesert?"])
def test_other_employers_are_not_answered_by_it(q) -> None:
    assert _ask(q).get("key") != "employed_here"
