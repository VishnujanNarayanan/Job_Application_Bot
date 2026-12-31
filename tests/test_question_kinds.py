"""An answer is held against what the question is about: one word of a long question never answers all of it (2026-12-31)."""
import pytest

from src.autofill import kinds
from src.autofill.facts import Facts
from src.autofill.matcher import match_form

VALUES = {"full_name": "Asha Rao", "first_name": "Asha", "email": "asha@example.com", "phone": "+91 90000 00000", "city": "Pune", "state": "Maharashtra",
          "country": "India", "location": "Pune, Maharashtra, India", "address_line2": "Near the park", "university": "Example University", "age": 24,
          "citizenship": "India", "years_experience": 2, "start_date": "2027-01-15", "notice_period": "15 days", "current_company": "Citadel Labs"}
SAVED = {"relatives": "No", "government_employee": "No", "non_compete": "No", "previously_employed_here": "No", "medical_history": "No", "no_other_citizenship": "No"}
JOB = {"company": "Acme", "title": "Data Engineer", "location": "Pune, India"}


def ask(question, options=None, type_="text"):
    facts = Facts(values=dict(VALUES), answers=[{"key": k, "asks": [f"the saved question of {k.upper()}"], "answer": v, "choose": [v], "source": f"answers:{k}", "trusted": True} for k, v in SAVED.items()])
    f = {"ref": "a", "label": question, "type": "radio" if options else type_, "options": options or []}
    d = match_form([f], facts, JOB)[0]
    return d.get("value") if d["action"] in ("fill", "review") else None


@pytest.mark.parametrize("question", [
    "Have you ever been employed by either the Federal Government or a State or Local Government entity, including the military?",
    "Is any Family member currently employed by any department, agency or instrumentality of any national, regional, state or local government?",
    "Do you have any family members who are currently employed by Foo or an affiliate? If yes, please provide their name, relationship, location",
    "Please disclose if you are currently subject to any restrictive covenants. If so, provide the name and address of the employer",
    "Do you have any non-compete, garden leave, or restrictive covenant that could affect your start date?",
    "Have you previously worked for Invesco as an employee or contractor? If Yes please provide your previous email address",
    "Have you worked with TraceLink previously (i.e. Employee, Intern, Contractor)",
    "Indicate past employment experience with UST",
    "Are you passing through any state of health which may require you to be on leave?",
])
def test_a_serious_matter_gets_its_own_saved_answer(question):
    assert ask(question) == "No"


def test_on_a_list_it_is_the_lists_own_no():
    assert ask("Have you worked with TraceLink previously (i.e. Employee, Intern, Contractor)", ["Yes", "No"]) == "No"
    assert ask("Are you an Overseas Citizen of India (OCI) cardholder holding a foreign passport?", ["Yes", "No"]) == "No"
    assert ask("Are you an Indian citizen or OCI holder?", ["Yes", "No"]) == "Yes"


@pytest.mark.parametrize("question", [
    "Did a consultant from our group recommend you? Please name him or her",
    "Have you ever appeared for an interview at any Exl location during the last 90 days? If Yes please mention the date",
    "Outline your notice period and current compensation",
])
def test_with_nothing_of_its_kind_it_is_left_open(question):
    assert ask(question) is None


@pytest.mark.parametrize("question", [
    "Do you have experience with Python?", "Do you have experience in Salesforce?",
    "Have you worked in any Fintech / Banking company or project?",
])
def test_experience_with_a_skill_stays_yes(question):
    assert ask(question, ["Yes", "No"]) == "Yes"


@pytest.mark.parametrize("question, value", [
    ("Full name", "Asha Rao"), ("Could you please share your email address?", "asha@example.com"), ("State", "Maharashtra"),
    ("University name", "Example University"),
    ("Your full legal name, as on your government-issued ID", "Asha Rao"), ("Email", "asha@example.com"),
])
def test_plain_details_stay_as_they_were(question, value):
    assert ask(question) == value


def test_a_yes_or_no_that_asks_for_the_detail_too_may_get_it():
    ask_ = "Are you an immediate joiner? If not, please specify your notice period"
    assert not kinds.misfit(ask_, "notice_period", "fact:notice_period", "15 days", [])
    assert kinds.misfit("Would you coordinate with us during your notice period?", "notice_period", "fact:notice_period", "15 days", [])


