"""Application-form autofill (#154): facts, matching, the answer bank, the routes.

Every value here is invented. The repo is public; real answers live only in the
operator's gitignored data/ats_answers.yaml.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from src.autofill import bank
from src.autofill.facts import Facts, Salary, load_facts
from src.autofill.matcher import ats_of, match_form, pick_option, salary_text

PROFILE = {
    "personal": {
        "name": "Asha Rao", "email": "asha@example.com", "phone": "+91-90000-00000",
        "location": "Pune, Maharashtra, India", "github": "https://github.com/example",
        "linkedin": "https://linkedin.com/in/example", "certificates_link": "https://example.com/certs",
    },
    "work_experience": [
        {"company": "Old Freelance", "actual_title": "Freelancer", "employment_type": "freelance",
         "start_date": "2024-01", "end_date": "present"},
        {"company": "Acme Analytics", "actual_title": "Data Engineer", "employment_type": "employment",
         "start_date": "2025-01", "end_date": "present"},
    ],
    "education": [{"degree": "B.E. in Computer Engineering", "institution": "Example University",
                   "dates": "Aug 2020 - May 2024"}],
}

ANSWERS = """\
# my comment survives
salary:
  current_ctc_lpa: 4
  expected_min_lpa: 7
answers:
  notice_period:
    asks: ["notice period", "how soon can you join"]
    answer: "30 days"
  gender:
    asks: ["gender"]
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


def _field(label: str, ftype: str = "text", **kw) -> dict:
    return {"ref": kw.pop("ref", "f1"), "label": label, "type": ftype, **kw}


def _one(facts: Facts, label: str, ftype: str = "text", job: dict | None = None, **kw) -> dict:
    return match_form([_field(label, ftype, **kw)], facts, job)[0]


# ---------------------------------------------------------------------------
# Facts come from the profile and config, not typed twice
# ---------------------------------------------------------------------------

def test_profile_facts(facts: Facts) -> None:
    v = facts.values
    assert (v["first_name"], v["last_name"]) == ("Asha", "Rao")
    assert (v["phone_country_code"], v["phone"]) == ("+91", "9000000000")
    assert (v["city"], v["state"], v["country"]) == ("Pune", "Maharashtra", "India")
    # The salaried job still running, not a freelance engagement.
    assert (v["current_company"], v["current_title"]) == ("Acme Analytics", "Data Engineer")
    assert (v["degree"], v["field_of_study"], v["graduation_year"]) == ("B.E.", "Computer Engineering", "2024")
    # From config.yaml: portfolio link, years of experience, relocation.
    assert v["portfolio"].startswith("https://")
    assert "years_experience" in v
    assert v["willing_to_relocate"] == "Yes"


@pytest.mark.parametrize("field", [
    {"label": "Relocation Reason"}, {"label": "Length of Willing to Relocate"},
    {"label": "Comments", "context": "Willing to Relocate Relocation Reason"},
    {"label": "Comments", "type": "textarea", "context": "What is your notice period? No Yes Willing to Relocate No Yes Minimum Pay"},
    {"label": "Please provide the following details: Title, Department, Government Office, State and Country, Active or Retired."},
    {"label": "Do you have military experience?", "options": ["Yes", "No"], "required": True},
])
def test_what_is_only_near_a_yes_question_is_not_answered_yes(facts: Facts, field) -> None:
    """Photon, 2026-12-27: its reason, length and comments boxes said "Yes, I'm open to relocating."; service in
    an army is no skill."""
    d = match_form([{"ref": "1", "type": "text", "options": [], "required": False, **field}], facts)[0]
    assert d["action"] == "unknown", d


@pytest.mark.parametrize("question, options, value", [
    ("Are you a Citizen of India?", ["Yes", "No"], "Yes"),
    ("Are you an Indian citizen?", ["Yes", "No"], "Yes"),
    ("Are you a US citizen?", ["Yes", "No"], "No"),
    ("Are you a citizen or national of the United States?", ["Yes", "No"], "No"),
    ("Is your most recent country of citizenship one of the following countries: Cuba, Iran, North Korea (DPRK), or Syria?", ["Yes", "No"], "No"),
    ("If you are not a Citizen of India, do you have a work visa or OCI?", ["Yes", "No", "Not applicable"], "Not applicable"),
    ("If you are not a Citizen of India, do you have a work visa or OCI?", ["Yes", "No"], "No"),
])
def test_a_named_countrys_citizen_is_answered_from_the_citizenship(facts: Facts, question, options, value) -> None:
    """American Express, 2026-12-27: "Are you a Citizen of India?" got No, "Are you a US citizen?" would have got Yes."""
    facts.values["citizenship"] = "India"
    job = {"company": "American Express", "location": "Bengaluru, India"}
    d = match_form([{"ref": "1", "label": question, "type": "radio", "options": options, "required": True}], facts, job=job)[0]
    assert (d["action"], str(d.get("value"))) == ("fill", value), d


