"""Autofill (#154) on Workday-style forms: sections, dropdown alternatives, drop zones,
the resume copy to Downloads. Every value here is invented."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from src.autofill.facts import education_entries, load_facts, work_entries
from src.autofill.matcher import match_form
from src.endpoint import autofill

PROFILE = {
    "personal": {"name": "Asha Rao", "email": "asha@example.com", "phone": "+91-90000-00000",
                 "location": "Pune, Maharashtra, India"},
    "work_experience": [
        {"company": "Side Gig", "actual_title": "Freelancer", "employment_type": "freelance",
         "start_date": "2024-08", "end_date": "2025-06", "location": "Pune, India"},
        {"company": "Acme Analytics", "actual_title": "Data Engineer", "employment_type": "employment",
         "start_date": "2025-06", "end_date": "present", "location": "Remote"},
        {"company": "No Dates", "actual_title": "Hobby", "start_date": "", "end_date": ""},
    ],
    "education": [{"degree": "B.Tech in Computer Science (Big Data)", "institution": "Example University",
                   "dates": "Sep 2021 - May 2025", "score": "CGPA 8.1"}],
}
ANSWERS = """\
answers:
  prefix: Ms.
unanswered:
"""


@pytest.fixture
def facts(tmp_path: Path):
    (tmp_path / "p.json").write_text(json.dumps(PROFILE))
    (tmp_path / "a.yaml").write_text(ANSWERS)
    return load_facts(tmp_path / "p.json", tmp_path / "a.yaml")


def _one(facts, label, ftype="text", **kw):
    return match_form([{"ref": "f1", "label": label, "type": ftype, **kw}], facts, {}, today=date(2026, 11, 27))[0]


def test_entries_newest_first() -> None:
    rows = work_entries(PROFILE)
    assert [r["company"] for r in rows] == ["Acme Analytics", "Side Gig"]  # undated entries dropped
    assert rows[0]["current"] and rows[0]["start"] == (2025, 6)
    edu = education_entries(PROFILE)[0]
    assert (edu["degree"], edu["field"], edu["start"], edu["end"]) == ("B.Tech", "Computer Science (Big Data)",
                                                                       (2021, 9), (2025, 5))


@pytest.mark.parametrize("label,ftype,group,expected", [
    ("Job Title", "text", "Work Experience 1", "Data Engineer"),
    ("Company", "text", "Work Experience 1", "Acme Analytics"),
    ("Job Title", "text", "Work Experience 2", "Freelancer"),
    ("From month", "text", "Work Experience 1", "06"),
    ("From year", "text", "Work Experience 1", "2025"),
    ("To month", "text", "Work Experience 2", "06"),
    ("Location", "text", "Work Experience 2", "Pune, India"),
    ("From year", "text", "Education 1", "2021"),
    ("To (Actual or Expected) year", "text", "Education 1", "2025"),
    ("Overall Result (GPA)", "text", "Education 1", "8.1"),
])
def test_section_fields_come_from_that_entry(facts, label, ftype, group, expected) -> None:
    assert _one(facts, label, ftype, group=group)["value"] == expected


def test_current_job_ticks_and_skips_its_end_date(facts) -> None:
    assert _one(facts, "I currently work here", "checkbox", group="Work Experience 1")["value"] is True
    assert _one(facts, "I currently work here", "checkbox", group="Work Experience 2")["value"] is False
    assert _one(facts, "To month", group="Work Experience 1")["action"] == "skip"


def test_single_date_box_takes_its_format(facts) -> None:
    d = _one(facts, "From", placeholder="MM/YYYY", group="Work Experience 2")
    assert d["value"] == "08/2024"


def test_education_pick_lists_get_alternatives(facts) -> None:
    d = _one(facts, "Degree", "combobox", group="Education 1")
    assert d["value"] == "B.Tech"
    assert "Bachelor of Technology" in d["alts"] and "Bachelor's Degree" in d["alts"]
    d = _one(facts, "Field of Study", "prompt", group="Education 1")
    assert d["value"] == "Computer Science (Big Data)" and d["alts"] == ["Computer Science"]
    assert _one(facts, "School or University", "prompt", group="Education 1")["value"] == "Example University"


def test_a_section_beyond_the_profile_is_left(facts) -> None:
    assert _one(facts, "Job Title", group="Work Experience 3")["value"] == "Data Engineer"  # falls back to the table
    assert _one(facts, "From year", group="Work Experience 3")["action"] == "unknown"


def test_prefix_and_phone_device_type(facts) -> None:
    d = _one(facts, "Prefix", "combobox")
    assert d["value"] == "Ms." and "Ms" in d["alts"]
    d = _one(facts, "Phone Device Type", "combobox")
    assert d["value"] == "Mobile" and "Cell" in d["alts"]
    assert _one(facts, "Phone Number")["key"] == "phone"


def test_drop_zone_reads_the_heading(facts) -> None:
    d = _one(facts, "Drop files here or Select files", "file", context="Resume/CV Upload a file (5MB max) *")
    assert d["action"] == "resume"


def test_source_in_the_url_names_the_board(facts) -> None:
    job = autofill._with_source({}, "https://x.wd3.myworkdayjobs.com/job/apply?source=LinkedIn")
    assert job == {"site": "linkedin"}
    d = match_form([{"ref": "f", "label": "How Did You Hear About Us?", "type": "prompt"}], facts, job)[0]
    assert d["value"] == "Company website" and "LinkedIn" in d["alts"]  # the operator's rule of 2026-12-28; the board is the way out
    assert autofill._with_source({"site": "naukri"}, "https://x/?source=LinkedIn") == {"site": "naukri"}


def test_resume_copy_replaces_the_last_one(tmp_path, monkeypatch) -> None:
    import src.endpoint.cache as cache
    import src.state.db as db

    monkeypatch.setattr(autofill, "downloads_dir", lambda: tmp_path)
    monkeypatch.setattr(cache, "get_or_build", lambda job_id, ext, session: (b"%PDF-" + job_id.encode(), "x"))

    class _S:
        def __enter__(self):
            return None

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(db, "session_scope", lambda: _S())
    name = autofill.settings.resume_filename
    (tmp_path / name).write_bytes(b"old")
    assert autofill.save_resume_copy("job-1") == tmp_path / name
    assert (tmp_path / name).read_bytes() == b"%PDF-job-1"
    assert sorted(p.name for p in tmp_path.iterdir()) == [name]  # no temp file left


def test_resume_copy_off(monkeypatch) -> None:
    monkeypatch.setattr(autofill, "downloads_dir", lambda: None)
    assert autofill.save_resume_copy("job-1") is None


@pytest.fixture
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from src.endpoint.app import app

    monkeypatch.setattr(autofill, "downloads_dir", lambda: None)
    monkeypatch.setattr(autofill, "_job_facts", lambda job_id: {"found": True, "company": "Acme", "role": "DE"})
    monkeypatch.setattr(autofill, "_ROOT", tmp_path)
    return TestClient(app)


def test_opened_route(client) -> None:
    body = {"job_id": "j1"}
    assert client.post("/autofill/opened", json=body).status_code == 403
    r = client.post("/autofill/opened", json=body, headers={"X-JAB": "1"}).json()
    assert (r["company"], r["role"], r["saved_to"]) == ("Acme", "DE", None)


def test_debug_route_saves_locally(client, tmp_path) -> None:
    body = {"url": "https://acme.wd3.myworkdayjobs.com/x", "fields": [{"tag": "BUTTON", "label": "Prefix"}]}
    assert client.post("/autofill/debug", json=body).status_code == 403
    name = client.post("/autofill/debug", json=body, headers={"X-JAB": "1"}).json()["saved"]
    saved = json.loads((tmp_path / "data" / "logs" / "autofill_debug" / name).read_text())
    assert saved["fields"][0]["label"] == "Prefix"


def test_a_prefilled_phone_code_drops_the_code_from_the_number(facts) -> None:
    field = [{"ref": "f", "label": "Phone Number", "type": "text"}]
    assert match_form(field, facts, {})[0]["value"] == "+91-90000-00000"
    d = match_form(field, facts, {}, prefilled=["Country / Territory Phone Code"])[0]
    assert d["value"] == "9000000000"


def test_calling_code_and_someone_elses_title(facts) -> None:
    d = _one(facts, "International Calling code", "combobox")
    assert d["key"] == "phone_country_code" and "India (+91)" in d["alts"]
    for label in ("If you have any relative working with HSBC group, please provide name, relationship and job title",
                  "External Auditor Job Title"):
        assert _one(facts, label, "textarea")["key"] != "current_title", label


@pytest.mark.parametrize("label", [
    "If you have any relative working with HSBC group, please provide name, relationship and location",
    "If yes, please provide your Employee ID:", "If so, which city?", "Please provide details of your current role",
])
def test_follow_up_questions_take_no_profile_fact(facts, label) -> None:
    assert _one(facts, label, "textarea")["key"] is None


def test_site_recipe_learned_from_a_missed_field(client) -> None:
    body = {"url": "https://careers.example.com/apply", "fields": [],
            "missed": [{"selector": "div.fancy-select", "question": "Notice"},
                       {"selector": "<script>", "question": "bad"}]}
    assert client.post("/autofill/learn", json=body, headers={"X-JAB": "1"}).status_code == 200
    assert client.get("/autofill/site?host=careers.example.com").status_code == 403
    r = client.get("/autofill/site?host=careers.example.com", headers={"X-JAB": "1"}).json()
    assert r == {"selectors": ["div.fancy-select"]}
    assert client.get("/autofill/site?host=other.example.com", headers={"X-JAB": "1"}).json() == {"selectors": []}


def test_a_lone_checkbox_ticks_on_a_yes_choice(facts) -> None:
    facts.values["willing_to_relocate"] = "Yes"
    assert _one(facts, "Willing to relocate", "checkbox")["value"] is True


def test_years_and_months_split_and_currency(facts) -> None:
    facts.values["years_experience"] = 1.5
    # The operator's rule: whole years, rounded up -- 2, never 1.5 (a Years+Months pair: 2 / 0).
    assert _one(facts, "Total Work Experience (Years)", "combobox")["value"] == "2"
    assert _one(facts, "Total Work Experience (Months)", "combobox")["value"] == "24"  # asked alone: all of it
    assert _one(facts, "Total Relevant Experience(Years)", "combobox")["value"] == "2"
    assert _one(facts, "Years of experience", "number")["value"] == "2"
    d = _one(facts, "Paid in (Currency)", "combobox")
    assert d["value"] == "INR" and "Indian Rupee" in d["alts"]
    assert _one(facts, "Expected Gross Pay", "text")["key"] == "expected_ctc"
    assert _one(facts, "Country/Region Code", "select", options=["- Select -", "India (+91)", "USA (+1)"])["value"] == "India (+91)"
    assert _one(facts, "No Selection", "combobox")["action"] == "unknown"  # a placeholder is no question


def test_userscript_never_passes_window_to_event_constructors() -> None:
    """Violentmonkey on Firefox (Zen) runs the script in a sandbox whose `window` is not the
    page's: `new MouseEvent(t, {view: window})` throws there, and every click fails."""
    js = (Path(__file__).resolve().parents[1] / "src" / "endpoint" / "static" / "jab.user.js").read_text()
    assert "view: window" not in js and "view:window" not in js


