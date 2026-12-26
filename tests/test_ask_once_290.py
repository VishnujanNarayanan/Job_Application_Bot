"""Answered once on the questions bot, never asked again (#290, operator 2026-12-10).

* an answer saved over a placeholder ("unanswered:") keeps the operator's mark, so it is
  never a doubt again, and the wording they answered is matched too;
* the company's name doesn't make a question new: answered for Okta, it answers Envoy;
* the salary is the same for every company: filled, never doubted; from a list, the band
  holding it (expected 9 -> "8 - 12LPA", current 4.5 -> "4 LPA"); a list the operator
  picked from before gets their pick.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from src.autofill.facts import load_facts
from src.autofill.learn import record_submission
from src.autofill.matcher import mask_company, match_form, salary_option

PROFILE = {"personal": {"name": "Test Person", "email": "t@example.com"}}
ANSWERS = """\
salary:
  current_ctc_lpa: 4.5
  expected_min_lpa: 9
answers: {}
unanswered:
  - ask: Are you willing to work night shifts?
    answer: null
"""


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    profile, answers, learned = tmp_path / "p.json", tmp_path / "ats_answers.yaml", tmp_path / "ats_learned.yaml"
    profile.write_text(json.dumps(PROFILE))
    answers.write_text(ANSWERS)
    return profile, answers, learned


def _ask(paths, question: str, value: str, options=(), company: str = "", url: str = "https://boards.greenhouse.io/x/jobs/1") -> None:
    record_submission([{"question": question, "value": value, "options": list(options),
                        "type": "radio" if options else "text", "source": "", "filled": None, "asked": True}],
                      url, {"company": company} if company else None, path=paths[2], answers_path=paths[1])


def _match(paths, label: str, options=(), company: str = "", site: str = "greenhouse/acme") -> dict:
    facts = load_facts(paths[0], paths[1], paths[2])
    ftype = "radio" if options else "text"
    return match_form([{"ref": "q", "label": label, "type": ftype, "options": list(options), "required": True}],
                      facts, {"company": company}, site=site, auto=True)[0]


def test_an_answer_over_a_placeholder_is_never_a_doubt_again(paths) -> None:
    _ask(paths, "Are you willing to work night shifts?", "No", ["Yes", "No"])
    row = yaml.safe_load(paths[2].read_text())["learned"][0]
    assert row["replaces"] == "unanswered:Are you willing to work night shifts?" and row["asked"]
    d = _match(paths, "Are you willing to work night shifts?", ["Yes", "No"])
    assert (d["action"], d["value"]) == ("fill", "No")


def test_the_wording_answered_is_matched_too(paths) -> None:
    # A placeholder asked one way, the operator answered it worded another way.
    record_submission([{"question": "Gender Input gender", "value": "Male", "options": ["Male", "Female"],
                        "type": "radio", "source": "unanswered:Are you willing to work night shifts?",
                        "filled": None, "asked": True}], "https://jobs.ashbyhq.com/x", None,
                      path=paths[2], answers_path=paths[1])
    d = _match(paths, "Gender Input gender", ["Male", "Female", "Decline to self-identify"], site="ashby/x")
    assert (d["action"], d["value"]) == ("fill", "Male")


@pytest.mark.parametrize("asked,company_then,now,company_now", [
    ("Have you been employed by Okta, Inc. or any of its subsidiaries in the past?", "Okta",
     "Have you been employed by Envoy Global or any of its subsidiaries in the past?", "Envoy Global"),
    ("If successful, how soon are you able to commence in this role with Envoy Global?", "Envoy Global",
     "If successful, how soon are you able to commence in this role with Acme?", "Acme"),
])
def test_another_company_asking_the_same_gets_the_same_answer(paths, asked, company_then, now, company_now) -> None:
    _ask(paths, asked, "No", ["Yes", "No"], company=company_then)
    row = yaml.safe_load(paths[2].read_text())["learned"][0]
    assert row["company"] is None and row["company_name"] == company_then
    d = _match(paths, now, ["Yes", "No"], company=company_now, site="lever/" + company_now.lower().replace(" ", ""))
    assert (d["action"], d["value"]) == ("fill", "No")


def test_the_company_slug_alone_is_enough() -> None:
    assert mask_company("Have you worked at Envoy Global before?", ["envoyglobalinc"]) == \
        "have you worked at company before"
    assert mask_company("Have you worked at Okta, Inc. before?", ["Okta"]) == "have you worked at company before"


def test_an_answer_given_on_a_linkedin_form_holds_on_company_sites(paths) -> None:
    _ask(paths, "Do you serve as a board member or company director for any organization?", "No",
         ["Yes", "No"], url="https://www.linkedin.com/jobs/")
    d = _match(paths, "Do you serve as a board member or company director for any organization?", ["Yes", "No"])
    assert (d["action"], d["value"]) == ("fill", "No")


@pytest.mark.parametrize("options,lpa,side,pick", [
    (["3 LPA", "4 LPA", "5 LPA", "6 LPA", "8 - 12LPA", "12+ LPA"], 9, "expected", "8 - 12LPA"),
    (["3 LPA", "4 LPA", "5 LPA", "6 LPA", "8-12 LPA"], 4.5, "current", "4 LPA"),
    (["0-4 LPA", "4-6 LPA", "6-8 LPA", "8+ LPA"], 4.5, "current", "4-6 LPA"),
    (["Up to 5 LPA", "5-8 LPA", "10-14 LPA"], 9, "expected", "10-14 LPA"),
    (["700000", "900000", "1100000"], 9, "expected", "900000"),
    (["Yes", "No"], 9, "expected", None),
])
def test_a_salary_list_gets_the_band_holding_the_salary(options, lpa, side, pick) -> None:
    assert salary_option(options, lpa, side) == pick


def test_salary_is_filled_not_doubted_and_a_typed_box_gets_the_rule(paths) -> None:
    d = _match(paths, "What annual salary are you targeting for this role (INR)?",
               ["3 LPA", "4 LPA", "5 LPA", "6 LPA", "8 - 12LPA", "12+ LPA"])
    assert (d["action"], d["value"]) == ("fill", "8 - 12LPA")
    d = _match(paths, "What is your current CTC per annum?", ["3 LPA", "4 LPA", "5 LPA", "6 LPA", "8-12 LPA"])
    assert (d["action"], d["value"]) == ("fill", "4 LPA")
    assert _match(paths, "What is your current CTC per annum?")["action"] == "fill"
    assert _match(paths, "What is your expected CTC?")["value"] == "900000"  # no unit: rupees


def test_a_salary_picked_from_a_list_is_kept_for_that_list_only(paths) -> None:
    opts = ["Below 4 LPA", "Around 4 LPA", "Above 5 LPA"]
    _ask(paths, "What is your current CTC per annum?", "Around 4 LPA", opts)
    row = yaml.safe_load(paths[2].read_text())["learned"][0]
    assert row["answer"] == "Around 4 LPA"
    d = _match(paths, "What is your current CTC per annum?", opts)
    assert (d["action"], d["value"]) == ("fill", "Around 4 LPA")
    # A box to type in: the rule's amount, not the old pick.
    d = _match(paths, "What is your current CTC per annum?")
    assert d["value"] == "450000"


# --- optional questions: a "Leave it empty" button, remembered (operator, 2026-12-10) -------

def test_leave_it_empty_leaves_an_optional_box_blank_on_every_later_form(paths) -> None:
    from src.autofill.facts import LEAVE_EMPTY

    _ask(paths, "If no, please stipulate", LEAVE_EMPTY)
    facts = load_facts(paths[0], paths[1], paths[2])
    field = {"ref": "q", "label": "If no, please stipulate", "type": "textarea"}
    opt = match_form([{**field, "required": False}], facts, {}, site="greenhouse/acme", auto=True)[0]
    assert opt["action"] == "skip" and "value" not in opt
    # A form that requires it: asked, never sent empty.
    req = match_form([{**field, "required": True}], facts, {}, site="greenhouse/acme", auto=True)[0]
    assert req["action"] == "unknown"


def test_an_optional_question_offers_leave_it_empty(monkeypatch) -> None:
    from src.autoapply import questions

    q = {"id": "q1", "question": "If no, please stipulate", "options": [], "guess": "Yes", "doubt": True,
         "optional": True}
    _, markup = questions._message(q, {"company": "Acme", "role": "Engineer"})
    assert ["qe:q1"] == [b["callback_data"] for row in markup["inline_keyboard"] for b in row
                         if b["callback_data"].startswith("qe:")]
    q2 = {**q, "optional": False}
    _, markup = questions._message(q2, {"company": "Acme", "role": "Engineer"})
    assert not any(b["callback_data"].startswith("qe:") for row in markup["inline_keyboard"] for b in row)


def test_a_bare_no_is_not_a_question(paths) -> None:
    record_submission([{"question": "No", "value": "Yes", "options": ["Yes"], "type": "radio",
                        "source": "", "filled": None, "asked": True}],
                      "https://boards.greenhouse.io/x/jobs/1", None, path=paths[2], answers_path=paths[1])
    assert not paths[2].exists() or not (yaml.safe_load(paths[2].read_text()) or {}).get("learned")
    from src.autofill.matcher import question_score, LIKELY
    assert question_score("If no, please stipulate", "No") < LIKELY
# --- location filters: the job's own place, never a saved answer (operator, 2026-12-10) -----

_PLACES = ["Gurugram", "Hyderabad", "No, I am not located in any of these locations"]


@pytest.mark.parametrize("location,options,pick", [
    ("Hyderabad, Telangana, India", _PLACES, "Hyderabad"),
    ("Gurgaon, Haryana", _PLACES, "Gurugram"),
    ("Bangalore, Karnataka", ["Gurugram", "Bengaluru", "No"], "Bengaluru"),
    ("Remote", _PLACES, "Gurugram"),
])
def test_a_list_of_places_gets_the_jobs_own_place(paths, location, options, pick) -> None:
    facts = load_facts(paths[0], paths[1], paths[2])
    d = match_form([{"ref": "q", "label": "Are you located in any of these locations?", "type": "select",
                     "options": options, "required": True}], facts, {"company": "Acme", "location": location},
                   site="greenhouse/acme", auto=True)[0]
    assert (d["key"], d["action"], d["value"]) == ("based_in_place", "fill", pick)


def test_a_place_answered_for_one_job_is_never_saved_or_reused(paths) -> None:
    _ask(paths, "Are you located in any of these locations?", "Hyderabad", _PLACES)
    assert not paths[2].exists() or not (yaml.safe_load(paths[2].read_text()) or {}).get("learned")
    facts = load_facts(paths[0], paths[1], paths[2])
    d = match_form([{"ref": "q", "label": "Which of these cities are you based in?", "type": "select",
                     "options": ["Pune", "Mumbai", "Other"], "required": True}], facts,
                   {"company": "Acme", "location": "Mumbai"}, site="greenhouse/acme", auto=True)[0]
    assert d["value"] == "Mumbai"


# --- typed answers kept; pasted Telegram text cleaned (operator, 2026-12-10) ----------------

def test_a_describe_answer_is_kept_and_not_asked_again(paths) -> None:
    q = "Can you briefly describe your current agentic workflow? Which tools you use?"
    _ask(paths, q, "I plan first, then build a thin end-to-end slice and iterate.", company="JustMarkets",
         url="https://boards.greenhouse.io/justmarkets/jobs/1")
    row = yaml.safe_load(paths[2].read_text())["learned"][0]
    assert row["company"] is None  # names no company: every company's
    d = _match(paths, q, company="Acme")
    assert (d["action"], d["value"]) == ("fill", "I plan first, then build a thin end-to-end slice and iterate.")


def test_an_essay_naming_the_company_stays_that_companys(paths) -> None:
    _ask(paths, "Why do you want to join JustMarkets?", "Their trading platform.", company="JustMarkets",
         url="https://boards.greenhouse.io/justmarkets/jobs/1")
    row = yaml.safe_load(paths[2].read_text())["learned"][0]
    assert row["company"] == "greenhouse/justmarkets"
    assert _match(paths, "Why do you want to join Acme?", company="Acme")["action"] == "unknown"


def test_a_pasted_telegram_message_is_cleaned() -> None:
    from src.autoapply.questions import clean_answer

    q = {"question": "Can you briefly describe your current agentic workflow? Which tools you use?"}
    pasted = ("✅ Can you briefly describe your current agentic workflow? Which tools you use? → I use claude code, w…\n"
              "Job Bot Questions\nI use claude code, and I build end to end first.")
    assert clean_answer(pasted, q) == "I use claude code, and I build end to end first."
    assert clean_answer("✅ Can you briefly describe your current agentic workflow? → Plan, then build.", q) \
        == "Plan, then build."
    assert clean_answer("Plain answer\nsecond line", q) == "Plain answer\nsecond line"


def test_an_answer_the_bot_cant_reuse_is_reported(monkeypatch, paths) -> None:
    from src.autoapply import questions
    from src.autofill import facts as F

    monkeypatch.setattr(F, "load_facts", lambda *a, **k: load_facts(paths[0], paths[1], paths[2]))
    _ask(paths, "Are you willing to work night shifts?", "No", ["Yes", "No"])
    q = {"id": "q1", "question": "Are you willing to work night shifts?", "options": ["Yes"], "type": "radio",
         "url": "https://boards.greenhouse.io/x/jobs/1"}
    assert questions.not_reusable(q, "No") is None  # reused (the picked option is put back)
    q2 = {"id": "q2", "question": "Totally new question nobody answered?", "type": "text",
          "url": "https://boards.greenhouse.io/x/jobs/1"}
    assert questions.not_reusable(q2, "something") is not None
@pytest.mark.parametrize("location,china", [
    ("Shanghai, China", True), ("Beijing", True), ("Mainland China (Shenzhen)", True), ("Remote - China", True),
    ("Hong Kong", False), ("Taipei, Taiwan", False), ("Bengaluru, India", False), ("", False), (None, False),
])
def test_jobs_in_mainland_china_are_skipped(location, china) -> None:
    from src.atsapply.sites import in_china

    assert in_china(location) is china


# --- 2026-12-10 decisions: local to, fits expectations, notice options -----------------------

@pytest.mark.parametrize("label,options,want", [
    ("Are you local to the Hyderabad area?", ["Yes", "No"], "Yes"),
    ("Does this salary range fit your expectations?", ["Yes", "No"], "Yes"),
    ("Does the hybrid setup align with your expectations?", ["Yes", "No"], "Yes"),
])
def test_filters_the_operator_says_yes_to(paths, label, options, want) -> None:
    _ask(paths, label, "No", options)  # an old saved No never wins over these rules
    d = _match(paths, label, options)
    assert (d["action"], d["value"]) == ("fill", want)


@pytest.mark.parametrize("options,want", [
    (["Immediate", "2 weeks", "1 month", "2 months"], "2 weeks"),
    (["Immediate", "Less than 1 month", "1-2 months", "More than 2 months"], "Less than 1 month"),
    (["Immediate / Currently not employed", "15 to 30 days", "60 days", "90 days (or more)"], "15 to 30 days"),
    (["Immediate", "30 days", "60 days"], "30 days"),
])
def test_the_notice_option_that_fits_is_picked_not_immediate(tmp_path, options, want) -> None:
    profile, answers = tmp_path / "p.json", tmp_path / "a.yaml"
    profile.write_text(json.dumps(PROFILE))
    answers.write_text("answers:\n  notice_days: 15\n")
    facts = load_facts(profile, answers, tmp_path / "l.yaml")
    for label in ("What is your notice period?",
                  "What is your official contract notice period with your current employer?"):
        d = match_form([{"ref": "q", "label": label, "type": "select", "options": options, "required": True}],
                       facts, {}, site="greenhouse/acme", auto=True)[0]
        assert (d["key"], d["value"]) == ("notice_period", want)


def test_demanded_questions_go_as_required(tmp_path) -> None:
    import json
    from src.atsapply import demanded
    path = tmp_path / "d.json"
    fields = [{"question": "Portfolio link", "value": "", "required": False, "kind": "text"},
              {"question": "Cover letter", "value": "", "required": False, "kind": "textarea"},
              {"question": "Name *", "value": "", "required": True, "kind": "text"}]
    wanted = demanded.flagged(fields, ["Invalid: Portfolio link", "Site: Name is required"])
    assert wanted == ["Portfolio link"]
    assert demanded.note(wanted, "j1", path) == ["Portfolio link"] and demanded.note(wanted, "j2", path) == []
    body = json.dumps({"url": "x", "fields": [{"label": "Portfolio link"}, {"label": "Cover letter"}]})
    out = json.loads(demanded.mark(body, path))
    assert out["fields"][0]["required"] is True and not out["fields"][1].get("required")
    # An upload is never made a demanded question: Ashby's resume-autofill box borrowed the
    # demanded "Location" and held 10 jobs on it (#328).
    demanded.note(["Location"], "j3", path)
    body = json.dumps({"url": "x", "fields": [{"label": "Location", "type": "file"}, {"label": "Location", "type": "combobox"}]})
    out = json.loads(demanded.mark(body, path))
    assert not out["fields"][0].get("required") and out["fields"][1]["required"] is True
def test_a_currency_question_is_answered_inr_never_asked() -> None:
    """MoonPay, 2026-12-10: "Select the currency for your salary expectation" was asked with the
    first 12 currencies only (INR not among them)."""
    from src.autofill.matcher import match_form
    from src.autofill.facts import load_facts
    opts = ["AED", "AFN", "EUR", "GBP", "INR", "USD"]
    d = match_form([{"label": "Select the currency for your salary expectation.", "type": "select",
                     "options": opts, "required": True}], load_facts(), {"company": "MoonPay"}, site="ashby", auto=True)
    assert d[0]["action"] == "fill" and d[0]["value"] == "INR", d


def test_a_long_list_keeps_every_option_and_can_be_typed() -> None:
    from src.autoapply import questions as Q
    q = {"id": "q1", "question": "Country?", "options": [f"C{i}" for i in range(30)]}
    text, kb = Q._message(q, {"company": "X", "role": "Y"})
    assert len(q["options"]) == 30 and "first 12" in text
    assert any(b["callback_data"] == "qr:q1" for row in kb["inline_keyboard"] for b in row)


def test_a_yes_no_pick_never_fills_a_box_asking_how_many(paths) -> None:
    # LinkedIn gave two buttons for "How many years ...?"; the operator ticked Yes. The same
    # words as a box to type in want a number: the years rule, never "Yes".
    q = "How many years of experience as an AI Engineer 5+ years (incl. 2+ years shipping LLM systems)"
    _ask(paths, q, "Yes", ["Yes", "No"])
    assert _match(paths, q, ["Yes", "No"])["value"] == "Yes"
    d = _match(paths, q)
    assert d["value"] != "Yes" and not str(d.get("source") or "").startswith("learned:")
    # A yes / no question typed in a box still gets the operator's Yes.
    _ask(paths, "Are you comfortable working night shifts?", "Yes", ["Yes", "No"])
    assert _match(paths, "Are you comfortable working night shifts?")["value"] == "Yes"


@pytest.mark.parametrize("label", ["Résumé*", "Upload your résumé", "CURRÍCULUM / CV"])
def test_an_accented_resume_box_gets_the_resume(paths, label) -> None:
    # Rippling labels its upload "Résumé": accents are folded, never dropped ("r sum").
    facts = load_facts(paths[0], paths[1], paths[2])
    d = match_form([{"ref": "r", "label": label, "type": "file", "required": True}], facts)[0]
    assert d["action"] == "resume"


def test_an_upload_box_labelled_drop_or_select_is_read_from_its_heading(paths) -> None:
    # Rippling: the label is the drop zone's own words; "Résumé" / "Cover letter" are around it.
    facts = load_facts(paths[0], paths[1], paths[2])
    fs = [{"ref": "r", "label": "Drop or select (.doc / .docx / .pdf)", "type": "file",
           "context": "Application : Senior Data Engineer Total 0 file selected Résumé"},
          {"ref": "c", "label": "Drop or select (.doc / .docx / .pdf)", "type": "file",
           "context": "Total 0 file selected Cover letter"}]
    resume, cover = match_form(fs, facts)
    assert resume["action"] == "resume"
    assert cover.get("key") == "cover_letter" and cover["action"] != "resume"


def test_last_work_day_is_not_the_notice_period(paths) -> None:
    d = _match(paths, "if serving notice, what is your last work day?")
    assert d.get("key") != "notice_period"


def test_a_lone_letter_never_matches_a_stored_question(paths) -> None:
    # "X (fka Twitter)" is "X" once brackets go; "Class X percentage" must not answer it.
    _ask(paths, "Class X percentage", "92%")
    assert _match(paths, "Class X percentage")["value"] == "92%"
    assert _match(paths, "X (fka Twitter)").get("value") != "92%"


def test_a_message_to_the_hiring_team_is_not_the_current_company(paths) -> None:
    d = _match(paths, "Let the company know about your interest working there")
    assert d.get("key") != "current_company"


def test_a_wordless_upload_box_gets_the_resume(paths) -> None:
    # SmartRecruiters: "Choose a file or drop it here" / "10MB size limit", its heading out of reach.
    facts = load_facts(paths[0], paths[1], paths[2])
    d = match_form([{"ref": "r", "label": "Choose a file or drop it here", "context": "10MB size limit",
                     "type": "file"}], facts)[0]
    assert d["action"] == "resume"


@pytest.mark.parametrize("label", ["Have you worked with Nielsen in the past ?", "Have you worked with NielsenIQ?"])
def test_worked_with_the_hiring_company_is_never_the_skills_yes(paths, label) -> None:
    d = _match(paths, label, ["Yes", "No"], company="NielsenIQ")
    assert d.get("value") != "Yes"


def test_worked_with_a_skill_is_still_yes(paths) -> None:
    assert _match(paths, "Have you worked with Kafka?", ["Yes", "No"], company="NielsenIQ")["value"] == "Yes"


@pytest.mark.parametrize("label", ["What is your current gross salary per month in USD (before taxes)?",
                                   "What is your minimum expected gross salary per month in USD (before taxes)?"])
def test_a_salary_in_another_currency_is_converted(paths, label) -> None:
    d = _match(paths, label)
    assert d["action"] == "fill" and d["value"].isdigit()
    lpa = 9 if "expected" in label else 4.5   # the test answers file's figures; USD at the config's 88
    assert abs(int(d["value"]) - lpa * 100000 / 88 / 12) <= 1


def test_an_hourly_rate_in_another_currency_is_asked(paths) -> None:
    assert _match(paths, "Hourly rate in USD")["action"] != "fill"


@pytest.mark.parametrize("label", ["Are you currently employed at CoverGo?", "Have you worked with CoverGo in the past?",
                                   "Were you ever an employee of CoverGo?"])
def test_employed_at_the_hiring_company_is_always_no(paths, label) -> None:
    assert _match(paths, label, ["Yes", "No"], company="CoverGo")["value"] == "No"


def test_willing_to_work_at_the_company_is_not_employed_here(paths) -> None:
    assert _match(paths, "Are you willing to work at CoverGo's office?", ["Yes", "No"], company="CoverGo").get("value") != "No"


def test_i_certify_is_ticked(paths) -> None:
    facts = load_facts(paths[0], paths[1], paths[2])
    d = match_form([{"ref": "c", "label": "I certify that all information in this application is true and correct "
                     "to the best of my knowledge.", "type": "checkbox", "required": True}], facts, auto=True)[0]
    assert d.get("key") == "consent_box"


def test_a_bracketed_instruction_doesnt_turn_the_ctc_amount_into_fixed_or_variable(paths) -> None:
    # Forbes Advisor (Rippling): "What is your current CTC (Please include only Fixed+Variable)"
    # got the "fixed or variable?" answer instead of the amount.
    d = _match(paths, "What is your current CTC (Please include only Fixed+Variable)")
    assert d.get("key") == "current_ctc" and d["value"] == "450000"


@pytest.mark.parametrize("label", [
    "Please provide your LinkedIn or Microsoft full email address, if applicable. (user@linkedin.com or user@microsoft.com)",
    "If you have previously worked at LinkedIn or Microsoft, please provide your approximate last date of employment.",
])
def test_a_follow_up_for_the_companys_own_staff_is_left_empty(paths, label) -> None:
    d = _match(paths, label, company="LinkedIn")                     # required: says it doesn't apply
    assert (d["action"], d["value"]) == ("fill", "N/A")


def test_a_follow_up_with_a_none_option_picks_it(paths) -> None:
    d = _match(paths, "If you currently or previously worked at LinkedIn, please select the employment type.",
               ["LinkedIn - Employee", "None of the above"], company="LinkedIn")
    assert d["value"] == "None of the above"


@pytest.mark.parametrize("label", ["I understand that my application will not be considered if I do not provide a resume.",
                                   "I acknowledge I have read the job description"])
def test_an_acknowledgement_box_is_ticked(paths, label) -> None:
    facts = load_facts(paths[0], paths[1], paths[2])
    d = match_form([{"ref": "c", "label": label, "type": "checkbox", "required": True}], facts, auto=True)[0]
    assert d.get("key") == "consent_box" and d["action"] == "fill"

def test_an_option_is_matched_by_whole_words() -> None:
    from src.atsapply.apply import _sr_pick
    assert _sr_pick(["Female", "Male", "Prefer not to say"], "Male") == 1   # "male" is inside "female"
    assert _sr_pick(["Woman", "Man (Male)", "Decline"], "Male") == 1


def test_a_former_employees_email_is_neither_the_email_nor_the_linkedin_url(paths) -> None:
    d = _match(paths, "Please provide your LinkedIn or Microsoft full email address, if applicable.")
    assert d.get("key") not in ("email", "linkedin")
    assert _match(paths, "LinkedIn Profile").get("key") == "linkedin"


def test_a_saved_phrase_with_filler_words_between_is_the_same_question() -> None:
    """"working from office" is asked in "... working from the office?" (6sense, 2026-12-17)."""
    from src.autofill.matcher import SAME, question_score

    q = "Would you be comfortable working in a hybrid mode, with 2–3 days a week working from the office?"
    assert question_score(q, "working from office") >= SAME
    # A whole saved question is no phrase: it never fills a different question about the same thing.
    assert question_score("If you are currently serving your notice period, when would be your last working day?",
                          "Are you serving notice period?") < SAME
    # Nor does a phrase decide a paragraph of terms.
    long_q = ("The below are requirements for work-at-home experience: your work area must be quiet and secure, "
              "the monitor not visible to others, a hard-wired Internet connection with 10 MBPS upload is "
              "required, Wi-fi and satellite connections are not compatible. Can you meet these requirements?")
    assert question_score(long_q, "work from home") < SAME
