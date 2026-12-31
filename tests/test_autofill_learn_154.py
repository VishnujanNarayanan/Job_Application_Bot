"""Autofill (#154): answers worked out per form, preferences, and learning from submits.

Every value here is invented. The repo is public; real answers live only in the
operator's gitignored data/ats_answers.yaml and data/ats_learned.yaml.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from src.autofill.facts import Facts, load_facts
from src.autofill.learn import record_submission
from src.autofill.matcher import country_in, match_form

TODAY = date(2026, 11, 27)
AGES = ["17 or younger", "18-20", "21-29", "30-39", "40-49", "50-59", "60 or older"]

PROFILE = {"personal": {"name": "Asha Rao", "email": "asha@example.com", "phone": "+91-90000-00000",
                        "location": "Pune, Maharashtra, India"}}

ANSWERS = """\
# kept
salary:
  current_ctc_lpa: 4
  expected_min_lpa: 7
answers:
  notice_days: 10
  date_of_birth: 2000-03-04
  citizenship: India
  sponsorship_abroad: true
  preferred_name: Ash
  address: 1 Example Road, Pune, Maharashtra, India, 411001
  address_line1: 1 Example Road
  postal_code: "411001"
  how_heard: Company website
  pronouns:
    asks: ["pronouns", "preferred pronouns"]
    answer: They/them
    only_if_required: true
    choose: ["Prefer not to say", "Decline to state", "They/them"]
  work_mode:
    asks: ["work mode", "work arrangement", "working from office"]
    answer: Open to remote, hybrid or on-site
    choose: ["Any", "Flexible", "Yes", "Hybrid", "Remote", "On-site", "Onsite"]
  twelfth:
    asks: ["12th percentage", "class xii percentage"]
    answer: "85%"
  negotiable:
    asks: ["salary negotiable", "ctc negotiable", "negotiable"]
    answer: "Yes"
  travel:
    asks: ["willing to travel"]
    answer: "Yes"
  travel_abroad:
    asks: ["travel internationally"]
    answer: Within India for now
  relatives:
    asks: ["relatives working", "any relatives"]
    answer: "No"
  gender:
    asks: ["gender"]
    answer: null
  notice:
    asks: ["serving notice"]
    answer: null