def test_date_pickers_get_whole_dates_and_experience_questions(facts) -> None:
    d = _one(facts, "Start date", "date", group="Education 1")
    assert d["value"] == "2021-09-01"
    assert _one(facts, "End date", "date", group="Education 1")["value"] == "2025-05-31"
    assert _one(facts, "Start date", "date", group="Work Experience 1")["value"] == "2025-06-01"
    assert _one(facts, "Is current position?", "combobox", group="Work Experience 1")["value"] == "Yes"
    assert _one(facts, "Do you have past working experience?", "combobox")["value"] == "Yes"
    # Outside a section, "Start date" is still when you can start.
    assert _one(facts, "Start date", "date")["key"] == "start_date"


def test_ibm_style_questions(tmp_path) -> None:
    (tmp_path / "p.json").write_text(json.dumps(PROFILE))
    (tmp_path / "a.yaml").write_text(
        "answers:\n  date_of_birth: 2000-03-04\n  gender:\n    asks: [gender]\n    answer: Female\nunanswered:\n")
    facts = load_facts(tmp_path / "p.json", tmp_path / "a.yaml", tmp_path / "none.yaml")
    ctx = "Please indicate your date of birth. This data is collected for verification."
    months = ["--", "January", "February", "March", "April"]
    assert _one(facts, "Month", "select", context=ctx, options=months)["value"] == "March"
    assert _one(facts, "Day", "select", context=ctx, options=["--", "3", "4", "5"])["value"] == "4"
    assert _one(facts, "Year of Birth", "text")["value"] == "2000"
    d = _one(facts, "Please state your gender (this question is voluntary, you can choose not to declare)", "radio",
             options=["Female", "Male", "Do not wish to declare"])
    assert d["value"] == "Female"
    assert _one(facts, "Attended university or higher education degree program?", "radio",
                options=["Yes", "No"])["value"] == "Yes"
    hybrid = "This job role requires the below working arrangement: Hybrid Can you meet this requirement?"
    assert _one(facts, "Can you meet this requirement?", "select", context=hybrid, options=["Yes", "No"])["value"] == "Yes"
    other = "This job requires 8 years of experience. Can you meet this requirement?"
    assert _one(facts, "Can you meet this requirement?", "select", context=other, options=["Yes", "No"])["action"] == "unknown"


