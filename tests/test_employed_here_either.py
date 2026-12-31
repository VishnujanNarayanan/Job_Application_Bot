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
                               "Are you currently or have you ever been employed by Acme Corp?"])
def test_other_employers_are_not_answered_by_it(q) -> None:
    assert _ask(q).get("key") != "employed_here"


@pytest.mark.parametrize("q, want", [
    ("Have you ever been, or are you currently, employed by Concentrix or a subsidiary? If yes, please respond to the additional questions below.", "No"),
    ("Are you currently employed by Acme Corp?", None),            # the operator's own employer
    ("Are you currently employed by a competitor of ours?", None),
    ("Are you currently employed?", None)])
def test_a_named_company_other_than_the_employer_is_no(q, want) -> None:
    """Listed as "CNX", asking about Concentrix (2026-12-24)."""
    f = {"ref": "r", "label": q, "context": q, "type": "radio", "options": ["Yes", "No"], "required": True}
    d = match_form([f], Facts(values={"current_company": "Acme Corp"}), {"company": "CNX"}, site="workday/cnx", auto=True)[0]
    assert (d.get("value") if d["action"] in ("fill", "review") else None) == want
