"""A box without choices: an answer in another form than asked, or a saved word met in a question about something else, is taken back (#443)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.kinds import misfit
from src.autofill.matcher import match_form


@pytest.mark.parametrize("q, source, said", [
    ("Please say when you could begin. month", "fact:notice_period", "15 days"),
    ("Do you have experience with SQL? Describe it.", "fact:skill_experience", "Yes"),
    ("Have you managed teams before? If yes, what was the team size?", "fact:skill_experience", "Yes"),
    ("Which best describes your right to work?", "fact:work_authorization", "Yes"),
    ("What is your current country, city, and timezone?", "fact:country", "India"),
    ("The institution where you completed your highest education is located in which State?", "fact:university", "Some University"),
    ("What tools or approaches have you used for state management (like Redux)?", "fact:state", "Punjab"),
    ("What about this role, and Acme as a company, aligns with what you are looking for next?", "fact:current_company", "Other Co"),
    ("Which AI software do you use in your day-to-day work? Please share name of software.", "fact:full_name", "A Person"),
    ("Enter the Roll number of your Highest Education Qualification", "fact:degree", "B.Tech"),
    ("What is your salary expectation? Please say in which currency.", "fact:salary_currency", "INR"),
    ("Are you employed on a part-time or after hours basis in the securities industry?", "answers:currently_employed", "Yes"),
    ("I confirm that I am 18+ years of age", "fact:age", "24"),
    ("Do you have your 12th class pass certificate?", "answers:twelfth", "80%"),
])
def test_an_answer_of_another_form_is_taken_back(q, source, said):
    assert misfit(q, source.split(":")[1], source, said, [])


@pytest.mark.parametrize("q, source, said", [
    ("Please say when you could begin. month", "fact:start_date", "01"),
    ("What is your expected pay per month", "fact:expected_ctc", "50000"),
    ("Do you have experience with SQL?", "fact:skill_experience", "Yes"),
    ("Do you have experience with SQL? Describe it.", "learned:l1", "Yes. I built reports with SQL for two years at work"),
    ("Do you have relatives here? If yes, please provide their names.", "answers:relatives", "No"),
    ("In what city and state is your primary residence? (e.g. San Jose, CA)", "fact:location", "Ludhiana, Punjab, India"),
    ("This role needs someone to be located in Pune, India. Please confirm your location below.", "fact:location", "Ludhiana, Punjab, India"),
    ("If your school is not listed above, please enter your school name here.", "fact:university", "Some University"),
    ("What is the name of the company you are working for at the moment?", "fact:current_company", "Other Co"),
    ("Please provide the name of your current employer, followed by past employers:", "fact:current_company", "Other Co"),
    ("Do you consider yourself a part of the LGBTQ+ community?", "answers:lgbtq", "I don't wish to answer"),
    ("City, state, zip code or remote", "fact:postal_code", "141001"),
])
def test_a_fitting_answer_stays(q, source, said):
    assert not misfit(q, source.split(":")[1], source, said, [])


def test_with_choices_the_list_says_what_fits():
    assert not misfit("Do you have experience with SQL? Describe it.", "skill_experience", "fact:skill_experience", "Yes", ["Yes", "No"])


@pytest.mark.parametrize("q", ["Please indicate your earliest availability to begin employment. ", "What is your notice period? "])
def test_the_start_date_in_three_boxes(q):
    from datetime import date

    fields = [{"ref": p, "label": q + p, "type": "text", "options": [], "required": True} for p in ("day", "month", "year")]
    got = match_form(fields, Facts(values={"notice_days": 15, "notice_period": "15 days"}), {"company": "Acme"}, today=date(2027, 1, 4))
    assert all(str(d.get("value") or "0").isdigit() for d in got)


@pytest.mark.parametrize("question, required, ticked", [
    ("(Required) Allow us to process your personal information.", True, True),
    ("Permit Acme Corp to store my personal data", True, True),
    ("Allow us to send you marketing emails", True, False),
    ("Allow us to keep your details for future job opportunities emails", False, False),
])
def test_a_needed_leave_to_use_the_data_is_given(question, required, ticked):
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form
    f = {"ref": "q", "label": question, "type": "checkbox", "options": [], "required": required}
    got = match_form([f], Facts(values={"country": "India"}, answers=[]), {"company": "Acme"}, site="x", auto=True)[0]
    assert (got.get("action") == "fill" and got.get("value") is True) == ticked


@pytest.mark.parametrize("question, options, said", [
    ("Acme may use automated tools such as AI to support review of your application for this role. If you prefer not to have it processed by these tools, you can opt-out.", ["Select One", "Opt-In", "Opt-Out"], "Opt-In"),
    ("Acme may use AI-assisted tools to support certain stages of the recruitment process. Do you consent to their use?", ["Select One", "Yes", "No"], "Yes"),
    ("Did you use AI tools to write your application?", ["Yes", "No"], None),
    ("Receive job alerts by text message", ["Opt-In", "Opt-Out"], None),
])
def test_a_notice_on_the_employers_ai_is_consented_to(question, options, said):
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form
    f = {"ref": "q", "label": question, "type": "combobox", "options": options, "required": True}
    got = match_form([f], Facts(values={"country": "India"}, answers=[]), {"company": "Acme"}, site="x", auto=True)[0]
    assert (got.get("value") if got.get("action") == "fill" and got.get("source") == "fact:consent_box" else None) == said, got


@pytest.mark.parametrize("label, options, said", [
    ("Notice period", ["Immediate", "Available in 1 month (30 days)", "Available in 2 months (60 days)", "More than 2 months (> 60 days)"], "Available in 1 month (30 days)"),
    ("Notice period", ["Available in 2 months (60 days)", "More than 2 months (> 60 days)"], "Available in 2 months (60 days)"),
    ("Availability", ["Available in 2 months (60 days)", "More than 2 months (> 60 days)"], "Available in 2 months (60 days)"),
    ("Availability", ["Full time", "Part time"], None),
    ("What is your official notice period? Is it negotiable?", [], "15 days, and it is negotiable."),
    ("What is your official notice period?", [], "15 days"),
])
def test_the_notice_is_matched_by_its_length_never_by_its_figure(label, options, said):
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form
    f = {"ref": "q", "label": label, "type": "combobox" if options else "text", "options": options, "required": True}
    got = match_form([f], Facts(values={"country": "India", "notice_days": 15}, answers=[]), {"company": "Acme"}, site="x", auto=True)[0]
    assert (got.get("value") if got.get("action") == "fill" else None) == said, got


def test_a_bare_figure_is_not_matched_across_units():
    from src.autofill.matcher import pick_option
    assert pick_option(["Available in 1 month (30 days)", "More than 2 months (> 60 days)"], ["15"]) is None
    assert pick_option(["Less than 6 months", "1-3 years"], ["2"]) == "1-3 years"


def test_a_yes_does_not_answer_which_ones():
    from src.autofill.kinds import misfit
    q = "Have you worked with Acme Cloud? Which services have you used?"
    assert misfit(q, "skill_experience", "fact:skill_experience", "Yes", []) and not misfit("Have you worked with Acme Cloud?", "skill_experience", "fact:skill_experience", "Yes", [])


def test_a_city_code_is_the_postal_code():
    """Atlas Copco's "ZIP / City Code" was taken for two questions and left empty; "City Code" alone got the town's name."""
    from src.autofill.kinds import wrong_form
    from src.autofill.matcher import _key_for
    for label in ("ZIP / City Code", "City Code", "Postal/City code"):
        assert _key_for({"label": label, "type": "text"}, {}) == "postal_code"
        assert not wrong_form(label, "postal_code", "fact:postal_code", "560001")
    assert _key_for({"label": "City", "type": "text"}, {}) != "postal_code"
    assert wrong_form("ZIP / City", "postal_code", "fact:postal_code", "560001") == "asks for several things at once"


def test_a_phone_code_written_with_a_space():
    """Taleo (Dassault): "+ 91" stands between "+ 90" and "+ 911"."""
    from src.autofill.facts import Facts
    from src.autofill.matcher import _key_for, match_form
    codes = ["Not Specified", "+ 1", "+ 1 340", "+ 90", "+ 911", "+ 91", "+ 92"]
    facts = Facts(values={"phone_country_code": "+91", "country": "India", "phone": "+91-90000-00000"})
    got = match_form([{"ref": "u0", "label": "Phone country code", "type": "select", "options": codes, "required": True}], facts)
    assert (got[0]["action"], got[0]["value"]) == ("fill", "+ 91")
    for label in ("Cellular Number.", "Cell Number"):
        assert _key_for({"label": label, "type": "text"}, {}) == "phone"


def test_the_most_recent_entry_is_marked_as_it():
    """BrassRing (Infinite): "This is my most recent work experience" stayed empty, and the end date of the current job was asked for."""
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form
    job = {"title": "Engineer", "company": "Acme", "location": "", "start": "2025-06", "end": "", "current": True, "bullets": []}
    facts = Facts(values={"_work": [job, {**job, "current": False, "end": "2025-05"}], "_education": []})
    ask = lambda n: match_form([{"ref": "u0", "label": "This is my most recent work experience", "type": "checkbox", "group": f"Work Experience {n}", "options": []}], facts)[0].get("value")
    assert ask(1) in ("Yes", True) and ask(2) in ("No", False)