def test_answers_file_shorthand_overrides_a_fact(files) -> None:
    profile, answers = files
    answers.write_text(ANSWERS.replace("answers:\n", "answers:\n  city: Bengaluru\n"))
    assert load_facts(profile, answers).values["city"] == "Bengaluru"


# ---------------------------------------------------------------------------
# Salary: middle of the advert's range, never below the floor
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lo,hi,want", [
    (8, 12, 10),      # a range: its middle
    (3, 5, 7),        # middle below the floor: the floor
    (None, None, 7),  # nothing stated: the floor
    (9, None, 9),     # "9+ LPA": the stated minimum
    (None, 20, 7),    # "up to 20": no middle, the floor stands
])
def test_expected_ctc(lo, hi, want) -> None:
    assert Salary(current=4, expected_min=7).expected(lo, hi) == want


@pytest.mark.parametrize("label,ftype,want", [
    ("Expected CTC (in LPA)", "text", "7"),
    ("Expected CTC in lakhs", "number", "7"),
    ("Expected salary per month (INR)", "number", "58333"),
    ("Expected CTC (INR)", "number", "700000"),
    ("Expected CTC", "number", "700000"),
    ("Expected CTC", "text", "700000"),
    ("Desired salary (USD)", "text", "7955"),        # 7 LPA at the config's 88 rupees a dollar
    ("Desired salary in $", "text", "7955"),
    ("Desired salary per month (USD)", "text", "663"),
    ("Desired salary (ZAR)", "text", None),          # no rate: asked
    ("Current CTC in L.P.A", "text", "7"),
    ("Expected CTC (exact amount)", "text", "700000"),
    ("Expected CTC in numbers", "text", "700000"),
])
def test_salary_units_follow_the_label(label, ftype, want) -> None:
    assert salary_text(7, label, ftype)[0] == want


@pytest.mark.parametrize("hint,ftype,want", [
    ("e.g. 12.5", "text", "7"),
    ("e.g. 6 LPA", "text", "7"),
    ("e.g. 1500000", "text", "700000"),
    ("e.g. 15,00,000", "number", "700000"),
    ("", "text", "700000"),
])
def test_with_no_unit_the_boxs_example_says_which(hint, ftype, want) -> None:
    """ "Expected CTC" with no unit: the box's placeholder shows LPA or rupees (#290)."""
    assert salary_text(7, "Expected CTC", ftype, hint)[0] == want


def test_a_numbers_only_location_box_gets_the_pin_code(files) -> None:
    """LinkedIn's "Current Location?" box that takes only digits: the PIN code, not a city (#290)."""
    profile, answers = files
    answers.write_text(ANSWERS.replace("answers:\n", 'answers:\n  postal_code: "411001"\n'))
    facts = load_facts(profile, answers)
    box = _one(facts, "Current Location?", id="single-line-text-form-component-abc-numeric")
    assert (box["action"], box["value"]) == ("fill", "411001")
    assert _one(facts, "Current Location?", "number")["value"] == "411001"
    assert _one(facts, "Current Location?")["value"] == "Pune, Maharashtra, India"


def test_salary_fields_are_filled_never_doubted(facts: Facts) -> None:
    # The salary is the same for every company (operator, 2026-12-10): filled, never asked.
    d = _one(facts, "What is your desired Salary?*", job={"salary_min_lpa": 10, "salary_max_lpa": 14})
    assert (d["key"], d["action"], d["value"]) == ("expected_ctc", "fill", "1200000")
    d = _one(facts, "What is your Current CTC and Expected CTC? Please provide variable details as well.")
    assert d["key"] == "ctc_both" and d["action"] == "fill"
    assert d["value"] == "Current CTC: 4 LPA; Expected CTC: 7 LPA"
    assert _one(facts, "Current CTC (in LPA)")["value"] == "4"
    assert _one(facts, "Desired salary (USD)")["action"] == "fill"   # converted (operator, 2026-12-11)