unanswered:
"""


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    profile = tmp_path / "master_profile.json"
    profile.write_text(json.dumps(PROFILE))
    answers = tmp_path / "ats_answers.yaml"
    answers.write_text(ANSWERS)
    return profile, answers


@pytest.fixture
def facts(files) -> Facts:
    return load_facts(*files)


def _one(facts: Facts, label: str, ftype: str = "text", job: dict | None = None, site: str = "",
         **kw) -> dict:
    field = {"ref": "f1", "label": label, "type": ftype, **kw}
    return match_form([field], facts, job, site=site, today=TODAY)[0]


def _fill(d: dict) -> tuple[str, object]:
    return d["action"], d.get("value")


# ---------------------------------------------------------------------------
# Worked out per form
# ---------------------------------------------------------------------------

def test_notice_period_in_any_shape(facts) -> None:
    assert _fill(_one(facts, "Notice period")) == ("fill", "10 days")
    assert _fill(_one(facts, "Notice period (in days)", "number")) == ("fill", "10")
    opts = ["Immediate", "0-15 days", "16-30 days", "More than 30 days"]
    # The option that fits the notice, not "Immediate" (operator, 2026-12-10).
    assert _fill(_one(facts, "What is your notice period?", "radio", options=opts)) == ("fill", "0-15 days")


def test_start_date_is_notice_days_from_today(facts) -> None:
    assert _fill(_one(facts, "Earliest start date")) == ("fill", "7 December 2026")
    assert _fill(_one(facts, "Earliest start date", "date")) == ("fill", "2026-12-07")
    assert _one(facts, "Start date", placeholder="DD/MM/YYYY")["value"] == "07/12/2026"
    assert _one(facts, "Start date", placeholder="MM/DD/YYYY")["value"] == "12/07/2026"
    # A date in a work-history section is not the start date.
    assert _one(facts, "Employment start date")["action"] == "unknown"


def test_date_of_birth_and_age(facts) -> None:
    assert _one(facts, "Date of birth")["value"] == "4 March 2000"
    assert _one(facts, "Age", "number")["value"] == "26"
    assert _one(facts, "What is your age range?", "radio", options=AGES)["value"] == "21-29"
    assert _one(facts, "Are you at least 18 years of age?", "radio", options=["Yes", "No"])["value"] == "Yes"


@pytest.mark.parametrize("question,job,expected", [
    ("Are you legally authorized to work in India?", None, ("fill", "Yes")),
    ("Are you legally authorized to work in the United States?", None, ("fill", "No")),
    ("Are you authorised to work in the UK?", None, ("fill", "No")),
    ("Will you require visa sponsorship to work in the US?", None, ("fill", "Yes")),
    ("Will you now or in the future require sponsorship?", {"location": "Bengaluru, Karnataka, India"},
     ("fill", "No")),
    ("Will you now or in the future require sponsorship?", {"location": "Berlin, Germany"}, ("fill", "Yes")),
    # No country anywhere: home is assumed, and outlined for checking.
    ("Will you now or in the future require sponsorship?", None, ("review", "No")),
    ("Are you legally authorized to work in the country where this job is located?", None, ("review", "Yes")),
])
def test_work_authorization_follows_the_country(facts, question, job, expected) -> None:
    assert _fill(_one(facts, question, "radio", job=job, options=["Yes", "No"])) == expected


def test_country_in() -> None:
    assert country_in("Work in the U.S.") == "united states"
    assert country_in("Would you join us in Pune?") is None  # "us" is not the US
    assert country_in("India or the UK") is None  # two countries: not sure


def test_how_heard(facts) -> None:
    assert _one(facts, "How did you hear about us?")["value"] == "Company website"
    opts = ["LinkedIn", "Company Website", "Referral"]
    assert _one(facts, "How did you hear about this job?", "select", options=opts)["value"] == "Company Website"
    linked = _one(facts, "How did you hear about this job?", "select", options=opts, job={"site": "linkedin"})
    assert linked["value"] == "Company Website"  # wherever it was found (operator, 2026-12-28)
    only = _one(facts, "How did you hear about this job?", "select", options=["LinkedIn", "Referral", "Campus"], job={"site": "linkedin"})
    assert only["value"] == "LinkedIn"  # no other true choice there
    for own in ("Career Homepage", "Company Career Website", "Career Websites"):
        got = _one(facts, "How did you hear about us?", "select", options=["LinkedIn Job Posting", "Employee", own, "Others"], job={"site": "linkedin"})
        assert got["value"] == own


def test_portfolio_company_question_is_not_the_portfolio_link(facts) -> None:
    """#290: "employed by a Vista portfolio company?" (Yes/No) is no link to the operator's work."""
    q = ("Are you currently employed by a Vista portfolio company? Or have you ever taken a pre-employment "
         "assessment with a Vista portfolio company?")
    assert _one(facts, q, "select", options=["Yes", "No"])["key"] != "portfolio"
    assert _one(facts, "Portfolio URL")["key"] == "portfolio"
    assert _one(facts, "Website")["key"] == "portfolio"


def test_how_heard_names_the_employers_own_careers_page(facts) -> None:
    """#290: on MongoDB's form "Careers page" also sits inside "College Careers Page / Event",
    listed first. The employer's page by name comes before the generic words."""
    opts = ["College Careers Page / Event", "MongoDB Careers Page", "LinkedIn", "Other"]
    got = _one(facts, "How did you learn about this job?", "select", options=opts,
               job={"company": "MongoDB", "site": "ats:greenhouse"})
    assert got["value"] == "MongoDB Careers Page"
    got = _one(facts, "How did you hear about us?", "select", options=["Razorpay Website", "Careers page event"],
               job={"company": "Razorpay Software Private Limited"})
    assert got["value"] == "Razorpay Website"