@pytest.mark.parametrize("options,cand,expected", [
    (["I will require sponsorship", "I do not require sponsorship"], "No", "I do not require sponsorship"),
    (["I am authorized to work in India", "I am not authorized to work in India"], "Yes", "I am authorized to work in India"),
    (["Immediate", "Less than 1 month", "1-2 months", "More than 2 months"], "15 days", "Less than 1 month"),
    (["Immediate", "Within 2 weeks", "Within 1 month"], "10 days", "Within 2 weeks"),
    (["0-15 days", "16-30 days", "30+ days"], "15 days", "0-15 days"),
    (["Immediate", "15 days or less", "30 days"], "15 days", "15 days or less"),
])
def test_same_answer_in_other_shapes(options, cand, expected) -> None:
    from src.autofill.matcher import pick_option
    assert pick_option(options, [cand]) == expected


def test_no_field_waits_longer_than_eight_seconds() -> None:
    """The operator's ceiling: 8 s per field at most, and a pick as soon as the option shows."""
    js = (Path(__file__).resolve().parents[1] / "src" / "endpoint" / "static" / "jab.user.js").read_text()
    assert "const FIELD_BUDGET_MS = 8000;" in js
    assert "const POLL_MS = 100;" in js
    assert js.count("Date.now() + FIELD_BUDGET_MS") == 2  # dropdowns and search boxes


