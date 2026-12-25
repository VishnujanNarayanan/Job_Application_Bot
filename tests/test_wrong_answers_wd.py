"""Answers that would have been false on a form (review of the Workday branch, 2026-12-25). Made-up people and companies."""
import json
from datetime import date

import pytest

from src.autofill.facts import Facts, load_facts
from src.autofill.learn import record_submission
from src.autofill.matcher import match_form

V = {"citizenship": "India", "country": "India", "city": "Pune", "current_company": "Acme Analytics", "notice_days": 15,
     "willing_to_relocate": "Yes"}
YN = ("Yes", "No")
NA = ("Yes", "No", "Not Applicable")
HOME, US = "Pune, India", "Austin, TX, United States"


def ask(q, opts=YN, loc=HOME, kind="combobox", company="Globex", facts=None, required=True, context=None):
    f = {"ref": "r", "label": q, "context": q if context is None else context, "type": kind, "options": list(opts), "required": required}
    d = match_form([f], facts or Facts(values=dict(V), answers=[]), {"company": company, "location": loc},
                   site="workday/globex", auto=True, today=date(2026, 12, 25))[0]
    return d.get("value") if d["action"] in ("fill", "review") else None


# --- employed by a named company --------------------------------------------------------------------

def _worked() -> Facts:
    return Facts(values={**V, "_employers": [{"company": "Acme Analytics", "current": True},
                                             {"company": "Initech Software Private Limited", "current": False},
                                             {"company": "Umbrella Labs", "current": False}]}, answers=[])


@pytest.mark.parametrize("q, want", [
    ("Have you ever been employed by Initech or its subsidiaries?", "Yes"),
    ("Are you currently or have you ever been employed by Initech?", "Yes"),
    ("Have you previously been employed by Umbrella Labs?", "Yes"),
    ("Have you ever been employed by Acme Analytics?", "Yes"),
    ("Are you currently employed by Initech?", "No"),
    ("Are you currently employed by Acme Analytics?", None),
    ("Have you ever been employed by Hooli?", "No"),
    ("Have you ever been employed by Hooli or one of its affiliates? This does not include Hooli partners.", "No"),
    ("Have you ever been employed by Initech's competitors?", None),
    ("Have you ever been employed by Umbrella Foods?", None),       # perhaps the same, perhaps not
    ("Have you ever been employed by a competitor of Initech?", None)])
def test_every_employer_in_the_profile_counts(q, want) -> None:
    assert ask(q, facts=_worked()) == want


def test_a_past_employer_applied_to_again() -> None:
    for q in ("Have you ever been employed by Initech?", "Have you ever worked for us?", "Have you previously worked at Initech?"):
        assert ask(q, facts=_worked(), company="Initech") == "Yes"
        assert ask(q.replace("Initech", "Globex"), facts=_worked()) == "No"
    assert ask("Are you currently employed by Initech?", facts=_worked(), company="Initech") == "No"


def test_a_no_saved_for_another_company_does_not_hide_a_past_employer() -> None:
    f = _worked()
    f.answers = [{"key": None, "asks": ["Have you ever been employed by Hooli?"], "answer": "No", "asked": True, "trusted": True,
                  "options": list(YN), "company_name": "Hooli", "source": "learned:l1"}]
    assert ask("Have you ever been employed by Initech?", facts=f, company="Initech") == "Yes"


def test_employers_are_read_from_the_profile(tmp_path) -> None:
    (tmp_path / "p.json").write_text(json.dumps({"personal": {"name": "Test Person"}, "work_experience": [
        {"company": "Acme Analytics", "start_date": "2025-06", "end_date": "present"},
        {"company": "Umbrella Labs", "employment_type": "freelance"},
        {"company": "Independent (retail client)", "employment_type": "freelance", "start_date": "2024-01", "end_date": "2024-05"}]}))
    v = load_facts(tmp_path / "p.json", tmp_path / "none.yaml", tmp_path / "none2.yaml").values
    assert v["_employers"] == [{"company": "Acme Analytics", "current": True}, {"company": "Umbrella Labs", "current": False}]
