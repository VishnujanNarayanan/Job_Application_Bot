"""Past contractor work for the company, and the date beside a signature (Blue Yonder's Workday, 2026-12-24)."""
from datetime import date

import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

JOB = {"company": "Blue Yonder", "location": "Bangalore, India"}
HELD = ("In the past 24 months, have you held any independent contractor or consultant roles with Blue Yonder? This includes "
        "consulting work, project-based engagements, or any other work arrangement where you were not a direct employee of Blue Yonder.")


def one(label, options=(), **extra):
    f = {"ref": "r", "label": label, "context": label, "type": "combobox" if options else "text", "options": list(options),
         "required": True, **extra}
    d = match_form([f], Facts(values={}, answers=[]), JOB, site="workday/jda", auto=True, today=date(2026, 12, 24))[0]
    return d.get("value") if d["action"] in ("fill", "review") else None


@pytest.mark.parametrize("question", [HELD, "Have you ever worked as a contractor or consultant for Blue Yonder?",
                                      "Have you previously consulted for Blue Yonder?"])
def test_past_contract_work_for_the_company_is_no(question) -> None:
    assert one(question, ["Yes", "No"]) == "No"


@pytest.mark.parametrize("question", ["Have you worked as an independent contractor for clients in banking?",
                                      "Are you open to a contractor role with Blue Yonder?"])
def test_other_contract_questions_are_not_about_past_work_here(question) -> None:
    assert one(question, ["Yes", "No"]) != "No"


def test_the_date_beside_a_signature_is_today() -> None:
    parts = [one(f"Date : {p}", automation_id=f"dateSection{p.title()}-input") for p in ("month", "day", "year")]
    assert parts == ["12", "24", "2026"]
    assert one("Date signed", type="date") == "2026-12-24"


def test_a_lone_date_box_is_not_taken_for_a_signature() -> None:
    assert one("Date") is None
    assert one("Date : month", automation_id="dateSectionMonth-input", group="Work Experience 1") is None
