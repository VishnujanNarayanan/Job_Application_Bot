"""Wrong answers found by reading every application already sent (2026-12-25). Invented people and companies."""
import pytest

from src.autofill import facts as F
from src.autofill.facts import Facts, Salary, same_question
from src.autofill.matcher import match_form

VALUES = {"full_name": "Asha Rao", "first_name": "Asha", "phone": "9000000000", "email": "a@example.com", "current_company": "Initech",
          "current_title": "Data Engineer", "field_of_study": "Computer Science", "years_experience": 2, "how_heard": "Company website",
          "city": "Pune", "state": "Maharashtra", "location": "Pune, Maharashtra, India", "country": "India", "citizenship": "India",
          "salary_currency": "INR", "sponsorship_abroad": True}


def entry(key, asks, answer, choose=(), **kw):
    return {"key": key, "asks": asks, "answer": answer, "choose": list(choose), "only_if_required": False, "options": [], "company": None,
            "source": f"answers:{key}", "trusted": True, "asked": False, "by": None, "company_name": None, "not": [], **kw}


RULES = [entry("accommodation", ["reasonable accommodation"], "No"), entry("interest_level", ["interest in this role"], "High"),
         entry("current_variable", ["variable pay"], "0"), entry("relatives", ["related to"], "No"),
         entry("english", ["proficiency in english"], "Fluent", ["Fluent", "Proficient"])]


def say(q, options=(), type=None, job=None, answers=RULES, more=()):
    fields = [{"ref": "q", "label": q, "type": type or ("radio" if options else "text"), "options": list(options), "required": True}]
    fields += [{"ref": "m", "label": m, "type": "radio", "options": ["Yes", "No"], "required": True} for m in more]
    facts = Facts(values=dict(VALUES), salary=Salary(current=3, expected_min=6), answers=[dict(a) for a in answers])
    return match_form(fields, facts, job or {"company": "Acme", "location": "Pune, India"}, site="greenhouse/acme", auto=True)[0].get("value")


@pytest.mark.parametrize("q", [
    "Technical check: if you have experience in: 1/ iOS and Android mobile using React Native. 2/ Node.js endpoints.",
    "Do you have hands-on experience in leading major incidents, war rooms, or equivalent engineering incident field of study?",
    "What motivates you to choose Acme over your current employer?",
    "It is important to us to create an accessible interview experience. Please let us know what experience would help you.",
    "What experience do you have in HFT or blockchain/crypto space?",
    "Is there anything else you'd like the Hiring Manager to know about your interest in this role?",
    "Unrelated to your application: Were you familiar with Acme before you did hear about us?",
])
def test_a_fact_is_not_put_where_something_else_is_asked(q):
    assert say(q) is None


@pytest.mark.parametrize("q,want", [("Phone", "9000000000"), ("Current employer", "Initech"), ("Years of experience", "2"),
                                    ("Could you please share your current company?", "Initech"), ("Field of study", "Computer Science")])
def test_a_box_for_the_fact_still_gets_it(q, want):
    assert want in str(say(q)).replace("-", "")


@pytest.mark.parametrize("q", ["Are you related to a partner or employee? If yes, please provide his/her full name and your relationship."])
def test_a_relative_question_never_gets_the_applicants_name(q):
    assert say(q) == "No"


def test_able_to_do_the_job_is_not_the_accommodation_answer():
    assert say("Are you able to perform the essential functions of the job, with or without reasonable accommodation?", ["Yes", "No"]) == "Yes"
    assert say("Do you need a reasonable accommodation to perform the interview?", ["Yes", "No"]) == "No"


def test_vendor_staff_and_visa_help():
    assert say("Are you a current Vendor Worker? *Vendor Worker include contractors; consultants", ["Yes", "No"]) == "No"
    assert say("Would you require any help from Acme to file visa for you in the future?", ["Yes", "No"]) == "No"


@pytest.mark.parametrize("q,want", [
    ("What is your target annual salary range in your native currency?", "600000"),
    ("Based on your experience, what base salary range in local currency are you looking for?", "600000"),
    ("Most Recent/ Current Base Salary (incl. currency)", "300000"),
    ("What is your CTC? Please mention variable pay also", "300000"),
    ("Base Salary Currency", "INR"), ("Select the currency for your salary", "INR")])
def test_the_amount_and_the_currency(q, want):
    assert say(q) == want


def test_told_not_to_name_the_current_salary():
    v = say("What is your expected fixed salary? (Please provide a specific number, and do not mention your current salary.)")
    assert "600000" in v and "Current" not in v