# ---------------------------------------------------------------------------
# Labels -> keys
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("label,key", [
    ("Full name ✱", "full_name"),
    ("Name", "full_name"),
    ("What is your Legal First Name?", "first_name"),
    ("Last Name*", "last_name"),
    ("Surname", "last_name"),
    ("Email address", "email"),
    ("Current location", "location"),
    ("City of Residence", "city"),
    ("Current company", "current_company"),
    ("Company name", "current_company"),
    ("LinkedIn Profile", "linkedin"),
    ("GitHub URL", "github"),
    ("Other website", "portfolio"),
    ("Total years of experience", "years_experience"),
    ("Highest qualification", "degree"),
    ("Year of passing", "graduation_year"),
    ("Are you willing to relocate to Bangalore?", "willing_to_relocate"),
])
def test_label_to_key(facts: Facts, label: str, key: str) -> None:
    assert _one(facts, label)["key"] == key


@pytest.mark.parametrize("label", [
    "Hiring manager name", "Referrer name", "Name of your university", "Why do you want to join our company?",
    "Twitter URL", "Emergency contact phone",
])
def test_labels_that_are_not_the_applicant(facts: Facts, label: str) -> None:
    d = _one(facts, label)
    assert d["key"] not in ("full_name", "current_company", "phone"), d


def test_generic_label_uses_the_surrounding_text(facts: Facts) -> None:
    d = _one(facts, "Attach", "file", context="Resume/CV")
    assert d["action"] == "resume"
    assert _one(facts, "Attach", "file", context="Cover Letter")["action"] == "skip"
    assert _one(facts, "Attach", "file", context="Cover Letter", required=True)["action"] == "unknown"


def test_attribute_fallback(facts: Facts) -> None:
    # Lever names its company field "org" and labels it plainly; Workday uses ids.
    assert _one(facts, "", name="org")["key"] == "current_company"
    assert _one(facts, "", automation_id="legalNameSection_firstName")["key"] == "first_name"
    assert _one(facts, "Whatever", autocomplete="family-name")["key"] == "last_name"


def test_phone_national_only_beside_a_country_code_field(facts: Facts) -> None:
    alone = match_form([_field("Phone")], facts)[0]
    assert alone["value"] == "+91-90000-00000"
    pair = match_form([_field("Country Phone Code", "select", ref="a", options=["India (+91)", "Japan (+81)"]),
                       _field("Phone Number", ref="b")], facts)
    assert pair[0]["value"] == "India (+91)"
    assert pair[1]["value"] == "9000000000"


# ---------------------------------------------------------------------------
# Choices: the form's own option, never a near guess
# ---------------------------------------------------------------------------

def test_pick_option() -> None:
    assert pick_option(["Select...", "Yes", "No"], ["Yes"]) == "Yes"
    assert pick_option(["Yes, I am willing", "No"], ["Yes"]) == "Yes, I am willing"
    assert pick_option(["0-1 years", "1-3 years", "3+ years"], [1.5]) == "1-3 years"
    assert pick_option(["Less than 2 years", "2+ years"], ["1.5"]) == "Less than 2 years"
    assert pick_option(["Afghanistan", "India", "Indonesia"], ["India"]) == "India"
    assert pick_option(["Red", "Blue"], ["Yes"]) is None


def test_choice_without_a_matching_option_is_unknown(facts: Facts) -> None:
    d = _one(facts, "Are you willing to relocate?", "radio", options=["Maybe later", "Never"])
    assert d["action"] == "unknown"


def test_consent_box_is_never_ticked_unasked(facts: Facts) -> None:
    d = _one(facts, "I consent to the processing of my personal data.", "checkbox")
    assert d["action"] == "unknown"


def test_page_machinery_is_skipped(facts: Facts) -> None:
    assert _one(facts, "", "textarea", name="g-recaptcha-response")["action"] == "skip"


# ---------------------------------------------------------------------------
# The operator's own answers, matched on wording
# ---------------------------------------------------------------------------

def test_operator_answer_any_wording(facts: Facts) -> None:
    for label in ("Notice period", "What is your notice period?",
                  "What is your notice period? If you are already serving notice, mention your last day."):
        d = _one(facts, label)
        assert (d["action"], d["value"]) == ("fill", "30 days"), label


def test_null_answer_is_unknown(facts: Facts) -> None:
    assert _one(facts, "Gender", "radio", options=["Male", "Female"])["action"] == "unknown"


AGES = ["17 or younger", "18-20", "21-29", "30-39", "40-49", "50-59", "60 or older"]


def _with_answers(files, extra: str) -> Facts:
    profile, answers = files
    answers.write_text(answers.read_text() + extra)
    return load_facts(profile, answers)


