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


CONVICTED = {"asks": ["convicted"], "not": [], "answer": "No", "choose": ["No"], "key": "criminal", "options": [], "source": "answers:criminal",
             "trusted": True}


def test_a_denial_is_confirmed_not_contradicted() -> None:
    facts = Facts(values={}, answers=[CONVICTED])
    said = lambda q, more=(): match_form([{"ref": "q", "label": q, "type": "combobox", "options": ["Select One", "Yes", "No"], "required": True}, *more],  # noqa: E731
                                         facts, {"company": "Acme"}, site="workday/acme", auto=True)
    denial = "I confirm that I have not been convicted by a court for any criminal offense. There are no proceedings pending against me."
    detail = {"ref": "d", "label": "If No, then please provide further detail below", "type": "textarea", "options": [], "required": True}
    first, second = said(denial, [detail])
    assert (first["action"], first["value"]) == ("fill", "Yes")
    assert (second["action"], second["value"]) == ("fill", "N/A")
    assert said("I have never been convicted of a crime")[0]["value"] == "Yes"
    assert said("Have you ever been convicted?")[0]["value"] == "No"
    assert said("I confirm that I have been convicted")[0]["value"] == "No"
    # The operator's own No to the very statement stays.
    own = Facts(values={}, answers=[{**CONVICTED, "asks": [denial]}])
    assert match_form([{"ref": "q", "label": denial, "type": "combobox", "options": ["Yes", "No"], "required": True}], own, {"company": "Acme"},
                      site="workday/acme", auto=True)[0]["value"] == "No"


def test_the_currency_may_stand_between_the_basis_and_the_amount() -> None:
    facts = Facts(values={"expected_ctc": "1200000"}, answers=[])
    out = match_form([{"ref": "a", "label": "What is your Desired Annual Gross /Monthly Gross Salary?", "type": "combobox", "options": ["Annual Gross Salary", "Monthly Gross Salary"]},
                      {"ref": "c", "label": "Salary Currency", "type": "combobox", "options": ["Indian Rupee", "US Dollar"]},
                      {"ref": "b", "label": "Please Enter Salary amount", "type": "text", "options": [], "required": True}], facts, {"company": "Acme"},
                     site="workday/acme", auto=True)
    assert "12" in str(out[-1].get("value"))


def test_a_page_of_policy_is_answered_by_its_last_question() -> None:
    policy = "Acme has a policy of zero tolerance and an address for complaints. " * 40
    whole = policy + "Examples include a Chief Information Officer (CIO) Senior Investment Officer Are you a relative of a current Public Official? *"
    rel = {"asks": ["are you a relative of"], "not": [], "answer": "No", "choose": ["No"], "key": "relatives", "options": [], "source": "answers:relatives", "trusted": True}
    facts = Facts(values={"address": "1 Test Road"}, answers=[rel])

    def d(label, f=facts):
        return match_form([{"ref": "q", "label": label, "type": "combobox", "options": ["Yes", "No"], "required": True}], f, {"company": "Acme"},
                          site="workday/acme", auto=True)[0]
    assert (d(whole)["value"], d(whole)["question"]) == ("No", "Are you a relative of a current Public Official?")
    before = Facts(values={}, answers=[{**rel, "asks": [whole[:300]], "answer": "Yes", "choose": ["Yes"]}])
    assert d(whole, before)["value"] == "Yes"  # the operator's own answer to the whole text


def test_a_long_question_does_not_refuse_the_page() -> None:
    from src.endpoint.autofill import FormField
    assert FormField(ref="q", label="x" * 5000, context="y" * 5000)


def test_the_amount_sent_alone_knows_the_question_above_it() -> None:
    facts = Facts(values={"expected_ctc": "1200000"}, answers=[])
    f = {"ref": "b", "label": "Please Enter Salary amount", "type": "text", "options": [], "required": True}
    say = lambda f: match_form([f], facts, {"company": "Acme"}, site="workday/acme", auto=True)[0].get("value")  # noqa: E731
    assert "12" in str(say({**f, "before": ["What is your Desired Annual Gross /Monthly Gross Salary?*", "Salary Currency*"]}))
    assert say({**f, "before": ["Current Annual / Monthly Gross Salary?*"]}) is None