def test_months_alone_are_all_of_it_beside_years_the_remainder(facts) -> None:
    """Whole years, rounded up: 2. A months box beside a years box is the remainder (0);
    a question asked in months alone wants the whole figure (24)."""
    from src.autofill.matcher import match_form

    facts.values["years_experience"] = 1.5
    pair = match_form([{"ref": "y", "label": "Total Work Experience (Years)", "type": "text"},
                       {"ref": "m", "label": "Total Work Experience (Months)", "type": "text"}], facts)
    assert [d["value"] for d in pair] == ["2", "0"]
    assert _one(facts, "How many months of experience do you have with Python?", "text")["value"] == "24"
    assert _one(facts, "Total experience in months", "number")["value"] == "24"


def test_a_question_inside_a_work_section_is_not_an_entry_box(facts) -> None:
    """'...authorized to work...' near 'work experience' questions: its 'to' is no end date."""
    facts.values["citizenship"] = "India"
    d = _one(facts, "Are you legally authorized to work in India?", "radio", options=["Yes", "No"],
             group="Work Experience 1")
    assert (d["action"], d["value"]) == ("fill", "Yes")
    d = _one(facts, "Will you now or in the future require sponsorship to work in India?", "radio",
             options=["Yes", "No"], group="Work Experience 1")
    assert (d["action"], d["value"]) == ("fill", "No")


def test_phone_carries_its_digit_forms_and_join_in_days_is_notice(facts) -> None:
    facts.values.update(phone="9876543210", phone_full="+91-9876-543-210", notice_days=15)
    d = _one(facts, "Your Mobile Number?", "text")
    assert d["value"] == "+91-9876-543-210" and d["alts"][:2] == ["9876543210", "919876543210"]
    assert _one(facts, "If Offered, in how many days you can join us ?", "text")["key"] == "notice_period"


def test_skill_screening_questions_are_yes_and_graduation_years_are_checked(facts) -> None:
    yes = ["Do you have hands-on experience working with Microsoft Azure data services, including ADLS Gen2?",
           "Are you familiar with Kafka?", "Have you implemented Medallion Architecture (Bronze, Silver, Gold)?"]
    for q in yes:
        assert _one(facts, q, "radio", options=["Yes", "No"])["value"] == "Yes", q
    assert _one(facts, "Will you now or in the future require sponsorship?", "radio", options=["Yes", "No"])["key"] != "skill_experience"
    facts.values["_education"] = [{"end": (2025, 4)}]
    assert _one(facts, "Did you Graduate in 2021/2022/2023/2024 ?", "radio", options=["Yes", "No"])["value"] == "No"
    assert _one(facts, "Are you a 2024 or 2025 pass out?", "radio", options=["Yes", "No"])["value"] == "Yes"