def test_address_fields(facts) -> None:
    assert _one(facts, "Address")["value"].startswith("1 Example Road, Pune")
    assert _one(facts, "Address line 1")["value"] == "1 Example Road"
    assert _one(facts, "PIN code")["value"] == "411001"
    assert _one(facts, "Zip / Postal code")["value"] == "411001"
    assert _one(facts, "Email address")["key"] == "email"


def test_preferred_name(facts) -> None:
    assert _one(facts, "Preferred first name")["value"] == "Ash"
    assert _one(facts, "First name")["value"] == "Asha"


def test_negotiable_is_a_yes_no_not_a_figure(facts) -> None:
    d = _one(facts, "Is your expected CTC negotiable?", "radio", options=["Yes", "No"])
    assert _fill(d) == ("fill", "Yes")


def test_the_closer_question_wins(facts) -> None:
    assert _one(facts, "Are you willing to travel?", "radio", options=["Yes", "No"])["value"] == "Yes"
    # "Within India for now" is no option: the Yes/No is left for the operator.
    d = _one(facts, "Are you willing to travel internationally?", "radio", options=["Yes", "No"])
    assert d["action"] == "unknown"
    assert _one(facts, "Are you willing to travel internationally?")["value"] == "Within India for now"


def test_a_fact_that_is_no_option_falls_back_to_answers(facts) -> None:
    facts.values["current_company"] = "Acme Analytics"
    q = "Do you have friends or family working at the company?"
    d = _one(facts, q, "radio", options=["Yes", "No"])
    assert d["action"] == "unknown"  # read as "company", and no stored answer fits
    d = _one(facts, "Do you have any relatives working at the company?", "radio", options=["Yes", "No"])
    assert _fill(d) == ("fill", "No")
    assert _one(facts, "Current company")["value"] == "Acme Analytics"


# ---------------------------------------------------------------------------
# Preferences for choices; only-if-required; numbers
# ---------------------------------------------------------------------------

def test_choose_picks_the_first_preference_present(facts) -> None:
    opts = ["He/him", "She/her", "They/them", "Prefer not to say"]
    assert _one(facts, "Pronouns", "radio", options=opts, required=True)["value"] == "Prefer not to say"
    assert _one(facts, "Pronouns", "radio", options=opts[:3], required=True)["value"] == "They/them"


def test_only_if_required_text(facts) -> None:
    assert _one(facts, "Pronouns")["action"] == "skip"
    assert _fill(_one(facts, "Pronouns", required=True)) == ("fill", "They/them")


def test_choose_ticks_every_preference_in_a_group(facts) -> None:
    d = _one(facts, "Work mode", "checkbox_group", options=["Remote", "Hybrid", "Onsite"])
    assert sorted(d["value"]) == ["Hybrid", "Onsite", "Remote"]
    yes = _one(facts, "Are you comfortable working from office?", "radio", options=["Yes", "No"])
    assert yes["value"] == "Yes"


def test_number_box_gets_the_number(facts) -> None:
    assert _one(facts, "12th percentage", "number")["value"] == "85"
    assert _one(facts, "12th percentage")["value"] == "85%"


# ---------------------------------------------------------------------------
# Learning from what is submitted
# ---------------------------------------------------------------------------

def _learn(files, fields, url="https://jobs.lever.co/acme/1/apply", job=None):
    profile, answers = files
    return record_submission(fields, url, job, path=answers.with_name("ats_learned.yaml"),
                             answers_path=answers, today=TODAY)


def _sub(question, value, source=None, filled=None, ftype="text", options=None):
    return {"question": question, "value": value, "source": source, "filled": filled, "type": ftype,
            "options": options or []}