def test_options_that_only_share_a_word():
    asian = [entry("ethnicity", ["race ethnicity"], "Asian")]
    assert say("Race / ethnicity", ["East Asian (Chinese / Japanese)", "South Asian (Indian / Nepali)", "White"], answers=asian).startswith("South")
    assert say("What is your proficiency in English?", ["C) Bilingual - I am fluent in both Spanish and English", "B) Proficient"]).startswith("B)")


def test_the_forms_own_country_decides_for_a_remote_job():
    q = "Will you now or in the future require sponsorship for employment visa status?"
    remote = {"company": "Acme", "location": "Remote"}
    assert say(q, ["Yes", "No"], job=remote, more=["Are you legally authorized to work in the United States?"]) == "Yes"
    assert say(q, ["Yes", "No"], job=remote, more=["Are you legally authorized to work in India?"]) == "No"


def test_an_answer_is_not_linked_to_a_question_inside_it(tmp_path):
    assert not same_question("Do you need a visa to remain in your current location?", "Current Location:")
    assert not same_question("How many years have you built backends with Node.js and PostgreSQL?", "Node.js")
    assert same_question("What is your current location?", "What is your current location")
    (tmp_path / "a.yaml").write_text('unanswered:\n- ask: "Current Location:"\n  answer: null\n')
    (tmp_path / "l.yaml").write_text('learned:\n- id: l1\n  ask: Do you need a visa to remain in your current location?\n  answer: "No"\n'
                                     '  replaces: "unanswered:Current Location:"\n  asked: true\n')
    facts = F.load_facts(profile_path=tmp_path / "none.json", answers_path=tmp_path / "a.yaml", learned_path=tmp_path / "l.yaml")
    assert [a["answer"] for a in facts.answers if "Current Location:" in a["asks"]] == [None]
    assert [a["answer"] for a in facts.answers if len(a["asks"][0]) > 30] == ["No"]


