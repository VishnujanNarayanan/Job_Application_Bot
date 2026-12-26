"""S&P Global on Workday, 2026-12-26: today's date, asked at the end of a long notice about the resume."""
from datetime import date

import pytest

from src.autofill.facts import load_facts
from src.autofill.matcher import match_form

NOTICE = ("Candidate Consent: Use of AI-Assisted Screening Tool. The tool compares your resume and application against the "
          "job posting requirements. Enter today’s date below to confirm that you have read and understand the above "
          "information. Then, continue with the two consent questions below.")


@pytest.mark.parametrize("part,value", [("Month", "12"), ("Day", "26"), ("Year", "2026")])
def test_each_box_of_the_date_gets_today(part, value, tmp_path):
    bank = tmp_path / "answers.yaml"
    bank.write_text("answers: {}\n")
    f = {"ref": "q", "label": NOTICE, "type": "text", "options": [], "required": True,
         "automation_id": f"dateSection{part}-input"}
    got = match_form([f], load_facts(answers_path=bank), {"company": "S&P Global"}, site="workday/spgi",
                     today=date(2026, 12, 26), auto=True)[0]
    assert got["action"] == "fill" and str(got["value"]).lstrip("0") == value


def test_the_resume_box_under_the_same_notice_is_still_the_resume():
    from src.autofill.matcher import _key_for

    assert _key_for({"label": "Upload your resume", "type": "file", "options": []}, {}) == "resume"
