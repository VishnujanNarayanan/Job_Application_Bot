"""Questions from the 2026-12-25 Workday practice runs."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form
from src.endpoint.autofill import asks_certificates

FACTS = Facts(values={"citizenship": "India", "country": "India", "address": "1 Test Road"},
              answers=[{"asks": ["matches exactly with the name on your aadha*"], "not": [], "answer": "Yes", "choose": ["Yes"], "key": "aadhaar",
                        "options": [], "source": "answers:aadhaar", "trusted": True}])
CERTS = "Do you hold the professional certifications and/or clearance as outlined in the job description?"


def ask(label, options, **job):
    return match_form([{"ref": "q", "label": label, "type": "combobox", "options": options, "required": True}], FACTS,
                      {"company": "Acme", "location": "Pune, India", **job}, site="workday/acme", auto=True)[0]


@pytest.mark.parametrize("advert, value", [
    ("Build pipelines. Certificate management and encryption.", "Not applicable"),
    ("AWS Certified Solutions Architect preferred.", None),
    ("Security clearance needed.", None),
    ("", None),
])
def test_certificates_follow_the_advert(advert, value) -> None:
    d = ask(CERTS, ["Yes", "No", "Not applicable"], asks_certificates=asks_certificates(advert))
    assert d.get("value") == value and (d["action"] == "fill") == bool(value)


def test_a_foreign_nationals_sponsorship_question_is_asked_of_everyone() -> None:
    q = "If you are a foreign national, will you now or in the future require sponsorship for employment visa status?"
    assert ask(q, ["Select One", "Yes", "No"])["value"] == "No"
    assert ask(q, ["Select One", "Yes", "No"], location="Austin, TX, United States")["value"] == "Yes"
    assert ask("If you are a foreign national, please give details", [])["action"] != "fill"


def test_a_statement_about_the_name_on_a_card_is_not_the_address() -> None:
    d = ask("Please acknowledge that the name and address you provide in your application matches exactly with the name on your "
            "Aadhaar card. If it doesn't, please go back to the My Information section to correct it.", ["Yes", "No"])
    assert (d["action"], d["value"]) == ("fill", "Yes")
    assert ask("Current address", [])["value"] == "1 Test Road"


def test_the_advert_column_is_read() -> None:
    from src.state.models import AllJobs
    assert "AllJobs.jd_text" in __import__("inspect").getsource(__import__("src.endpoint.autofill", fromlist=["x"])._job_facts)
    assert hasattr(AllJobs, "jd_text")


def test_the_current_work_location_is_where_the_applicant_is() -> None:
    facts = Facts(values={"location": "Testville, Kerala, India", "city": "Testville", "country": "India"}, answers=[])

    def said(label, options=()):
        return match_form([{"ref": "q", "label": label, "type": "combobox" if options else "textarea", "options": list(options),
                            "required": True}], facts, {"company": "Acme", "location": "Chennai, India"}, site="workday/acme", auto=True)[0]
    d = said("Please enter your current work location")
    assert d["action"] == "fill" and "Testville" in d["value"]
    assert said("Please confirm your current work location", ["Chennai", "Mumbai", "Other"]).get("value") in (None, "Other")
    assert "Testville" not in str(said("Please select your preferred work location").get("value"))
    assert "Testville" not in str(said("Work location").get("value"))


@pytest.mark.parametrize("label, blocked", [
    ("City of Birth", True), ("Country / Territory of Birth", True), ("Region of Birth", True), ("Place of birth", True),
    ("Where were you born?", True), ("Birthplace", True), ("Which city do you live in?", False), ("Country", False),
])
def test_where_the_applicant_was_born_is_never_guessed(label, blocked) -> None:
    from src.autoapply.drafts import _NEVER
    assert bool(_NEVER.search(label)) == blocked


def test_the_salary_amount_after_its_basis_is_the_wanted_one() -> None:
    facts = Facts(values={"expected_ctc": "1200000", "current_ctc": "500000"}, answers=[])
    basis = {"ref": "a", "label": "What is your Desired Annual Gross /Monthly Gross Salary?", "type": "combobox",
             "options": ["Annual Gross Salary", "Monthly Gross Salary"], "required": True}
    box = {"ref": "b", "label": "Please Enter Salary amount", "type": "text", "options": [], "required": True}

    def value(fields, **k):
        return match_form(fields, facts, {"company": "Acme"}, site="workday/acme", auto=True, **k)[-1].get("value")
    assert "12" in str(value([basis, box]))
    assert "12" in str(value([box], prefilled=[basis["label"]]))
    assert value([box]) is None
    assert value([{**basis, "label": "Current Annual / Monthly salary?"}, box]) is None


def test_letters_without_meanings_are_not_chosen_blind() -> None:
    from src.autoapply.drafts import kind
    q = {"type": "combobox", "options": ["Select One", "A", "B", "C"]}
    assert kind({**q, "question": "Certain payments are reported. Are you: (A) A physician with an active license to pr"}) is None
    assert kind({**q, "question": "Certain payments are reported. Are you: (A) a physician (B) a nurse (C) none of these"}) == "choice"
    assert kind({"type": "combobox", "question": "Which do you use most?", "options": ["C", "R"]}) is None


def test_an_answer_saved_to_a_cut_question_is_found_for_the_whole_one() -> None:
    from src.autofill.matcher import question_score
    whole = "Do you agree that we may keep your details, " + "and that they are used for hiring at this company only, " * 8 + "or not?"
    assert question_score(whole, whole[:300]) == 2.0
    assert question_score("Something else. " + whole, whole[:300]) < 2.0


def test_outside_a_country_is_not_that_country() -> None:
    from src.autofill.matcher import pick_option
    assert pick_option(["USA", "India"], ["Outside-USA"]) is None
    assert pick_option(["USA", "Outside USA"], ["Outside-USA"]) == "Outside USA"
    assert pick_option(["Outside of India", "India (home)"], ["India"]) == "India (home)"
    facts = Facts(values={"country": "India"}, answers=[{"asks": ["Country"], "not": [], "answer": "Outside-USA", "choose": [], "options": ["USA", "Outside-USA"],
                                                       "key": "l1", "source": "learned:l1", "trusted": True, "asked": True}])
    d = match_form([{"ref": "q", "label": "Country", "type": "combobox", "options": ["USA", "India", "Canada"], "required": True}], facts,
                   {"company": "Acme"}, site="workday/acme", auto=True)[0]
    assert d["value"] == "India"


def test_an_id_the_company_once_issued() -> None:
    q = "Have you ever been issued a Acme Employee ID or Acme email address? This includes individuals who were Interns, Co-Ops and Contractors at Acme."
    assert ask(q, ["Yes", "No"])["value"] == "No"
