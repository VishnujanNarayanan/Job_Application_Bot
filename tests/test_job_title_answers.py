"""A box for a job title or an employer gets the applicant's own, and only where theirs is asked."""

import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

PICKED = {"source": "learned:l1", "key": None, "asks": ["Current Designation"], "answer": "Experienced Professional", "asked": True, "trusted": True,
          "choose": [], "options": ["Experienced Professional", "Fresher", "Student"]}
DISMISSED = {"source": "answers:dismissed", "key": "dismissed", "asks": ["dismissed by a previous employer"], "answer": "No", "choose": ["No"], "options": [], "trusted": True}
FACTS = Facts(values={"current_title": "Engineer", "current_company": "Acme"}, answers=[PICKED, DISMISSED])


def said(label, options=()):
    f = {"ref": "1", "label": label, "type": "combobox" if options else "text", "options": list(options), "required": True}
    return match_form([f], FACTS, {"company": "Other"}, auto=True)[0].get("value")


@pytest.mark.parametrize("label, want", [
    ("Job Title", "Engineer"), ("Current Designation", "Engineer"), ("Current or previous job title", "Engineer"), ("Most recent job title", "Engineer"),
    ("Supervisor Title", None), ("Reporting manager's designation", None), ("Previous job title", None),
    ("Previous employer", None), ("Previous company name", None), ("Company name", "Acme"),
])
def test_whose_title_and_which_job(label, want):
    assert said(label) == want


def test_the_list_it_was_picked_from_still_gets_it():
    assert said("Current Designation", PICKED["options"]) == "Experienced Professional"


def test_whether_they_may_contact_the_employer_is_not_its_name():
    assert said("May we contact your current employer?") is None
    assert said("Name of your current employer") == "Acme"


def test_whether_there_is_a_preferred_name_is_not_the_name():
    facts = Facts(values={"preferred_name": "Asha"}, answers=[])
    ask = lambda q: match_form([{"ref": "1", "label": q, "type": "text", "options": [], "required": True}], facts, {}, auto=True)[0].get("value")  # noqa: E731
    assert ask("Preferred first name") == "Asha" and ask("Do you have a preferred name?") is None