@pytest.mark.parametrize("question, said", [
    ("Have you worked with TraceLink previously (i.e. Employee, Intern)", True), ("employment experience with UST in the past", True),
    ("Have you worked with Foobarix before?", None), ("Have you worked with Databricks before?", False), ("Have you previously worked for Oracle as an employee?", True), ("Experience with Kafka", False),
])
def test_a_company_is_told_from_a_skill(question, said):
    assert kinds.names_an_employer(question) is said


def test_the_applicants_own_employer_never_gets_the_no():
    assert ask("Have you previously worked for Citadel Labs as an employee or contractor? If Yes please provide your email address") is None


def test_a_statement_about_relatives_is_not_answered_as_a_question():
    assert ask("I understand that working with relatives in the group can create conflicts of interest") is None


def test_a_saved_place_is_no_answer_to_a_yes_or_no():
    q = "Will you need employment visa sponsorship now or in the future to work in your current location?"
    assert kinds.misfit(q, None, "learned:l26", "pune", []) and not kinds.misfit(q, None, "learned:l26", "No", [])
    assert ask(q) == "No"


WORK = {"_work": [{"title": "Analyst", "company": "Citadel Labs", "location": "Remote", "start": (2025, 6), "end": None, "current": True, "bullets": []}],
        "_education": [{"institution": "Example University, Dehradun", "field": "Computer Science", "degree": "B.Tech", "degree_full": "B.Tech", "score": "8", "start": (2021, 8), "end": (2025, 5)}]}


def form(fields, job=JOB, **values):
    facts = Facts(values={**VALUES, **WORK, **values}, answers=[])
    sent = [{"ref": str(i), "label": q, "group": g, "type": "select" if o else t, "options": o or [], "required": True} for i, (q, g, o, t) in enumerate(fields)]
    return [d.get("value") if d["action"] == "fill" else None for d in match_form(sent, facts, job)]


@pytest.mark.parametrize("label, value", [("Employer State", None), ("Company URL", None), ("Employer Phone", None), ("Employer City", None),
                                          ("Employer Country", "India"), ("Company Name", "Citadel Labs"), ("Job Title", "Analyst"), ("Location", "Remote"), ("Supervisor Title", None)])
def test_a_job_entry_gives_only_what_is_asked_of_that_job(label, value):
    assert form([(label, "Work Experience 1", None, "text")]) == [value]


def test_an_entrys_dates_are_its_own_and_not_the_new_jobs():
    got = form([("Date of Joining", "Work Experience 1", None, "date"), ("Date of Joining", "Education 1", None, "date"), ("State", "Education 1", None, "text")])
    assert str(got[0]).startswith("2025-06") and str(got[1]).startswith("2021-08") and got[2] is None


def test_the_employers_own_site_is_the_source():
    sites = ["Naukri", "wellsfargojobs.com", "Job Board Other", "Other Source"]
    assert form([("How Did You Hear About Us?", "", sites, "")], {**JOB, "company": "Wells Fargo"}) == ["wellsfargojobs.com"]


def test_lives_in_no_place_abroad_for_a_job_at_home():
    q, us = "Are you located in any of the following geographies?", ["Washington, DC / Maryland / Virginia (DMV area)", "Denver / Colorado"]
    assert form([(q, "", us, "")]) == [None]
    assert form([(q, "", [*us, "None of the above"], "")]) == ["None of the above"]
    assert form([(q, "", ["Gurugram", "Hyderabad", "None of the above"], "")]) == ["Gurugram"]  # the operator's rule: never a No at home


def test_three_preferred_places_are_three_places(monkeypatch):
    from src.autofill import reading
    monkeypatch.setattr(reading, "own_facts", lambda: {"preferred_location": {"value": ["Pune", "Chennai", "Kochi"]}})
    towns = ["Chennai", "Kochi", "Mumbai", "Pune"]
    assert form([(f"Preferred Location {n}", "", towns, "") for n in (1, 2, 3)]) == ["Pune", "Chennai", "Kochi"]


@pytest.mark.parametrize("options, value", [(["Nepal", "India", "United States"], "India"), (["Citizen", "Non-citizen"], "Citizen"), (["Permanent", "Temporary"], None)])
def test_citizenship_as_a_list(options, value):
    assert form([("Citizenship Status", "", options, "")]) == [value]