def test_a_typed_answer_is_learned_then_trusted(files) -> None:
    q = "Do you hold a valid passport?"
    assert _learn(files, [_sub(q, "Yes", ftype="radio", options=["Yes", "No"])])["added"] == 1
    facts = load_facts(*files)
    d = _one(facts, "Do you have a valid passport?", "radio", options=["Yes", "No"])
    assert _fill(d) == ("review", "Yes")  # learned once: outlined
    src = d["source"]
    assert src.startswith("learned:")
    for _ in range(2):
        assert _learn(files, [_sub(q, "Yes", src, "Yes", "radio")])["confirmed"] == 1
    d = _one(load_facts(*files), "Do you hold a valid passport", "radio", options=["Yes", "No"])
    assert _fill(d) == ("fill", "Yes")  # submitted unchanged twice: trusted
    # A wording that is only probably the same stays outlined, however trusted.
    d = _one(load_facts(*files), "Do you have a valid passport?", "radio", options=["Yes", "No"])
    assert d["action"] == "review"


def test_a_correction_replaces_the_file_answer(files) -> None:
    facts = load_facts(*files)
    d = _one(facts, "12th percentage")
    assert d["source"] == "answers:twelfth"
    assert _learn(files, [_sub("12th percentage", "86%", d["source"], d["value"])])["added"] == 1
    again = _one(load_facts(*files), "What was your Class XII percentage?")
    assert _fill(again) == ("review", "86%")
    learned = yaml.safe_load(files[1].with_name("ats_learned.yaml").read_text())["learned"]
    assert learned[0]["replaces"] == "answers:twelfth"


def test_a_corrected_learned_answer_keeps_history(files) -> None:
    _learn(files, [_sub("Languages known", "English")])
    src = _one(load_facts(*files), "Languages known")["source"]
    assert _learn(files, [_sub("Languages known", "English, Hindi", src, "English")])["corrected"] == 1
    row = yaml.safe_load(files[1].with_name("ats_learned.yaml").read_text())["learned"][0]
    assert row["answer"] == "English, Hindi"
    assert row["confirms"] == 0
    assert row["history"] == [{"answer": "English", "until": "2026-11-27"}]


def test_an_answer_for_a_waiting_question_fills_it(files) -> None:
    # "gender" sits in the answers file with answer: null.
    _learn(files, [_sub("What is your gender?", "Female", ftype="radio", options=["Female", "Male"])])
    d = _one(load_facts(*files), "Gender", "select", options=["Male", "Female", "Prefer not to say"])
    assert _fill(d) == ("review", "Female")


@pytest.mark.parametrize("field", [
    _sub("Expected CTC", "9 LPA"),
    _sub("Why do you want to join us?", "Because."),
    _sub("Cover letter", "Dear team"),
    _sub("Tell us about a project", "word " * 40, ftype="textarea"),
    _sub("Email", "asha@example.com", "fact:email", "asha@example.com"),
    _sub("Resume", "cv.pdf", ftype="file"),
    _sub("I agree to the privacy notice", "Yes", ftype="checkbox"),
    _sub("Portfolio", ""),
])
def test_not_worth_keeping(files, field) -> None:
    assert _learn(files, [field]) == {"added": 0, "corrected": 0, "confirmed": 0}


def test_an_unchanged_file_answer_is_not_copied(files) -> None:
    assert _learn(files, [_sub("12th percentage", "85%", "answers:twelfth", "85%")])["added"] == 0


def test_company_questions_stay_with_the_company(files) -> None:
    _learn(files, [_sub("Have you previously worked at Acme?", "Yes", ftype="radio")],
           url="https://jobs.lever.co/acme/1/apply", job={"company": "Acme"})
    row = yaml.safe_load(files[1].with_name("ats_learned.yaml").read_text())["learned"][0]
    assert row["company"] == "lever/acme"
    facts = load_facts(*files)
    here = _one(facts, "Have you previously worked at Acme?", "radio", site="lever/acme", options=["Yes", "No"])
    assert here["value"] == "Yes"
    elsewhere = _one(facts, "Have you previously worked at Acme?", "radio", site="lever/other",
                     options=["Yes", "No"])
    assert elsewhere["action"] == "unknown"