def test_education_and_work_location():
    ed = ["High School", "Some College", "Associate Degree", "Bachelor / Undergraduate Degree", "Master Degree"]
    facts = Facts(values={**VALUES, "degree": "B.Tech"}, answers=[])
    pick = lambda q, o: match_form([{"ref": "q", "label": q, "type": "combobox", "options": o, "required": True}], facts,  # noqa: E731
                                   {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0].get("value")
    assert pick("What is your current highest level of completed education?", ed).startswith("Bachelor")
    assert pick("Please confirm your current work location", ["Chennai", "Mumbai", "Other"]) == "Other"
    assert pick("Please confirm your current work location", ["Chennai", "Pune", "Other"]) == "Pune"


def test_wrong_answers_read_off_finished_forms():
    """M&G, Medline, GE HealthCare, Synechron and RIB (2026-12-25)."""
    from src.autofill.matcher import pick_option, salary_text
    facts = Facts(values={**VALUES, "citizenship": "India", "country": "India", "date_of_birth": "2000-01-01"}, answers=[])
    yn = ["Yes", "No"]
    ask = lambda q, t, o, loc="Pune, India": match_form(  # noqa: E731
        [{"ref": "q", "label": q, "type": t, "options": o, "required": True}], facts,
        {"company": "Acme", "location": loc}, site="workday/acme", auto=True)[0].get("value")
    lands = ["British Indian Ocean Territory", "India", "Indonesia"]
    assert ask("Primary Nationality", "combobox", lands) == "India"
    assert pick_option(lands[:1], ["Indian", "India"]) is None
    assert pick_option(["American Indian or Alaska Native", "Asian Indian"], ["Indian"]) == "Asian Indian"
    assert ask("Are you younger than 18 years old? Note: this question is used to avoid child labor issues", "combobox", yn) == "No"
    assert ask("Are you under 18?", "radio", yn) == "No"
    assert ask("Are you at least 18 years of age?", "radio", yn) == "Yes"
    assert ask("If you are under 18, can you provide a work permit?", "radio", yn) is None
    assert salary_text(6, "What is your current salary? Enter salary in full figures (e.g. For 6 Lakhs - enter 600000).", "text")[0] == "600000"
    assert salary_text(6, "Salary in lakhs", "text")[0] == "6"
    visa = "If you require visa to work in the location of this job post, please indicate your nationalities and your current visa status if any."
    assert ask(visa, "textarea", []) == "Not applicable (citizen of India)"
    assert ask(visa, "textarea", [], "Berlin, Germany") is None


def test_contract_work_for_the_company_is_not_being_employed():
    q = "Are you currently working, or have you worked, as third party labor or an independent contractor to Acme?"
    facts = Facts(values=VALUES, answers=[{"id": "currently_employed", "asks": ["are you currently working"], "answer": "Yes", "source": "answers:e"}])
    d = match_form([{"ref": "q", "label": q, "type": "combobox", "options": ["Yes", "No"], "required": True}], facts,
                   {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0]
    assert d.get("value") == "No"


def test_saved_answers_that_belong_to_another_question_or_company():
    """Synechron (2026-12-25)."""
    row = {"source": "learned:l1", "asked": True, "by": "llm", "options": None}
    facts = Facts(values=VALUES, answers=[
        {**row, "asks": ["Experience"], "answer": "Experience", "options": ["Fresher", "Experience"], "company_name": "Other Co"},
        {**row, "source": "learned:l2", "asks": ["Top 3 reasons to join us."], "answer": "I want to join Zenith Labs because of its data work and its people.",
         "company_name": "Zenith Labs"}])
    ask = lambda q, t, o, c: match_form([{"ref": "q", "label": q, "type": t, "options": o, "required": True}], facts,  # noqa: E731
                                        {"company": c, "location": "Pune"}, site="workday/x", auto=True)[0].get("value")
    assert ask("What are your Industry and Domain Experience?", "textarea", [], "Acme") is None
    assert ask("Experience", "combobox", ["Fresher", "Experience"], "Acme") == "Experience"
    assert ask("Top 3 reasons to join us.", "textarea", [], "Acme") is None
    assert "Zenith" in ask("Top 3 reasons to join us.", "textarea", [], "Zenith Labs")


def test_wrong_answers_sent_on_the_first_workday_day():
    """Synechron, Vanguard and Ecolab (2026-12-25)."""
    from src.autofill.matcher import salary_text
    facts = Facts(values={**VALUES, "degree": "B.Tech", "degree_full": "Bachelor of Technology"},
                  answers=[{"source": "learned:l1", "asked": True, "by": "llm", "asks": ["Degree"], "answer": "B.Eng", "options": ["B.Eng"]}])
    ask = lambda q, o: match_form([{"ref": "q", "label": q, "type": "combobox", "options": o, "required": True}], facts,  # noqa: E731
                                  {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0].get("value")
    yn = ["Yes", "No"]
    for q in ("Do you have a disability that would interfere with your ability to perform this job?",
              "Do you have any medical condition that may affect your ability to perform the job?",
              "Does anything limit your ability to carry out the duties of this role?"):
        assert ask(q, yn) != "Yes", q
    assert ask("Are you able to perform the essential functions of the job with or without reasonable accommodation?", yn) == "Yes"
    arts = ["Associate", "Bachelor of Arts", "Bachelor of Music"]
    assert ask("Degree", [*arts, "Bachelor of Technology"]) == "Bachelor of Technology"
    assert ask("Degree", [*arts, "Bachelor of Science", "Master of Science"]) == "Bachelor of Science"
    assert ask("Degree", [*arts, "Bachelor's Degree"]) == "Bachelor's Degree"
    assert ask("Degree", [*arts, "Other"]) == "Other"
    assert ask("Degree", ["Select One", "M.Eng", "B.Eng", "High School", "Other"]) == "B.Eng"
    assert ask("Highest education qualification", ["Banking Graduate", "Engineering Graduate", "Other Graduate"]) == "Engineering Graduate"
    assert ask("Degree", arts) is None
    for row in (["Graduation", "Post Graduation", "Others"], ["Others", "Post Graduate", "Graduate"], ["UG", "PG"]):
        assert ask("Education Level", row) == next(o for o in row if o in ("Graduation", "Graduate", "UG"))
    assert ask("Education Level", ["Bachelor's Degree", "Graduate"]) == "Bachelor's Degree"
    assert ask("Degree", ["High School", "Bachelors", "Masters"]) == "Bachelors"
    assert salary_text(6, "What's your desired annual salary? (Please express in your local currency. For example USD, CAD, EUR, etc)", "text")[0] == "600000"
    assert salary_text(6, "Expected salary in USD", "text")[0] != "600000"


def test_somebody_elses_contact_details_are_never_the_operators_own():
    """Comcast's past supervisor got the operator's own name (2026-12-25)."""
    facts = Facts(values={**VALUES, "full_name": "Asha Rao", "email": "asha@example.com", "phone": "+91 90000 00000"}, answers=[])
    ask = lambda q: match_form([{"ref": "q", "label": q, "type": "text", "options": [], "required": True}], facts,  # noqa: E731
                               {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0]
    for q in ("Please include the name and contact information for at least one past supervisor.", "Supervisor name",
              "Name and phone number of a professional reference", "Manager's email"):
        assert ask(q)["action"] == "unknown", q
    assert ask("Full name")["value"] == "Asha Rao"
    from src.autoapply import drafts
    assert drafts.kind({"question": "Please include the name and contact information for at least one past supervisor.", "options": [], "type": "text"}) is None
    assert ask("Phone number for the recruiter to reach you")["value"]


def test_a_loose_word_never_names_a_source_in_a_list():
    """Ecolab's list is an ordinary dropdown: "Internet" took "Internet Job Board - CareerBuilder" (sent 2026-12-25)."""
    facts = Facts(values={"how_heard": "Company website"}, answers=[])
    ask = lambda o: match_form([{"ref": "q", "label": "How Did You Hear About Us?", "type": "combobox", "options": o, "required": True}], facts,  # noqa: E731
                               {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0].get("value")
    boards = ["Agency", "Internet Job Board - CareerBuilder", "Internet Job Board - Monster", "Other Advertisement", "Online Ad"]
    assert ask([*boards, "Acme Careers Website"]) == "Acme Careers Website"
    assert ask([*boards, "Internet Job Board - Other", "Acme.com/Careers", "Acme Recruiter"]) == "Acme.com/Careers"  # Ecolab's list
    assert ask([*boards, "Internet Job Board - LinkedIn"]) == "Internet Job Board - LinkedIn"
    assert ask([*boards, "Other"]) == "Other"
    assert ask([*boards, "Other (please specify)"]) == "Other (please specify)"
    assert ask([*boards, "Internet Search"]) == "Internet Search"
    assert ask([*boards, "LinkedIn, Monster, Indeed or other Job Board"]) == "LinkedIn, Monster, Indeed or other Job Board"
    assert ask(["Job Board", "Referral"]) == "Job Board"
    assert ask(["Facebook", "Job Board/Job Portal", "LinkedIn"]) == "Job Board/Job Portal"
    assert ask(boards) is None


def test_a_yes_no_list_asks_only_what_comes_before_if_yes():
    """"Any relatives here? If yes, provide their name" over Yes / No took the details' answer (2026-12-25)."""
    answers = [{"key": "relatives", "asks": ["any relatives"], "answer": "No"},
               {"key": "relatives_details", "asks": ["if yes please provide their name"], "answer": "N/A"}]
    facts = Facts(values={**VALUES, "email": "asha@example.com", "gender": "Male"},
                  answers=answers + [{"key": "gender", "asks": ["gender"], "answer": "Male", "choose": ["Male"]}])
    ask = lambda q, o, t="combobox": match_form([{"ref": "q", "label": q, "type": t, "options": o, "required": True}], facts,  # noqa: E731
                                                {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0]
    assert ask("Do you have any relatives employed by the Company? If yes, please provide their name.", ["Yes", "No"])["value"] == "No"
    assert ask("Have you worked in this group of firms? If yes, please provide your email.", ["Yes", "No"]).get("value") != "asha@example.com"
    assert ask("Please Select One", ["Select One", "Decline to State", "Female", "Male"])["value"] == "Male"
    assert ask("Please Select One", ["Red", "Blue"])["action"] == "unknown"


def test_a_bare_details_box_is_a_follow_up_the_ai_never_fills():
    """BlackRock's "Please provide details." under a declaration got a summary of the resume (2026-12-25)."""
    from src.autoapply import drafts
    kind = lambda q: drafts.kind({"question": q, "options": [], "type": "textarea"})  # noqa: E731
    assert kind("Please provide details.") is None
    assert kind("Please provide further details below") is None
    assert kind("Please provide details of a project you are proud of") == "essay"


def test_a_notice_box_that_counts_days_gets_the_number():
    """athenahealth's "(Days required to Join)" took "0 days" for an empty box (2026-12-25)."""
    facts = Facts(values={**VALUES, "notice_days": 0}, answers=[])
    ask = lambda q: str(match_form([{"ref": "q", "label": q, "type": "text", "options": [], "required": True}], facts,  # noqa: E731
                                   {"company": "Acme", "location": "Pune"}, site="workday/acme", auto=True)[0]["value"])
    assert ask("Notice Period (Days required to Join)") == "0"
    assert ask("Notice period (in days)") == "0"
    assert ask("What is your notice period?") == "0 days"


def test_one_box_of_a_date_is_never_drafted():
    from src.autoapply import drafts
    for q in ("To month", "From year", "End Date Month"):
        assert drafts.kind({"question": q, "options": [], "type": "text"}) is None, q


def test_a_box_for_countries_never_gets_the_yes_of_work_rights() -> None:
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form

    saved = {"key": "other_work_countries", "asks": ["additional countries where you have work authorization"], "answer": "None",
             "choose": [], "source": "answers:other_work_countries", "trusted": True}

    def got(q, options=(), answers=(saved,)):
        f = {"ref": "q", "label": q, "type": "combobox" if options else "text", "options": list(options), "required": True}
        return match_form([f], Facts(values={"citizenship": "India"}, answers=list(answers)), {"location": "Pune, India"}, auto=True)[0].get("value")
    q = "Please list any additional countries where you have work authorization."
    assert got(q) == "None" and got(q, answers=()) is None
    assert got("Are you authorized to work in the country for which you are applying?", ["Yes", "No"]) == "Yes"
    assert got("Are you authorized to work in India?", ["Yes", "No"]) == "Yes"


def test_country_region_is_the_country_and_a_mislabelled_local_last_name() -> None:
    """Operator, 2026-12-28: Siemens' "Country/Region of citizenship" got the state; Walmart calls its box for
    the local last name "Local Given Name(s)"."""
    v = {**VALUES, "citizenship": "India", "country": "India", "first_name": "Asha", "last_name": "Rao"}

    def ask(label: str, options=(), **more):
        f = {"ref": "u0", "label": label, "type": "select" if options else "text", "options": list(options), **more}
        return match_form([f], Facts(values=dict(v), answers=[]), {"location": "Pune, India"})[0].get("value")

    lands = ["Ireland", "India", "Indonesia"]
    for label in ("Country/Region of citizenship", "Country/Region of Citizenship / Nationality", "Phone Country/Region", "Country / Region"):
        assert ask(label, lands) == "India", label
    for label in ("State/Region", "Region", "State / Province / Region"):
        assert ask(label) == "Maharashtra", label
    assert ask("Local Given Name(s)", id="name--legalName--lastNameLocal") == "Rao"
    assert ask("Local Given Name(s)", id="name--legalName--firstNameLocal") == ask("Local Given Name(s)") == ask("Local First Name") == "Asha"


def test_a_pick_from_a_list_is_not_typed_where_it_says_nothing():
    """"Experience" (beside "Fresher") was typed into a box called "Experience", "Outside-USA" into "Country" (2026-12-31)."""
    row = {"asked": True, "by": "llm", "company_name": "Other Co", "key": None}
    facts = Facts(values={**VALUES, "country": "India"}, answers=[
        {**row, "source": "learned:l1", "asks": ["Experience"], "answer": "Experience", "options": ["Fresher", "Experience"]},
        {**row, "source": "learned:l2", "asks": ["Country"], "answer": "Outside-USA", "options": ["USA", "Outside-USA"]},
        {**row, "source": "learned:l3", "asks": ["Gross or net?"], "answer": "gross", "options": ["gross", "net"]}])
    ask = lambda q, o=(): match_form([{"ref": "q", "label": q, "type": "select" if o else "text", "options": list(o), "required": True}], facts,  # noqa: E731
                                     {"company": "Acme", "location": "Pune"}, site="x", auto=True)[0].get("value")
    assert ask("Experience") != "Experience" and ask("Country") == "India"
    assert ask("Gross or net?") == "gross"
    # only for a bare label, and never a Yes: these questions carry the words "yes", "country" and "state" themselves
    said = [("By selecting Yes, I consent to receive messages at the phone number above.", "Yes"),
            ("Do you have working rights within the country that this job is based in?", "Yes"),
            ("Which best describes your experience with state management?", "Some exposure")]
    held = Facts(values={**VALUES, "country": "India", "state": "Punjab"}, answers=[
        {**row, "source": f"learned:k{i}", "asks": [q], "answer": v, "options": [v, "Other"]} for i, (q, v) in enumerate(said)])
    for q, v in said:
        got = match_form([{"ref": "q", "label": q, "type": "text", "options": [], "required": True}], held, {"company": "Acme", "location": "Pune"}, site="x", auto=True)[0]
        assert got.get("value") == v, q
    assert ask("Experience", ["Fresher", "Experience"]) == "Experience" and ask("Country", ["USA", "Outside-USA"]) == "Outside-USA"