def test_based_in_any_place_is_yes(facts) -> None:
    """A location filter: Yes for any place (operator's rule, 2026-12-03)."""
    facts.values.update(city="Kochi", state="Kerala", country="India", location="Kochi, Kerala, India")
    ask = lambda q: _one(facts, q, "radio", options=["Yes", "No"])  # noqa: E731
    for q in ("Are you currently based out of Bengaluru? (Interview process requires atleast 1 round in person)",
              "Are you based in Kochi?", "Are you currently located in Kerala?", "Are you currently in Chennai?"):
        d = ask(q)
        assert (d["key"], d["value"]) == ("based_in_place", "Yes"), q
    assert ask("Are you currently in your notice period?")["key"] != "based_in_place"


def test_dates_in_a_job_block_come_from_that_job(facts) -> None:
    """LinkedIn's experience editor: Company/Title boxes beside unnumbered From Month/Year lists."""
    from src.autofill.matcher import match_form

    facts.values["_work"] = [{"title": "AI Quant Researcher", "company": "Citesert", "location": "", "start": (2025, 6),
                              "end": None, "current": True},
                             {"title": "Freelance Python Developer", "company": "Independent", "location": "",
                              "start": (2024, 8), "end": (2025, 6), "current": False}]
    months = ["Month", "January", "February", "March", "April", "May", "June", "July", "August", "September",
              "October", "November", "December"]
    fields = [{"ref": "m", "label": "Month", "context": "Dates of employment From", "type": "select", "options": months,
               "entry_company": "Citesert"},
              {"ref": "y", "label": "Year", "context": "Dates of employment From", "type": "select",
               "options": ["Year", "2026", "2025", "2024"], "entry_company": "Citesert"},
              {"ref": "e", "label": "Month", "context": "Dates of employment From To", "type": "select",
               "options": months, "entry_company": "Independent"}]
    assert [d.get("value") for d in match_form(fields, facts, {})] == ["June", "2025", "June"]


def test_a_pipeline_that_ends_in_serving_is_still_a_skill_question(facts) -> None:
    d = _one(facts, "Have you built end-to-end data pipelines (ingestion → transformation → serving)?", "radio",
             options=["Yes", "No"])
    assert d["value"] == "Yes"


def test_referral_questions_and_the_questions_own_na(facts) -> None:
    name = ("If you were referred by a current ACME employee, please list their name. If you were not "
            "referred by a current ACME employee, please enter N/A.")
    assert _one(facts, name, "text")["value"] == "N/A"
    assert _one(facts, "Were you referred by a current ACME employee?", "radio", options=["Yes", "No"])["value"] == "No"
    assert _one(facts, "Any certifications? If none, please write NA", "text")["value"] == "NA"


def test_notice_buckets_take_the_one_that_fits_else_the_nearest_up(facts) -> None:
    facts.values["notice_days"] = 15  # the option that fits, not "Immediate" (operator, 2026-12-10)
    q = "What is your current notice period (or earliest available joining date)?"
    assert _one(facts, q, "select", options=["Select an option", "Immediate", "30 Days", "60 Days"])["value"] == "30 Days"
    assert _one(facts, q, "select", options=["Select an option", "30 Days", "60 Days", "90 Days"])["value"] == "30 Days"
    assert _one(facts, q, "select", options=["Select", "15 days", "30 days"])["value"] == "15 days"


def test_experience_asked_as_a_label_and_other_takes_its_question(facts) -> None:
    from src.autofill.matcher import match_form

    assert _one(facts, "Experience with Advanced PySpark", "radio", options=["Yes", "No"])["value"] == "Yes"
    assert _one(facts, "AI Experience - Prompting", "text")["value"] == "2"
    assert _one(facts, "Describe your experience with Spark", "textarea")["key"] is None
    d = match_form([{"ref": "o", "label": "Other", "context": "Which tools have you used? Other", "type": "text"}], facts, {})[0]
    assert d["question"].startswith("Which tools have you used")