def test_learned_file_is_valid_yaml_with_header(files) -> None:
    _learn(files, [_sub("Languages known", "English")])
    text = files[1].with_name("ats_learned.yaml").read_text()
    assert text.startswith("# Answers learned from forms you submitted")
    assert yaml.safe_load(text)["learned"][0]["ask"] == "Languages known"
    assert files[1].read_text() == ANSWERS  # the operator's own file is untouched


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, files):
    from fastapi.testclient import TestClient

    from src.endpoint import autofill
    from src.endpoint.app import app

    monkeypatch.setattr(autofill, "downloads_dir", lambda: None)  # never the real Downloads

    profile, answers = files
    monkeypatch.setattr(autofill, "_job_facts", lambda job_id: {"company": "Acme"} if job_id else {})
    monkeypatch.setattr(autofill, "record_submission",
                        lambda fields, url, job: record_submission(
                            fields, url, job, path=answers.with_name("ats_learned.yaml"), answers_path=answers))
    return TestClient(app)


def test_learn_route(client, files) -> None:
    body = {"url": "https://jobs.lever.co/acme/1/apply", "job_id": "j1",
            "fields": [{"question": "Languages known", "type": "text", "value": "English"}]}
    assert client.post("/autofill/learn", json=body).status_code == 403
    r = client.post("/autofill/learn", json=body, headers={"X-JAB": "1"})
    assert r.status_code == 200
    assert r.json()["added"] == 1


def test_userscript_reports_submits(client) -> None:
    js = client.get("/autofill/jab.user.js").text
    assert "/autofill/learn" in js
    assert "// @grant        GM_setValue" in js


def test_more_ats_wordings_290(facts) -> None:
    """Questions met on live Ashby and Keka forms (#290)."""
    assert _one(facts, "Where have you most recently worked?")["key"] == "current_company"
    assert _one(facts, "Available To Join (in days)")["key"] == "notice_period"


def test_relatives_in_the_first_degree_is_not_an_education_question_290(facts) -> None:
    """NICE's "Do you have any first degree/blood relatives working at NICE?" was answered
    "B.Tech": the word "degree" read it as the education question."""
    d = _one(facts, "Do you have any first degree/blood relatives working at NICE?")
    assert d.get("key") != "degree" and d.get("value") != "B.Tech"
    assert _one(facts, "Highest degree")["key"] == "degree"


def test_a_long_answer_given_on_the_questions_bot_is_kept() -> None:
    """#290: Workable's required "Summary" box: answered once on Telegram, never asked again."""
    from src.autofill.learn import worth_keeping

    long = "Data engineer building Python and SQL pipelines on AWS, with Spark, Airflow and dbt, " * 3
    assert not worth_keeping({"question": "Summary", "value": long, "type": "textarea"})
    assert worth_keeping({"question": "Summary", "value": long, "type": "textarea", "asked": True})


def test_an_asked_answer_is_kept_for_its_own_wording(files) -> None:
    """Answered on the questions bot: saved under the wording asked, so the next form fills it.
    A placeholder only probably the same ("Valid Indian Passport", 0.70) is not where it goes:
    the matcher fills only at SAME, and the operator was asked again (#290)."""
    profile, answers = files
    answers.write_text(ANSWERS + "  - ask: Do you have a Valid Indian Passport ?\n    type: select\n"
                       "    options: ['Yes', 'No']\n    answer: null\n")
    indian = dict(_sub("Do you have a Valid Indian Passport ?", "Yes", ftype="select", options=["Yes", "No"]),
                  asked=True)
    assert _learn(files, [indian])["added"] == 1  # the row that answer sits on
    q = "Do you have a valid passport?"
    field = dict(_sub(q, "Yes", ftype="radio", options=["Yes", "No"]), asked=True)
    assert _learn(files, [field])["added"] == 1  # its own row, not a correction of the other
    d = _one(load_facts(*files), q, "radio", options=["Yes", "No"])
    assert _fill(d) == ("fill", "Yes")


