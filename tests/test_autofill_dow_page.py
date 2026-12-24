"""Dow's application questions (Workday, 2026-12-24)."""
from datetime import date

import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

START = "When are you available to start? Please account for any notice period you would feel appropriate to give to your current employer."
ELIGIBLE = ("Are you legally eligible to work in the country to which you are applying? Or do you have appropriate Residence or "
            "Work Permit in the country you are applying for? Please, choose from the options below")
GROUNDS = ["National of the country for which I am submitting the application", "European Union citizen", "I hold a work visa",
           "I hold a student visa", "I hold a residence permit", "None of the above"]
JOB = {"company": "Dow", "location": "Navi Mumbai, India"}


def boxes(answers=(), **values):
    fields = [{"ref": p, "label": f"{START} {p.lower()}", "context": START, "type": "text", "options": [], "required": True,
               "automation_id": f"dateSection{p}-input"} for p in ("Month", "Day", "Year")]
    got = match_form(fields, Facts(values=values, answers=[dict(a) for a in answers]), JOB, site="workday/dow", auto=True,
                     today=date(2026, 12, 24))
    return [d.get("value") if d["action"] in ("fill", "review") else None for d in got]


def test_a_start_date_in_three_boxes_is_the_date_the_notice_ends() -> None:
    assert boxes(notice_days=15) == ["01", "08", "2027"]
    assert boxes(notice_days=15, notice_period="15 days") == ["01", "08", "2027"]


def test_a_date_box_never_takes_words() -> None:
    saved = [{"key": None, "asks": [f"{START} {p}"], "answer": "15 days", "source": "learned:l1", "trusted": True, "asked": True}
             for p in ("month", "day", "year")]
    assert boxes(saved) == [None, None, None]


@pytest.mark.parametrize("ftype", ["checkbox_group", "radio", "combobox"])
def test_a_citizen_picks_the_nationals_ground_at_home_only(ftype) -> None:
    f = [{"ref": "r", "label": ELIGIBLE, "context": ELIGIBLE, "type": ftype, "options": GROUNDS, "required": True}]
    ask = lambda where: match_form(f, Facts(values={"citizenship": "India"}, answers=[]), dict(JOB, location=where), site="workday/dow",
                                   auto=True)[0].get("value")
    assert ask("Navi Mumbai, India") == ([GROUNDS[0]] if ftype == "checkbox_group" else GROUNDS[0])
    assert ask("Navi Mumbai (IND)") == ask("IND-Pune-Office") == ask("Navi Mumbai, India")
    assert ask("Berlin, Germany") not in (GROUNDS[0], [GROUNDS[0]])
