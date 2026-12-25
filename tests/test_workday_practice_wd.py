"""Faults met in Workday practice runs (2026-12-25): split dates, twin labels, a pay basis, "If No, ..."."""
from datetime import date

import pytest
import yaml

from src.autofill.facts import Facts
from src.autofill.learn import record_submission
from src.autofill.matcher import match_form, question_score, twins

MONTHS = ["Select One", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
TODAY = date(2026, 12, 25)
EMPLOYER, ROLE = "Start Date with Most Recent/Current Employer", "Start Date in Most Recent/Current Role"
WHEN = "If your application is successful, when would you be able to start employment?"


def facts(notice=15, answers=()):
    return Facts(values={"notice_days": notice, "_work": [
        {"title": "Data Engineer", "company": "Acme Analytics", "start": (2025, 6), "end": None, "current": True},
        {"title": "Intern", "company": "Hooli", "start": (2023, 1), "end": (2023, 5), "current": False}]}, answers=list(answers))


def one(label, kind="text", opts=(), f=None, required=True, **x):
    d = match_form([{"ref": "r", "label": label, "context": label, "type": kind, "options": list(opts), "required": required, **x}],
                   f or facts(), {"company": "Globex"}, site="workday/globex", auto=True, today=TODAY)[0]
    return d.get("value") if d["action"] in ("fill", "review") else None


def parts(q, kind="text", **x):
    return [one(f"{q} {p}", kind, **x) for p in ("month", "day", "year")]


@pytest.mark.parametrize("q", [EMPLOYER, ROLE, "Start Date with Current Employer"])
def test_the_current_jobs_start_comes_from_the_profile(q) -> None:
    assert parts(q) == ["06", "01", "2025"]
    assert [int(x) for x in parts(q, "number")] == [6, 1, 2025]
    assert one(f"{q} month", "combobox", MONTHS) == "June"
    assert one(f"{q} month", "combobox", [str(i) for i in range(1, 13)]) == "6"
    assert one(q, "date") == "2025-06-01"


def test_when_able_to_start_is_the_notice_rule() -> None:
    assert parts(WHEN) == ["01", "09", "2027"]
    assert parts(WHEN, f=facts(0)) == ["12", "25", "2026"]
    assert one(f"{WHEN} month", "combobox", MONTHS) == "January"
    assert parts("When are you available to start?", f=facts(0)) == ["12", "25", "2026"]
    assert one("When would you be able to start?") == "15 days"         # a plain box: as before


def test_a_figure_the_bot_saved_for_a_date_box_is_not_used() -> None:
    bad = [{"key": None, "asks": [f"{q} day"], "answer": "2025", "asked": True, "trusted": False, "by": "llm", "options": [],
            "source": f"learned:l{i}"} for i, q in enumerate((EMPLOYER, WHEN))]
    assert (one(f"{EMPLOYER} day", f=facts(answers=bad)), one(f"{WHEN} day", f=facts(answers=bad))) == ("01", "09")


@pytest.mark.parametrize("label", ["Graduation Year", "How many days can you work in a month", "Passing year",
                                   "If you are serving notice, when is your last working day?", "When did you graduate, in which year"])
def test_other_labels_ending_so_are_no_split_date(label) -> None:
    from src.autofill.matcher import _date_part
    assert _date_part({"label": label}) is None


@pytest.mark.parametrize("a, b", [
    ("Expiry of your licence month", "Expiry of your licence day"), ("From month", "To month"),
    ("Expiry of your licence day", "Expiry of your licence"), ("Notice of the project from", "Notice of the project to"),
    ("First school attended in the city", "Last school attended in the city"), ("Minimum team size you led", "Maximum team size you led")])
def test_labels_that_differ_by_their_part_are_two_questions(a, b) -> None:
    assert twins(a, b) and twins(b, a) and question_score(a, b) == 0.0


@pytest.mark.parametrize("a, b", [("Graduation", "Graduation year"), ("What is your notice period?", "Notice period"),
                                  ("Are you based in Pune?", "Are you based in Pune today?")])
def test_other_wordings_are_still_one(a, b) -> None:
    assert not twins(a, b)


def test_each_part_is_saved_and_answered_by_itself(tmp_path) -> None:
    q = "Expiry of your diving licence"
    (tmp_path / "a.yaml").write_text(yaml.safe_dump({"unanswered": [{"ask": f"{q} {p}", "answer": None} for p in ("month", "day", "year")]}))
    path = tmp_path / "ats_learned.yaml"
    said = {"month": "4", "day": "17", "year": "2028"}
    for p, v in said.items():
        record_submission([{"question": f"{q} {p}", "value": v, "type": "text", "options": [], "source": "", "filled": None,
                            "asked": True, "by": "llm"}], "https://globex.wd1.myworkdayjobs.com/x", {"company": "Globex"},
                          path=path, answers_path=tmp_path / "a.yaml")
    rows = yaml.safe_load(path.read_text())["learned"]
    assert {r["ask"].split()[-1]: r["answer"] for r in rows} == said
    from src.autofill.facts import load_facts
    f = load_facts(tmp_path / "none.json", tmp_path / "a.yaml", path)
    assert parts(q, f=f) == ["4", "17", "2028"]
    only = Facts(answers=[a for a in f.answers if a["answer"] == "2028"])
    assert parts(q, f=only)[:2] == [None, None]


def test_the_basis_of_a_salary_is_yearly() -> None:
    q = "What is your Desired Annual Gross /Monthly Gross Salary?"
    assert one(q, "combobox", ["Select One", "Annual Gross Salary", "Monthly Gross Salary"]) == "Annual Gross Salary"
    assert one("Salary basis", "radio", ["Monthly", "Yearly"]) == "Yearly"
    assert one("Salary basis", "radio", ["Hourly", "Monthly"]) is None
    f = facts(); f.salary.expected_min = 9
    assert one("Expected salary", "select", ["5 - 8 LPA", "8 - 12 LPA"], f=f) == "8 - 12 LPA"


def _follow(parent, required=False, kind="textarea", answers=()):
    fields = [{"ref": "p", "label": "Do you hold a diving licence?", "type": "radio", "options": ["Yes", "No"], "required": True}] if parent else []
    rows = [{"key": None, "asks": ["Do you hold a diving licence?"], "answer": parent, "asked": True, "trusted": True, "options": ["Yes", "No"],
             "source": "learned:l1"}] if parent else []
    fields.append({"ref": "r", "label": "If No, then please provide further detail below", "type": kind, "options": [], "required": required})
    d = match_form(fields, Facts(answers=[*rows, *answers]), {"company": "Globex"}, auto=True)[-1]
    return d["action"], d.get("value")


def test_if_no_is_left_empty_unless_the_parent_said_no() -> None:
    assert _follow("Yes") == _follow(None) == ("skip", None)
    assert _follow("Yes", required=True) == ("fill", "N/A")
    assert _follow("No", required=True) == _follow(None, required=True) == _follow("No") == ("unknown", None)


def test_an_answer_saved_for_if_no_is_for_a_no() -> None:
    mine = [{"key": None, "asks": ["If No, then please provide further detail below"], "answer": "It lapsed", "asked": True, "trusted": True,
             "source": "learned:l2"}]
    assert _follow("No", answers=mine) == ("fill", "It lapsed")
    assert _follow("Yes", answers=mine) == ("skip", None)