# ---------------------------------------------------------------------------
# Workday (Accenture), 2026-12-18: the walk-through's real labels
# ---------------------------------------------------------------------------

def test_address_line_3_is_left_empty(facts) -> None:
    """Workday's Address Line 3 got the whole address (it matched "address")."""
    assert _fill(_one(facts, "Address Line 1")) == ("fill", "1 Example Road")
    for label in ("Address Line 3", "Address Line 4", "Address 3"):
        assert _one(facts, label)["action"] != "fill" or _one(facts, label)["value"] != "1 Example Road, Pune, Maharashtra, India, 411001"


ACCENTURE = {"company": "Accenture", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}


@pytest.mark.parametrize("question,expected", [
    ("All individuals employed by Accenture must possess valid and current authorization to work in the country "
     "of employment. As such, are you currently legally authorized to work in the country where this job is located?", "Yes"),
    ("Accenture is committed to not hiring employees who are not of the minimum legal age to work. For individuals "
     "under the age of 18 we have to confirm that they are legally entitled to work. Are you at least 18 years of age?", "Yes"),
])
def test_accenture_workday_questions(facts, question, expected) -> None:
    d = _one(facts, question, "select", job=ACCENTURE, options=["Select One", "Yes", "No"])
    assert _fill(d) == ("fill", expected)


@pytest.mark.parametrize("question", [
    "At your current employer, are you currently working on a project with Accenture or have you worked on a "
    "project with Accenture in the past 24 months?",
    "Is your current employer a client of ours?",
])
def test_a_yes_no_question_naming_the_employer_is_not_its_name(facts, question) -> None:
    """Accenture's Workday (2026-12-18): this was answered "Acme Corp" off the current-employer rule."""
    for kind, opts in (("select", ["Select One", "Yes", "No"]), ("text", [])):
        d = _one(facts, question, kind, job=ACCENTURE, options=opts)
        assert d.get("key") != "current_company", d


@pytest.mark.parametrize("label", ["Current Employer", "Current company name", "Your current employer"])
def test_the_employer_box_still_gets_its_name(facts, label) -> None:
    assert _one(facts, label)["key"] == "current_company"


PUMA_POOL = ("I agree that PUMA may transfer my candidate profile to a candidate pool (pipeline) where the P&O "
             "department can access my candidate information. I am aware that I can request to withdraw my consent "
             "to be placed in a candidate pool at any time by emailing careers@example.com.")


@pytest.mark.parametrize("opts", [["Select One", "Yes", "No"], []])
def test_a_consent_asked_as_yes_no_is_agreed(facts, opts) -> None:
    """Workday (PUMA, 2026-12-18): a required consent as a Yes/No dropdown was asked on Telegram."""
    d = match_form([{"ref": "f1", "label": PUMA_POOL, "type": "select", "options": opts, "required": True}],
                   facts, None, auto=True, today=TODAY)[0]
    assert d["action"] == "fill" and str(d["value"]) == "Yes"


def test_a_fact_to_confirm_is_not_a_consent(facts) -> None:
    d = match_form([{"ref": "f1", "label": "I confirm that I have 10 years of experience in SAP", "type": "select",
                     "options": ["Yes", "No"], "required": True}], facts, None, auto=True, today=TODAY)[0]
    assert d.get("key") != "consent_box"


@pytest.mark.parametrize("question", ["Are you authorized to lawfully work in India?",
                                      "Are you legally entitled to work in India?",
                                      "Are you legally allowed to work in the country of this role?"])
def test_work_authorisation_with_a_word_between(facts, question) -> None:
    """Crowe's Workday (2026-12-18): "authorized to lawfully work" was asked on Telegram."""
    d = _one(facts, question, "select", job=ACCENTURE, options=["Select One", "Yes", "No"])
    assert _fill(d) == ("fill", "Yes")