def test_one_answer_covers_every_wording(files) -> None:
    """Answered once, a question is answered however a later form words it."""
    facts = _with_answers(files, """
  - ask: What gender do you identify as?
    type: radio
    options: [Female, Male, Non-binary]
    answer: Female
  - ask: I identify my ethnicity as Select all that apply
    type: checkbox_group
    answer: [Asian]
  - ask: What is your age range?
    type: radio
    options: %s
    answer: 21-29
""" % AGES)
    gender = ["Female", "Male", "Non-binary", "Prefer not to say"]
    assert _one(facts, "Gender", "radio", options=gender)["value"] == "Female"
    assert _one(facts, "What is your gender?", "select", options=gender)["action"] == "fill"
    eth = ["Asian", "White", "Black"]
    d = _one(facts, "What is your ethnicity?", "checkbox_group", options=eth)
    assert (d["action"], d["value"]) == ("fill", ["Asian"])
    # Different words, same list of options: the same question.
    d = _one(facts, "Which age bracket are you in?", "radio", options=AGES)
    assert (d["action"], d["value"]) == ("fill", "21-29")


def test_probably_same_question_is_filled_for_checking(files) -> None:
    facts = _with_answers(files, """
  - ask: Ethnicity
    type: text
    answer: Asian
""")
    d = _one(facts, "Race / Ethnicity", "text")
    assert (d["action"], d["value"]) == ("review", "Asian")


def test_yes_no_options_never_link_unrelated_questions(files) -> None:
    facts = _with_answers(files, """
  - ask: Are you willing to travel for work?
    type: radio
    options: [Yes, No, Prefer not to say]
    answer: "Yes"
""")
    d = _one(facts, "Have you ever been convicted of a crime?", "radio",
             options=["Yes", "No", "Prefer not to say"])
    assert d["action"] == "unknown"


def test_bank_skips_a_question_it_already_holds_in_other_words(files) -> None:
    profile, answers = files
    q = [{"question": "What is your age range?", "type": "radio", "options": AGES}]
    assert bank.record_unanswered(q, "lever/acme", answers) == 1
    later = [{"question": "What gender do you identify as?", "type": "radio",  # answers.gender
              "options": ["Female", "Male"]},
             {"question": "Age group", "type": "radio", "options": AGES}]
    assert bank.record_unanswered(later, "greenhouse/acme", answers) == 0


# ---------------------------------------------------------------------------
# The bank grows, and keeps the operator's file intact
# ---------------------------------------------------------------------------

def test_unknown_questions_are_appended_once(files) -> None:
    profile, answers = files
    q = [{"question": "Expected CTC in USD?", "type": "text", "options": []},
         {"question": "Do you hold a valid passport?", "type": "radio", "options": ["Yes", "No"]}]
    assert bank.record_unanswered(q, "lever/acme", answers) == 2
    # Same questions, other wording: not added again.
    again = [{"question": "Do you hold a valid passport", "type": "radio"},
             {"question": "Gender", "type": "radio"}]  # already in answers (null)
    assert bank.record_unanswered(again, "lever/other", answers) == 0
    text = answers.read_text()
    assert text.startswith("# my comment survives")
    data = yaml.safe_load(text)
    assert [e["ask"] for e in data["unanswered"]] == ["Expected CTC in USD?", "Do you hold a valid passport?"]
    assert data["unanswered"][1]["options"] == ["Yes", "No"]
    assert all(e["answer"] is None for e in data["unanswered"])


def test_a_filled_in_unanswered_entry_is_used(files) -> None:
    profile, answers = files
    bank.record_unanswered([{"question": "Do you hold a valid passport?", "type": "radio"}], "x", answers)
    answers.write_text(answers.read_text().replace("answer: null", "answer: 'Yes'"))
    facts = load_facts(profile, answers)
    d = _one(facts, "Do you hold a valid passport", "radio", options=["Yes", "No"])
    assert (d["action"], d["value"]) == ("fill", "Yes")


def test_bank_creates_the_file_and_handles_flow_empty_list(tmp_path: Path) -> None:
    fresh = tmp_path / "new.yaml"
    assert bank.record_unanswered([{"question": "Pronouns?", "type": "text"}], "x", fresh) == 1
    assert yaml.safe_load(fresh.read_text())["unanswered"][0]["ask"] == "Pronouns?"
    flow = tmp_path / "flow.yaml"
    flow.write_text("answers: {}\nunanswered: []\n")
    assert bank.record_unanswered([{"question": "Pronouns?", "type": "text"}], "x", flow) == 1
    assert len(yaml.safe_load(flow.read_text())["unanswered"]) == 1


def test_seen_log_has_questions_never_values(tmp_path: Path, facts: Facts) -> None:
    decisions = match_form([_field("Email"), _field("Notice period", ref="f2")], facts)
    seen = tmp_path / "seen.jsonl"
    bank.record_seen([{**d, "type": "text"} for d in decisions], "lever/acme", seen)
    body = seen.read_text()
    assert "Email" in body and "Notice period" in body
    assert "asha@example.com" not in body and "30 days" not in body


