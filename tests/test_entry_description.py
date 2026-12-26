"""A work entry's "Role Description" never takes an answer saved for another question (Dow, 2026-12-24)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

WORK = [{"title": "Data Engineer", "company": "Example Co", "location": "Pune", "start": (2025, 6), "end": None, "current": True}]
SAVED = [{"key": None, "asks": [ask], "answer": "I'm especially excited about ETL pipelines.", "source": "learned:l1", "trusted": True,
          "asked": True} for ask in ("What aspect of the role description is of particular interest to you?", "Role Description")]


@pytest.mark.parametrize("label", ["Role Description", "Role Description*", "Job Description", "Responsibilities"])
def test_left_empty(label) -> None:
    f = {"ref": "r", "label": label, "context": label, "type": "textarea", "options": [], "group": "Work Experience 1", "required": False}
    d = match_form([f], Facts(values={"_work": WORK}, answers=[dict(a) for a in SAVED]), {"company": "Dow"}, site="workday/dow", auto=True)[0]
    assert not d.get("value") and d["action"] in ("unknown", "skip"), d