@pytest.mark.parametrize("question", ["Did you work here before?", "Have you ever worked for us?",
                                      "Are you a former employee of this company?"])
def test_worked_here_before_without_the_name_is_no(facts, question) -> None:
    """Littelfuse's Workday (2026-12-18): "Did you work here before?" was asked on Telegram."""
    d = _one(facts, question, "radio", job={"company": "Littelfuse"}, options=["Yes", "No"])
    assert _fill(d) == ("fill", "No")


@pytest.mark.parametrize("question", [
    "Have you read the Littelfuse Privacy Policy? https://www.littelfuse.com/about-us/privacy-policy.aspx",
    "Do you agree to the terms in our Privacy Policy?"])
def test_a_policy_asked_as_a_question_is_agreed(facts, question) -> None:
    """Littelfuse's Workday (2026-12-18): both were asked on Telegram."""
    d = match_form([{"ref": "f1", "label": question, "type": "radio", "options": ["Yes", "No"], "required": True}],
                   facts, None, auto=True, today=TODAY)[0]
    assert d["action"] == "fill" and str(d["value"]) == "Yes"


def test_a_question_about_a_fact_is_not_a_policy(facts) -> None:
    d = match_form([{"ref": "f1", "label": "Do you agree to relocate to Pune?", "type": "radio", "options": ["Yes", "No"],
                     "required": True}], facts, None, auto=True, today=TODAY)[0]
    assert d.get("key") != "consent_box"


MICRON_START = ["Immediately after offer acceptance", "Within 1 month after offer acceptance",
                "Within 2 months after offer acceptance", "More than 2 months after offer acceptance"]


@pytest.mark.parametrize("question", ["When would you be available if an offer was accepted?", "How soon can you join?"])
def test_notice_against_ranges_goes_by_days(facts, question) -> None:
    """Micron's Workday (2026-12-18): a learned "15" took "More than 2 months"; 15 days is within 1 month."""
    facts.values["notice_days"] = 15
    d = _one(facts, question, "select", options=MICRON_START)
    assert _fill(d) == ("fill", "Within 1 month after offer acceptance")


def test_a_placeholder_option_does_not_make_two_questions_one() -> None:
    """JLL (2026-12-18): both lists "Select One / Yes / No"; the relatives question got the background
    check's Yes (and Accenture's non-compete a Yes the same way)."""
    from src.autofill.matcher import question_score, SAME

    o = ["Select One", "Yes", "No"]
    assert question_score("Are you related to a current company employee?",
                          "Are you willing to submit background checks required by company or our clients?", o, o) < SAME


WIPRO_NOTICE = ["0", "15", "30", "45", "60", "90"]


@pytest.mark.parametrize("answer", ["0-15 days", "0 - 15 days", "15 days", "15"])
def test_notice_range_answer_against_bare_numbers_goes_by_days(facts, answer) -> None:
    """Wipro's SuccessFactors "Notice Period (in days)" lists bare numbers (2026-12-21): a saved
    "0-15 days" took "0" by its first digit, 16 applications told 0 days. A range is read by its
    upper end, and bare numbers are days: 15."""
    facts.values["notice_days"] = 15
    facts.values["notice_period"] = answer
    d = _one(facts, "Notice Period (in days)", "combobox", options=WIPRO_NOTICE)
    assert _fill(d) == ("fill", "15")


def test_notice_between_bare_numbers_takes_the_next_one_up(facts) -> None:
    facts.values["notice_days"] = 20
    d = _one(facts, "Notice Period (in days)", "select", options=WIPRO_NOTICE)
    assert _fill(d) == ("fill", "30")


def test_bare_number_notice_list_with_a_placeholder(facts) -> None:
    facts.values["notice_days"] = 15
    d = _one(facts, "Notice Period (in days)", "select", options=["Select One"] + WIPRO_NOTICE)
    assert _fill(d) == ("fill", "15")