def test_ats_of() -> None:
    assert ats_of("https://jobs.lever.co/acme/123/apply") == "lever/acme"
    assert ats_of("https://job-boards.eu.greenhouse.io/roboyo/jobs/1") == "greenhouse/roboyo"
    assert ats_of("https://3m.wd1.myworkdayjobs.com/Search/job/x") == "workday/3m"
    assert ats_of("https://jobs.ashbyhq.com/Kong/abc/application") == "ashby/Kong"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, files, tmp_path):
    from fastapi.testclient import TestClient

    from src.endpoint import autofill
    from src.endpoint.app import app

    monkeypatch.setattr(autofill, "downloads_dir", lambda: None)  # never the real Downloads

    profile, answers = files
    monkeypatch.setattr(autofill, "load_facts", lambda: load_facts(profile, answers))
    monkeypatch.setattr(autofill, "_job_facts",
                        lambda job_id: {"found": True, "salary_min_lpa": 10, "salary_max_lpa": 14} if job_id else {})
    real_unanswered = bank.record_unanswered
    monkeypatch.setattr(bank, "record_unanswered", lambda q, s: real_unanswered(q, s, answers))
    monkeypatch.setattr(bank, "SEEN_PATH", tmp_path / "seen.jsonl")
    monkeypatch.setattr(bank, "OPENS_PATH", tmp_path / "opens.jsonl")
    real_seen, real_open = bank.record_seen, bank.record_open
    monkeypatch.setattr(bank, "record_seen", lambda f, s: real_seen(f, s, tmp_path / "seen.jsonl"))
    monkeypatch.setattr(bank, "record_open", lambda j, u, s: real_open(j, u, s, tmp_path / "opens.jsonl"))
    return TestClient(app)


def test_match_route_needs_the_header(client) -> None:
    r = client.post("/autofill/match", json={"url": "https://jobs.lever.co/acme/1", "fields": []})
    assert r.status_code == 403


def test_match_route(client, tmp_path: Path) -> None:
    body = {"url": "https://jobs.lever.co/acme/1/apply", "job_id": "lever-acme-1", "first": True,
            "fields": [_field("Full name", ref="a"), _field("Desired salary", ref="b"),
                       _field("Resume/CV", "file", ref="c"), _field("Do you have a car?", "radio", ref="d",
                                                                 options=["Yes", "No"])]}
    r = client.post("/autofill/match", json=body, headers={"X-JAB": "1"})
    assert r.status_code == 200
    out = r.json()
    by = {d["ref"]: d for d in out["decisions"]}
    assert by["a"]["value"] == "Asha Rao"
    assert by["b"]["value"] == "1200000"
    assert by["c"]["action"] == "resume"
    assert by["d"]["action"] == "unknown"
    assert out["resume"]["url"].endswith("/resume/lever-acme-1.pdf")
    assert out["new_questions"] == 1
    assert json.loads((tmp_path / "opens.jsonl").read_text())["job_id"] == "lever-acme-1"


def test_userscript_route_has_this_endpoint(client) -> None:
    r = client.get("/autofill/jab.user.js")
    assert r.status_code == 200
    assert "__JAB_" not in r.text
    assert "// ==UserScript==" in r.text
    assert "/autofill/jab.user.js" in r.text


def test_userscript_from_localhost_calls_localhost(client) -> None:
    r = client.get("http://localhost:8000/autofill/jab.user.js")
    assert "const ENDPOINT = 'http://localhost:8000';" in r.text
    assert "// @connect      localhost" in r.text
    other = client.get("http://evil.example/autofill/jab.user.js")
    assert "evil.example" not in other.text


# ---------------------------------------------------------------------------
# The Telegram Apply link
# ---------------------------------------------------------------------------

def test_tag_apply_url(monkeypatch) -> None:
    from src.notifications import tag_apply_url

    assert tag_apply_url("https://jobs.lever.co/a/1", "lever-a 1") == "https://jobs.lever.co/a/1#jab=lever-a%201"
    # A fragment-routed page keeps its route.
    assert tag_apply_url("https://x.example/#/job/1", "id") == "https://x.example/#/job/1"
    assert tag_apply_url("", "id") == ""


# ---------------------------------------------------------------------------
# The public catalog grows from what was seen
# ---------------------------------------------------------------------------

