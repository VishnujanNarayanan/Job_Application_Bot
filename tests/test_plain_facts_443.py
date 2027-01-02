"""Plain facts that a word of the question had sent astray (#443, practice forms of 2027-01-01). Made-up applicant."""

from datetime import date

import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

PROFILE = {
    "full_name": "Asha Rao", "first_name": "Asha", "last_name": "Rao", "phone": "9000000001", "phone_full": "+91 9000000001",
    "phone_country_code": "+91", "country": "India", "citizenship": "India", "city": "Kochi", "state": "Kerala",
    "address": "12 Rose House, Kadavanthra, Ernakulam, Kerala, India", "address_line1": "12 Rose House",
    "address_line2": "Kadavanthra, Ernakulam", "years_experience": 2, "notice_period": "15 days", "notice_days": 15,
    "current_company": "Acme Corp", "_work": [{"company": "Acme Corp", "title": "Engineer", "current": True}],
    "_education": [{"degree_full": "B.Tech Computer Science", "institution": "Example University", "start": (2018, 8), "end": (2022, 6)}],
}


def said(label, type_="text", options=(), company="", answers=(), **more):
    facts = Facts(values=dict(PROFILE), answers=list(answers))
    field = {"ref": "0", "label": label, "type": type_, "options": list(options), **more}
    return match_form([field], facts, job={"company": company, "title": "Engineer"}, today=date(2027, 1, 1), auto=True)[0]


@pytest.mark.parametrize("label", ["Phone - with the country code, such as +971", "PhoneWith the country code, such as +971",
                                   "Mobile number (include country code)", "Contact number with country code"])
def test_the_whole_number_where_the_code_is_to_be_in_it(label):
    assert said(label, "tel")["value"] == "+919000000001"


@pytest.mark.parametrize("label", ["Phone country code", "Country code"])
def test_the_code_alone_where_only_that_is_asked(label):
    assert said(label)["value"] == "+91"


@pytest.mark.parametrize("label,value", [
    ("Address Line1", "12 Rose House"), ("Address Line2", "Kadavanthra, Ernakulam"), ("Area, Road Name", "Kadavanthra, Ernakulam"),
    ("(Permanent Address) Landmark", "Kadavanthra, Ernakulam"), ("House Number, Building Name", "12 Rose House")])
def test_each_part_of_the_address_in_its_own_box(label, value):
    assert said(label)["value"] == value


def test_another_kind_of_area_is_no_address():
    assert said("Functional Area").get("value") != "Kadavanthra, Ernakulam"


@pytest.mark.parametrize("towns,pick", [(["Bengaluru", "Cochin"], "Cochin"), (["Bengaluru", "ERNAKULAM"], "ERNAKULAM"), (["Bengaluru", "Chennai"], None)])
def test_the_own_town_by_its_other_name_or_its_district_never_a_wished_one(towns, pick):
    wished = {"id": "l1", "source": "learned:l1", "asks": ["In which city would you prefer to work?"], "answer": "Bengaluru", "type": "select", "options": []}
    assert said("City", "select", towns, answers=[wished]).get("value") == pick


def test_the_district():
    assert said("District", "select", ["Alappuzha", "Ernakulam"])["value"] == "Ernakulam"


@pytest.mark.parametrize("question", ["Have you worked earlier with TCE ?", "Have you worked with TCE?", "Did you work with TCE in the past?"])
def test_the_company_by_its_initials_is_no_tool(question):
    assert said(question, "select", ["Yes", "No"], company="Talo Concrete Engineers Limited")["value"] == "No"


def test_a_name_nobody_knows_gets_no_yes_by_rule():
    assert said("Have you worked earlier with Foobarix?", "select", ["Yes", "No"])["action"] == "unknown"


def test_a_tool_keeps_its_yes():
    assert said("Have you worked earlier with Spark?", "select", ["Yes", "No"])["value"] == "Yes"
    assert said("Have you worked with AWS?", "select", ["Yes", "No"], company="Amazon Web Services")["value"] == "Yes"


@pytest.mark.parametrize("label,options,pick", [
    ("Experience In Months", [str(n) for n in range(12)], "0"), ("Experience Level", ["Fresher", "Experienced"], "Experienced"),
    ("Is it your highest level of completed education?", ["No", "Yes"], "Yes"), ("Mode of Education", ["Distance", "Open", "Regular"], "Regular"),
    ("If selected, how soon could you join after accepting an offer?", ["Immediately", "Within 15 days", "Within 30 days"], "Within 15 days")])
def test_choices_the_profile_settles(label, options, pick):
    assert said(label, "select", options)["value"] == pick


def test_months_alone_are_all_of_them():
    assert said("How many months of experience do you have?")["value"] == "24"


def test_may_use_my_details_is_agreed_to_and_no_upload():
    assert said("Acme may use my details and CV to consider me for this role", "checkbox", required=True)["value"] is True


def test_nothing_is_agreed_to_for_a_child():
    assert said("I hereby authorize Acme for processing Child’s personal data as required", "checkbox", required=False)["action"] != "fill"
    assert said("I hereby authorize Acme for processing my personal data as required", "checkbox", required=False)["value"] is True


