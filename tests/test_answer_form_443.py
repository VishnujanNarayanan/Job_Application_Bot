"""Answers of the right topic in the wrong form, found by reading 300 answers of real forms (2027-01-01). Made-up facts."""

import pytest

from src.autofill.facts import Facts, Salary
from src.autofill.matcher import match_form

VALUES = {"city": "Pune", "state": "Maharashtra", "country": "India", "email": "asha.rao@example.com", "years_experience": 2, "notice_days": 15, "willing_to_relocate": "Yes", "citizenship": "India"}


def said(label, kind="text", options=(), site="greenhouse/acme", **more):
    facts = Facts(values=dict(VALUES), answers=[], salary=Salary(current=5.0, expected_min=8.0))
    return match_form([{"ref": "1", "label": label, "type": kind, "options": list(options), "required": True, **more}], facts,
                      {"company": "Other", "location": "Pune, India"}, site=site, auto=True)[0]


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    monkeypatch.setattr("src.autofill.who_applies._ask", lambda text: False)


@pytest.mark.parametrize("label", [
    "Are you living in the Chicago area? If not, where?",
    "Do you have experience working with stakeholders abroad? Please specify the geographies and designation of stakeholders?",
    "How many years have you used PyTorch professionally? Describe one model you built with it.",
    "How many years of experience do you have with Python, PyTorch and AWS? Please list years for each.",
    "Which email/CRM platforms have you worked with?",
])
def test_a_question_that_asks_for_more_is_left_for_the_ai(label):
    got = said(label, "textarea")
    assert got["action"] == "unknown" and "value" not in got


@pytest.mark.parametrize("label, kind, want", [
    ("Do you have at least 3+ years of hands-on experience automating networks with Python?", "combobox", "Yes"),
    ("How many years of experience do you have with Python?", "text", "2"),
    ("How many years of experience do you have with Python? Please specify in numbers", "text", "2"),
    ("Do you have experience with Python?", "text", "Yes"),
    ("Do you have experience with Python? Please mention Yes or No", "text", "Yes"),
    ("What is your email address?", "text", "asha.rao@example.com"),
])
def test_what_was_right_stays(label, kind, want):
    assert said(label, kind)["value"] == want


def test_a_bare_confirm_is_ticked_but_no_marketing():
    assert said("Confirm", "checkbox")["value"] is True
    assert said("Confirm", "checkbox", context="Send me job alerts and newsletters").get("value") is not True


def test_a_list_keeps_its_yes():
    label = "Do you have experience with Python? Please describe it below."
    assert said(label, "radio", ["Yes", "No"])["value"] == "Yes"


@pytest.mark.parametrize("label, kind, options, want", [
    ("Are you a U.S. Citizen?", "radio", ["Yes", "No"], "No"),
    ("Are you a U.S. Citizen currently residing in the U.S.?", "combobox", ["Yes", "No"], "No"),
    ("Are you an Indian citizen?", "radio", ["Yes", "No"], "Yes"),
    ("Could you please confirm whether your notice period is within 0-30 days?", "radio", ["Yes", "No"], "Yes"),
    ("Is your notice period less than 10 days?", "radio", ["Yes", "No"], "No"),
    ("What's your notice period, or earliest start date if you're not currently employed?", "radio", ["Available now", "1 month", "1–2 months", "More than 3 months"], "1 month"),
    ("Will you now or in the future require sponsorship for employment?", "combobox",
     ["I will not need sponsorship for employment now or in the future", "Yes, J1", "Yes, H1-B"], "I will not need sponsorship for employment now or in the future"),
    ("How many years have you worked on Power BI", "text", [], "2"),
])
def test_a_known_fact_asked_in_other_words(label, kind, options, want):
    assert said(label, kind, options)["value"] == want


@pytest.mark.parametrize("label, key", [
    ("What is your CCTC in LPA ?", "current_ctc"), ("Tentative Salary", "expected_ctc"),
    ("What is the minimum annual base compensation you would accept for this role", "expected_ctc"),
])
def test_pay_asked_in_other_words(label, key):
    assert said(label, "text")["source"] == f"fact:{key}"


@pytest.mark.parametrize("label", ["Is your notice period more than 30 days?", "Is your notice period negotiable?"])
def test_a_yes_or_no_about_notice_without_a_limit_is_not_guessed(label):
    assert said(label, "radio", ["Yes", "No"]).get("source") != "fact:notice_period"


def test_years_of_leading_people_are_not_the_years_of_work():
    assert said("How many years have you worked as a team lead or manager?").get("value") != "2"


@pytest.mark.parametrize("label, own", [
    ("Name of the Other Job Board", False), ("Name of Government Entity", False), ("Name of your reporting manager", False),
    ("Name of the applicant", True), ("Full Name", True), ("Your full name", True), ("Name of candidate (as on your passport)", True),
])
def test_the_name_of_something_else_is_never_the_applicants(label, own):
    from src.autofill import kinds
    assert (kinds.wrong_form(label, "full_name", "fact:full_name", "Asha Rao") == "") is own


@pytest.mark.parametrize("label, key", [
    ("What is your expected Cost to Company?", "expected_ctc"), ("Expected cost to the company (INR)", "expected_ctc"), ("Expected CTC (Cost to Company)", "expected_ctc"),
    ("What is your current Cost to Company?", "current_ctc"), ("Current company", "current_company"),
])
def test_cost_to_company_is_pay_and_no_company(label, key):
    from src.autofill.matcher import _key_for
    assert _key_for({"label": label, "type": "text", "options": []}, {}) == key


CHECK = ("Final candidates may be subject to a background check which may include a criminal records check, credit check and education verification. "
         "Will you consent to a background check?")


@pytest.mark.parametrize("label, open_", [
    (CHECK, True), ("Are you willing to undergo a background investigation, including a financial and criminal check?", True),
    ("Have you ever been convicted of a criminal offence?", False), ("Do you have a criminal record?", False),
])
def test_a_clean_record_is_no_refusal_of_a_check(label, open_):
    from src.autofill import kinds
    for key, source in (("criminal_record", "fact:criminal_record"), (None, "answers:criminal_record")):
        assert bool(kinds.misfit(label, key, source, "No", ["Yes", "No"])) is open_


@pytest.mark.parametrize("label", ["I agree to receive updates about new job opportunities.", "I agree to receive job information, updates, and alerts"])
def test_a_tick_for_job_alerts_is_marketing(label):
    from src.autofill.matcher import _key_for
    assert _key_for({"label": label, "type": "checkbox", "options": [], "required": False}, {}) != "consent_box"


def test_what_is_asked_after_a_long_preamble_is_the_question():
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form
    row = lambda key, ask, said: {"key": key, "asks": [ask], "not": [], "answer": said, "choose": [said], "options": [], "source": f"answers:{key}", "trusted": True}
    facts = Facts(values={}, answers=[row("criminal_record", "criminal record", "No"), row("background_check", "consent to a background check", "Yes")])
    told = "Acme Corp is committed to a secure environment for its employees and its customers everywhere. " * 3
    def said(label):
        return match_form([{"ref": "q", "label": label, "type": "combobox", "options": ["Select One", "Yes", "No"], "required": True}], facts, {"company": "Acme Corp"}, auto=True)[0].get("value")
    assert said(told + "This may include a criminal records check. Will you consent to a background check? By consenting I authorise it.") == "Yes"
    assert said("Do you have a criminal record? " + told) == "No"
    assert said("Are you willing to undergo a background investigation, including a financial and criminal record check?") == "Yes"