def test_catalog_sync_adds_new_questions_once(tmp_path: Path) -> None:
    from tools.ats_catalog_sync import new_entries

    catalog = tmp_path / "cat.yaml"
    catalog.write_text("questions:\n  - id: email\n    text: \"Email\"\n    type: text\n")
    seen = tmp_path / "seen.jsonl"
    rows = [{"seen_at": "greenhouse/a", "text": "What is your notice period?", "type": "text"},
            {"seen_at": "lever/b", "text": "What is your notice period", "type": "text"},
            {"seen_at": "lever/b", "text": "Email", "type": "text"}]
    seen.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    out = new_entries(seen, catalog)
    assert [(e["text"], e["seen_at"], e["kind"]) for e in out] == [
        ("What is your notice period?", ["greenhouse/a", "lever/b"], "unsorted")]


# ---------------------------------------------------------------------------
# Answers given once are reused (the operator answered the same questions
# again and again on the questions bot, 2026-12-03)
# ---------------------------------------------------------------------------

def test_a_saved_question_with_brackets_matches_itself() -> None:
    from src.autofill.matcher import LIKELY, question_score

    q = "Are you an OCI (Overseas Citizenship of India) Card Holder?"
    assert question_score(q, q, ["Yes", "No"], ["Yes", "No"]) >= LIKELY


def test_the_newest_of_equal_answers_wins(facts: Facts) -> None:
    # (A location filter is answered from the job's place, not saved answers: another question.)
    ask = "Are you comfortable working night shifts? (Interview needs one round in person)"
    old = {"key": None, "asks": [ask], "answer": "Yes", "choose": [], "source": "learned:l1", "asked": True}
    new = {**old, "answer": "No", "source": "learned:l2"}
    facts.answers.extend([old, new])
    d = _one(facts, ask, "radio", options=["Yes", "No"])
    assert d["source"] == "learned:l2"


@pytest.mark.parametrize("label, key", [
    ("What is your current/last CTC ?", "current_ctc"),
    ("What is your ECTC?", "expected_ctc"),
    ("What is your expected yearly gross total compensation for this position in your local currency?",
     "expected_ctc"),
])
def test_salary_wordings_seen_on_linkedin_use_the_saved_amounts(facts: Facts, label: str, key: str) -> None:
    d = _one(facts, label)
    assert d["key"] == key and d["action"] in ("fill", "review") and d.get("value")


@pytest.mark.parametrize("label, key", [
    ("What is your CTC?", "current_ctc"),            # a bare CTC is the current one (a 0 was sent once)
    ("What is your CTC expectation?", "expected_ctc"),
])
def test_bare_ctc_wordings_use_the_saved_amounts(facts: Facts, label: str, key: str) -> None:
    d = _one(facts, label)
    assert d["key"] == key and d["action"] in ("fill", "review") and d.get("value")


# ---------------------------------------------------------------------------
# Wrong answers found by reading every submitted form (2026-12-04)
# ---------------------------------------------------------------------------

def test_no_preference_is_never_a_no() -> None:
    # The work-mode answer's choices list "No preference" before "Yes": "5 days from office in
    # Pune, will you be comfortable?" (Yes / No) was sent as No.
    assert pick_option(["Yes", "No"], ["Any", "Flexible", "No preference", "Yes"]) == "Yes"
    assert pick_option(["Yes", "No"], ["No restrictions"]) is None
    assert pick_option(["Remote", "Hybrid", "No preference"], ["No preference"]) == "No preference"
    assert pick_option(["Yes", "No"], ["No"]) == "No"
    assert pick_option(["Yes", "No"], ["No, I do not"]) == "No"


@pytest.mark.parametrize("label, ftype, options, want", [
    ("Rate yourself in Python on a scale of 1-10", "text", [], "9"),
    ("On a scale of 1 to 5, how would you rate your SQL skills?", "radio", ["1", "2", "3", "4", "5"], "4"),
    ("Rate your SQL skills out of 10", "text", [], "9"),
    ("How would you rate your proficiency in Spark?", "select",
     ["Select an option", "Beginner", "Intermediate", "Advanced", "Expert"], "Advanced"),
    ("Expertise in Kafka", "select", ["Expert", "Advanced", "Intermediate", "Beginner"], "Advanced"),
    ("What is your proficiency level in Python?", "select", ["1", "2", "3", "4", "5"], "4"),
    ("How comfortable are you with Airflow? (1 = not at all, 5 = very)", "radio",
     ["1 - Not at all", "2", "3", "4", "5 - Very"], "4"),
    ("Rate your English communication", "radio", ["Poor", "Average", "Good", "Excellent"], "Good"),
])
def test_ratings_are_one_below_the_top(facts: Facts, label: str, ftype: str, options: list, want: str) -> None:
    d = _one(facts, label, ftype, options=options)
    assert d["key"] == "self_rating" and d["action"] == "fill" and str(d["value"]) == want