def test_consent_boxes_are_ticked_and_entry_places_are_the_entrys(facts) -> None:
    """Hitachi / IFS, 30 Nov 2026: a one-option 'I consent' list left unticked failed both."""
    from src.autofill.matcher import match_form

    ctx = "You declare that you have read and agree to the privacy notice of ACME.* I consent"
    d = match_form([{"ref": "a", "label": "I consent", "context": ctx, "type": "checkbox_group", "options": ["I consent"]}],
                   facts, {}, auto=True)[0]
    assert (d["action"], d["value"]) == ("fill", ["I consent"])
    d = match_form([{"ref": "a", "label": "I consent", "context": ctx, "type": "checkbox_group", "options": ["I consent"]}], facts, {})[0]
    assert d["action"] != "fill"        # the operator's own browser: theirs to tick
    facts.values["_education"] = [{"institution": "Example University, Dehradun", "degree": "B.Tech", "degree_full": "",
                                   "field": "CS", "score": "", "start": (2021, 8), "end": (2025, 4)}]
    facts.values["city"] = "Kochi"
    d = match_form([{"ref": "c", "label": "City", "type": "text", "group": "Education 1"}], facts, {})[0]
    assert d["value"] == "Dehradun"      # the school's place, never the home city


def test_a_ctc_ceiling_question_compares_with_the_expected_ctc(facts) -> None:
    facts.values["_expected_lpa"] = 6.0
    ask = lambda q: _one(facts, q, "radio", options=["Yes", "No"])["value"]  # noqa: E731
    assert ask("ECTC upto 32LPA") == "Yes"
    assert ask("Our budget is 5 LPA for this role, is that okay?") == "No"


def test_compliance_is_agreed_to_and_marketing_opt_ins_left_alone(facts) -> None:
    """#328: compliance acknowledgements are never asked (operator, 2026-12-15).

    "Point of data transfer" (one option, "I acknowledge this") and Greenhouse's "Acknowledgment
    of Data Transfer" ("Acknowledge / Confirm") reached the questions bot; an optional SMS opt-in
    is not compliance, and a list that offers a refusal is still a real question.
    """
    def one(label, ftype, options=(), required=True, auto=True):
        f = {"ref": "a", "label": label, "context": label, "type": ftype, "options": list(options), "required": required}
        return match_form([f], facts, {}, auto=auto)[0]

    d = one("Point of data transfer", "combobox", ["I acknowledge this"])
    assert (d["key"], d["action"], d["value"]) == ("consent_box", "fill", "I acknowledge this")
    d = one("Acknowledgment of Data Transfer", "combobox", ["Select...", "Acknowledge / Confirm"])
    assert (d["action"], d["value"]) == ("fill", "Acknowledge / Confirm")
    d = one("You declare that you have read and understand the privacy notice of NielsenIQ.", "checkbox")
    assert (d["action"], d["value"]) == ("fill", True)
    assert one("Point of data transfer", "combobox", ["I acknowledge this"], auto=False)["action"] != "fill"
    # Not compliance: an optional SMS / newsletter opt-in, a lone "Yes" to a real question, a refusal on offer.
    assert one("I consent to receive SMS updates about my application", "checkbox", required=False)["key"] != "consent_box"
    assert one("Are you willing to relocate?", "radio", ["Yes"])["key"] != "consent_box"
    assert one("I agree to the background check", "select", ["I agree", "I do not agree"])["key"] != "consent_box"


def test_a_texting_opt_in_choice_is_declined(facts) -> None:
    """#328: Rippling greys "Apply" until its SMS opt-in has an answer, though it is not marked
    required; every Rippling job stopped there. The refusal is picked, never the consent."""
    opts = ["Yes - I consent to receiving text messages", "No - I do not consent to receiving text messages"]
    ctx = ("Check Yes or No to indicate your agreement to receive text message updates from Forbes Advisor "
           "regarding your job application. Frequency may vary.")
    f = {"ref": "s", "label": ctx, "context": ctx, "type": "radio", "options": opts, "required": False}
    d = match_form([f], facts, {}, auto=True)[0]
    assert (d["key"], d["action"], d["value"]) == ("marketing_opt_out", "fill", opts[1])
    d = match_form([dict(f, type="select", options=["Select...", "Yes", "No"])], facts, {}, auto=True)[0]
    assert d["value"] == "No"
