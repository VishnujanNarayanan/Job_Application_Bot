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


CERTIFY = ("By applying, you commit to accurate information, especially in what you present on your resume. I certify that all "
           "information provided in my application, resume, and accompanying materials is true. Falsification found during the "
           "background check process may be grounds for refusal to hire.")


@pytest.mark.parametrize("ftype", ["combobox", "select", "radio"])
def test_a_list_that_mentions_the_resume_is_a_question_not_the_upload(ftype) -> None:
    f = {"ref": "r", "label": CERTIFY, "context": CERTIFY, "type": ftype, "options": ["I agree", "I do not agree"], "required": True}
    ask = lambda answers=(): match_form([f], Facts(values={}, answers=list(answers)), JOB, site="workday/x", auto=True)[0]
    assert ask()["action"] == "unknown"                       # asked, not passed over
    saved = {"key": None, "asks": [CERTIFY], "answer": "I agree", "source": "learned:l1", "trusted": True, "asked": True}
    assert ask([saved])["value"] == "I agree"
    upload = match_form([{"ref": "u", "label": "Resume/CV", "type": "file", "options": [], "required": True}], Facts(values={}, answers=[]), JOB)[0]
    assert upload["action"] == "resume"


BRACKETS = ["I confirm that I am under the age of 16", "I confirm that I am age 16 or over, but under the age of 18",
            "I confirm that I am age 18 or over"]


@pytest.mark.parametrize("born, options, want", [
    ("2002-05-09", BRACKETS, BRACKETS[2]), ("2010-01-01", BRACKETS, BRACKETS[1]), ("2012-01-01", BRACKETS, BRACKETS[0]),
    ("2002-05-09", ["18-24", "25-34"], "18-24"),
    ("2002-05-09", ["18 or over", "21 or over"], None),            # two are true: not guessed
])
def test_an_age_bracket_is_worked_out_from_the_birth_date(born, options, want) -> None:
    f = [{"ref": "r", "label": "Please indicate your age bracket below:", "type": "combobox", "options": options, "required": True}]
    assert match_form(f, Facts(values={"date_of_birth": born}, answers=[]), JOB, today=date(2026, 12, 24))[0].get("value") == want


INTEL = 'Please indicate your citizenship (please select "Citizen" under respective country, multiple citizenship selections can be applied).'


@pytest.mark.parametrize("label", ["Citizenship Status", INTEL, "Please specify your Citizenship Status"])
@pytest.mark.parametrize("options, want", [
    ([], "Citizen (India)"), (["Non Citizen (India)", "Citizen (India)"], "Citizen (India)"),
    (["Non Citizen (India)", "Citizen (Malaysia)"], None)])
def test_citizenship_status_is_citizen_of_home(label, options, want) -> None:
    f = [{"ref": "r", "label": label, "type": "combobox" if options else "prompt", "options": options, "required": True}]
    got = match_form(f, Facts(values={"citizenship": "India"}, answers=[]), JOB)[0]
    assert got.get("value") == want and "Non Citizen" not in str(got.get("alts"))
    assert match_form(f, Facts(values={}, answers=[]), JOB)[0].get("value") is None


@pytest.mark.parametrize("group", ["Work Experience 1", "Education 1", ""])
def test_a_short_question_is_never_an_entry_box(group) -> None:
    work = [{"title": "Data Engineer", "company": "Acme", "location": "Pune", "start": (2025, 6), "end": None, "current": True}]
    facts = Facts(values={"willing_to_relocate": "Yes", "_work": work, "_education": []}, answers=[])
    ask = lambda label, options: match_form([{"ref": "r", "label": label, "context": "Select One", "group": group, "required": True,
                                              "type": "combobox", "options": options}], facts, JOB, site="workday/nike", auto=True)[0]
    got = ask("Are you willing to relocate?", ["Select One", "Yes", "No"])
    assert (got["action"], got.get("value")) == ("fill", "Yes")
    if group.startswith("Work"):
        assert ask("Do you currently work here?", ["Yes", "No"])["value"] == "Yes"