def test_the_own_town_is_not_the_town_of_birth():
    born = {"id": "b", "key": "city_of_birth", "source": "answers:city_of_birth", "asks": ["city of birth"], "answer": "Aroor, Kerala"}
    assert said("City", "select", ["Abdu Nagar, Kerala", "Aroor, Kerala"], answers=[born]).get("value") is None


def test_the_town_of_a_job_done_from_home_is_no_list_of_wished_towns():
    """The job's "City" in LinkedIn's editor got the five towns saved for "where would you prefer to work?" (live, 2027-01-01)."""
    wished = {"id": "l1", "source": "learned:l1", "asks": ["In which city would you prefer to work?"], "answer": ["Bengaluru", "Pune"], "type": "multiselect", "options": []}
    facts = Facts(values={**PROFILE, "_work": [{"company": "Acme Corp", "title": "Engineer", "current": True, "location": "Remote"}]}, answers=[wished])
    got = match_form([{"ref": "0", "label": "City", "type": "text", "options": [], "group": "Work Experience 1"}], facts, job={}, auto=True)[0]
    assert "Pune" not in str(got.get("value"))


@pytest.mark.parametrize("question, said, enough", [
    ("How many years of experience do you have working internationally? What countries have you supported?", "2", False),
    ("How many years of experience do you have with SQL? (For example, 3)", "2", True),
    ("How many years have you worked with Python? How many with SQL?", "2", True),
    ("How many years of experience do you have with Python?", "2", True)])
def test_a_number_alone_is_no_answer_where_it_goes_on_to_ask_which(question, said, enough):
    from src.autofill.kinds import more_asked
    assert (more_asked(question, said) == "") is enough


@pytest.mark.parametrize("label, value", [
    ("Are you 18 years or above?", "Yes"), ("Are you 18 or over?", "Yes"),
    ("Are you 18 Years or above (for India or Middle East), 16 Years (for Europe) or 13 Years (for USA)?", "Yes")])
def test_of_age_however_it_is_put(label, value):
    facts = Facts(values={**PROFILE, "date_of_birth": "2000-02-03"}, answers=[])
    field = {"ref": "0", "label": label, "type": "combobox", "options": ["No Selection", "No", "Yes"], "required": True}
    assert match_form([field], facts, job={}, today=date(2027, 1, 1), auto=True)[0]["value"] == value


@pytest.mark.parametrize("labels, values", [
    (["Current CTC in lacs", "Current CTC in thousands"], ["5", "0"]),
    (["Current CTC in thousands"], ["500"]),
    (["Current CTC in thousands", "Expected CTC in lacs", "Expected CTC in thousands"], ["500", "7.5", "50"])])
def test_the_thousands_beside_the_lakhs_are_what_is_left_over(labels, values):
    from src.autofill.facts import Salary
    facts = Facts(values=dict(PROFILE), salary=Salary(current=5, expected_min=7.5), answers=[])
    got = match_form([{"ref": str(i), "label": l, "type": "text", "options": []} for i, l in enumerate(labels)], facts, job={}, auto=True)
    assert [str(d["value"]) for d in got] == values


@pytest.mark.parametrize("group, value", [("Education 1", "Yes"), ("Education 2", "No")])
def test_the_degree_given_first_is_the_highest(group, value):
    two = {**PROFILE, "_education": PROFILE["_education"] + [{"degree_full": "Certificate", "institution": "Example Institute", "start": (2021, 1), "end": (2021, 4)}]}
    field = {"ref": "0", "label": "Is it your highest level of completed education?", "type": "select", "options": ["No", "Yes"], "group": group}
    assert match_form([field], Facts(values=two, answers=[]), job={}, auto=True)[0]["value"] == value


@pytest.mark.parametrize("label", ["Are you on a Career Break?", "Are you currently on a career break?", "Currently on a career break"])
def test_whoever_has_a_job_is_on_no_break(label):
    assert said(label, "select", ["Yes", "No"])["value"] == "No"


@pytest.mark.parametrize("label", ["Have you ever had a career break?", "Career break duration (months)", "Reason for career break"])
def test_a_break_of_the_past_is_another_question(label):
    assert said(label, "text").get("source") != "fact:on_a_break_fact"


def test_without_a_job_now_the_break_is_not_denied():
    facts = Facts(values={**PROFILE, "_work": [{"company": "Acme Corp", "title": "Engineer", "current": False}]}, answers=[])
    assert match_form([{"ref": "0", "label": "Are you on a Career Break?", "type": "select", "options": ["Yes", "No"]}], facts, job={}, auto=True)[0]["action"] != "fill"


@pytest.mark.parametrize("label, value", [("Graduation Date (mm/yyyy)", "04/2025"), ("Graduation Date (YYYY-MM)", "2025-04"), ("Graduation Year", "2025"), ("Graduation Date", "2025"), ("Graduation Date (dd/mm/yyyy)", "2025")])
def test_the_month_of_the_degree_where_the_box_says_it_wants_one(label, value):
    facts = Facts(values={**PROFILE, "graduation_year": "2025", "graduation_month": "04/2025"}, answers=[])
    assert match_form([{"ref": "0", "label": label, "type": "text", "options": []}], facts, job={}, auto=True)[0]["value"] == value