def test_a_count_with_numbered_options_is_no_rating(facts: Facts) -> None:
    d = _one(facts, "How many cloud platforms have you used in production?", "select",
             options=["1", "2", "3", "4", "5"])
    assert d["key"] != "self_rating"


@pytest.mark.parametrize("label, key", [
    ("CTC expected", "expected_ctc"), ("CTC - Expected", "expected_ctc"), ("ECTC", "expected_ctc"),
    ("What's your expected fixed CTC?", "expected_ctc"), ("Your CTC expectation?", "expected_ctc"),
    ("Desired salary", "expected_ctc"), ("Expected Salary in INR", "expected_ctc"),
    ("Current CTC", "current_ctc"), ("CTC current", "current_ctc"), ("CTC (current)", "current_ctc"),
    ("What's your current fixed CTC?", "current_ctc"), ("Last drawn salary", "current_ctc"),
])
def test_expected_and_current_ctc_are_never_swapped(facts: Facts, label: str, key: str) -> None:
    d = _one(facts, label)
    assert d["key"] == key
    other = {"expected_ctc": "current_ctc", "current_ctc": "expected_ctc"}[key]
    assert d["value"] != _one(facts, other.replace("_ctc", " CTC").replace("expected", "Expected")
                               .replace("current", "Current"))["value"]


def test_a_saved_salary_answer_never_fills_the_other_side(facts: Facts) -> None:
    facts.answers.append({"key": None, "asks": ["What's your expected fixed CTC?"], "answer": "9 LPA",
                          "choose": [], "source": "learned:l1", "asked": True})
    facts.answers.append({"key": None, "asks": ["Is your salary negotiable?"], "answer": "Yes",
                          "choose": [], "source": "learned:l2", "asked": True})
    assert _one(facts, "What's your current fixed CTC?").get("value") != "9 LPA"
    assert _one(facts, "Salary").get("value") != "Yes"


@pytest.mark.parametrize("label, ftype, key", [
    ("What is your salary?", "textarea", "current_ctc"),  # Mindera, Workable, 2026-12-14
    ("What is your salary?", "text", "current_ctc"),
    ("What's your annual salary?", "number", "current_ctc"),
    ("Salary", "textarea", "expected_ctc"),
    ("What is your expected salary?", "textarea", "expected_ctc"),
])
def test_a_salary_naming_no_side(facts: Facts, label: str, ftype: str, key: str) -> None:
    d = _one(facts, label, ftype)
    assert d["key"] == key
    assert d.get("value")
    want = _one(facts, "Current CTC" if key == "current_ctc" else "Expected CTC", ftype)["value"]
    assert d["value"] == want


def test_both_salaries_in_one_digits_box_are_asked(facts: Facts) -> None:
    d = match_form([_field("What is your current CTC and expected CTC?", "number")], facts)[0]
    assert d["action"] == "unknown"


@pytest.mark.parametrize("label, want", [
    ("Our budget is 8-12 LPA. What is your expected CTC?", (8, 12)),
    ("Expected CTC? (range 10 to 14 lakhs)", (10, 14)),
    ("Offering 800000 - 1200000 INR, expected CTC?", (8, 12)),
    ("Budget up to 12 LPA, expected CTC?", (None, 12)),
    ("12+ LPA expected?", (12, None)),
    ("What is your expected CTC for this 2-3 years role?", None),   # years, not money
    ("Expected CTC (in LPA)", None),
])
def test_a_salary_range_in_the_question_is_read(label: str, want) -> None:
    from src.autofill.matcher import ctc_range

    assert ctc_range(label) == want


def test_a_range_in_the_question_beats_the_advert(facts: Facts) -> None:
    # The middle of the question's own range, never below the floor (7 in the fixture).
    job = {"salary_min_lpa": 20, "salary_max_lpa": 30}
    assert _one(facts, "Our budget is 8-12 LPA. What is your expected CTC (in LPA)?", job=job)["value"] == "10"
    assert _one(facts, "Budget 4-6 LPA, expected CTC (in LPA)?", job=job)["value"] == "7"


def test_match_with_no_job_tag_offers_the_default_resume(client, monkeypatch, tmp_path: Path) -> None:
    from src.endpoint import autofill
    pdf = tmp_path / "default_resume.pdf"
    pdf.write_bytes(b"%PDF-1.4 general")
    monkeypatch.setattr(autofill, "DEFAULT_RESUME", pdf)
    body = {"url": "https://jobs.lever.co/acme/1/apply", "fields": [_field("Resume/CV", "file", ref="c")]}
    out = client.post("/autofill/match", json=body, headers={"X-JAB": "1"}).json()
    assert out["resume"]["url"].endswith("/autofill/default-resume.pdf")
    r = client.get("/autofill/default-resume.pdf")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 general"
    assert r.headers["content-type"] == "application/pdf"


