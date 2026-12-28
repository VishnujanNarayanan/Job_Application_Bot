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