def test_match_with_no_job_tag_and_no_default_resume_asks_you_to_attach(client, monkeypatch, tmp_path) -> None:
    from src.endpoint import autofill
    monkeypatch.setattr(autofill, "DEFAULT_RESUME", tmp_path / "missing.pdf")
    body = {"url": "https://jobs.lever.co/acme/1/apply", "fields": [_field("Resume/CV", "file", ref="c")]}
    assert client.post("/autofill/match", json=body, headers={"X-JAB": "1"}).json()["resume"] is None
    assert client.get("/autofill/default-resume.pdf").status_code == 404


def test_bots_never_overwrite_the_downloads_resume(client, monkeypatch) -> None:
    """The copy in Downloads is for the operator's own applications (#290). A bot's form (auto)
    uploads straight from /resume/<job_id>.pdf and leaves that copy alone, so it can never hold
    another job's resume for a hand application."""
    from src.endpoint import autofill

    copied: list[str] = []
    monkeypatch.setattr(autofill, "_copy_resume_soon", lambda job_id: copied.append(job_id) or True)
    base = {"url": "https://jobs.lever.co/acme/1/apply", "first": True, "fields": [_field("Resume/CV", "file", ref="c")]}
    out = client.post("/autofill/match", json={**base, "job_id": "lever-acme-1", "auto": True}, headers={"X-JAB": "1"}).json()
    assert copied == []
    assert out["resume"]["url"].endswith("/resume/lever-acme-1.pdf")   # the bot's own job, by id
    client.post("/autofill/match", json={**base, "job_id": "lever-acme-2"}, headers={"X-JAB": "1"})
    assert copied == ["lever-acme-2"]                                 # a form the operator opened


def test_a_rule_the_operator_confirmed_fills_without_a_doubt(files, monkeypatch, tmp_path) -> None:
    """#290: "keep" on Telegram confirms a rule; its answers are then filled, not outlined."""
    import src.autofill.facts as facts_mod
    import src.autofill.matcher as matcher_mod

    profile, answers = files
    answers.write_text(answers.read_text().replace("answers:\n", "answers:\n  citizenship: India\n", 1))
    f = load_facts(profile, answers)
    ask = "Are you legally authorized to work?"   # no country named: home assumed, outlined
    d = _one(f, ask, "radio", options=["Yes", "No"])
    assert (d["action"], d["value"], d["key"]) == ("review", "Yes", "work_authorization")
    monkeypatch.setattr(facts_mod, "CONFIRMED_PATH", tmp_path / "confirmed.yaml")
    facts_mod.confirm_rule("work_authorization")
    monkeypatch.setattr(matcher_mod, "confirmed_rules", facts_mod.confirmed_rules)
    d = _one(f, ask, "radio", options=["Yes", "No"])
    assert (d["action"], d["value"]) == ("fill", "Yes")


@pytest.mark.parametrize("label", ["Expected salary in JPY", "Expected salary (¥)"])
def test_a_salary_in_another_currency_is_asked_not_given_in_lpa(facts: Facts, label: str) -> None:
    """#290: Remote People asked "in RMB" and was given "6 LPA". A currency with no rate is asked."""
    assert _one(facts, label)["action"] == "unknown"


@pytest.mark.parametrize("label", ["What is your expected annual gross salary for this position ? (in RMB)",
                                   "Expected salary (in yuan)"])
def test_a_salary_in_rmb_is_given_in_yuan_never_in_lpa(facts: Facts, label: str) -> None:
    """A rate for CNY (2026-12-23): Remote People's RMB question gets a yuan figure, never "6 LPA"."""
    d = _one(facts, label)
    assert d["action"] in ("fill", "review") and "lpa" not in str(d["value"]).lower(), d


def test_years_asked_with_only_yes_no_is_yes(facts) -> None:
    """"How many years of X?" with only Yes / No (Graphient's Gen AI question): Yes, never asked."""
    d = _one(facts, "How many years of experience do you have building Gen AI applications?", "radio",
             options=["Yes", "No"])
    assert (d["action"], d.get("value")) == ("fill", "Yes")
    d = _one(facts, "How many years of experience do you have with Python?", "radio",
             options=["0-1 years", "1-3 years", "3+ years"])
    assert d.get("value") != "Yes"
