"""An answer the site refused is put right, the jobs waiting for it go on, and a stop says why (#472).

Made-up facts; the AI, Telegram and LinkedIn are faked."""

from datetime import datetime, timedelta

import pytest

from src.autoapply import questions, refused
from src.autoapply.run import leave_waiting
from src.autofill.facts import Facts, Salary
from src.autofill.matcher import match_form

VALUES = {"city": "Pune", "country": "India", "phone": "9000000001", "phone_full": "+91-9000000001", "phone_country_code": "+91",
          "years_experience": 2, "notice_days": 15, "email": "asha.rao@example.com",
          "_work": [{"title": "Analyst", "company": "Acme Analytics", "location": "Remote", "start": (2024, 1), "end": None, "current": True, "bullets": []}]}


def facts():
    return Facts(values=dict(VALUES), answers=[], salary=Salary(current=5.0, expected_min=8.0))


def said(label, limit=20, site="www.linkedin.com", **more):
    return match_form([{"ref": "1", "label": label, "type": "text", "options": [], "required": True, "max_chars": limit, **more}], facts(), {"company": "Other"}, site=site)[0]


@pytest.fixture(autouse=True)
def own(monkeypatch, tmp_path):
    import src.autofill.facts as facts_mod

    monkeypatch.setattr(facts_mod, "load_facts", lambda *a, **k: facts())
    monkeypatch.setattr(refused, "STORE", tmp_path / "corrected.json")
    monkeypatch.setattr(questions, "STORE", tmp_path / "questions.json")
    monkeypatch.setattr(questions, "_call", lambda *a, **k: {"message_id": 1})


@pytest.mark.parametrize("label, want", [
    ("Do you have hands-on experience with Terraform?", "2"), ("Have you worked on Self-Attention in Transformer models?", "2"),
    ("How many years have you worked on Power BI", "2"), ("CTC", "500000"), ("Expected CTC (in LPA)", "8"), ("What is your notice period?", "15"),
])
def test_a_box_that_takes_only_numbers_gets_the_number_at_once(label, want):
    assert said(label)["value"] == want


@pytest.mark.parametrize("label", ["Your Email ID?", "Current Location?", "Are you comfortable with night shifts?", "How many years have you managed people?"])
def test_no_number_is_made_up_for_it(label):
    got = said(label)
    assert got["action"] == "unknown" and "value" not in got


def test_a_box_for_words_and_other_sites_keep_their_words():
    assert said("Do you have hands-on experience with Terraform?", limit=100)["value"] == "Yes"
    assert said("Do you have hands-on experience with Terraform?", site="greenhouse")["value"] == "Yes"


def test_a_copied_jobs_town_is_that_jobs_own_place():
    assert said("City", limit=100, entry_company="Acme Analytics")["value"] == "Remote"
    assert said("City", limit=100, entry_company="Unknown Labs").get("source") != "fact:profile"


def box(question="Largest Zyxo cluster you ran", tried=("Two nodes",), said="Enter a whole number", **more):
    return {"question": question, "tried": list(tried), "said": said, **more}


def ai(monkeypatch, answer):
    from src.autoapply import drafts

    asked = []
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: asked.append(q) or ({"answer": answer} if answer else None))
    return asked


def test_the_ai_is_told_what_was_refused_and_its_number_must_be_known(monkeypatch):
    asked = ai(monkeypatch, "15")
    monkeypatch.setattr(refused, "_known_number", lambda value, b: value == "15")
    assert refused.correct(box(), {}) == "15"
    assert asked[0]["refused"]["tried"] == ["Two nodes"] and asked[0]["refused"]["said"] == "Enter a whole number"
    ai(monkeypatch, "40")
    assert refused.correct(box(), {}) is None        # a number nobody gave


def test_never_the_same_value_twice_nor_words_where_a_number_is_wanted(monkeypatch):
    ai(monkeypatch, "two nodes")
    assert refused.correct(box(said="Invalid input"), {}) is None
    ai(monkeypatch, "a few nodes")
    assert refused.correct(box(), {}) is None


def test_the_prompt_holds_the_refusal(monkeypatch):
    from src.autoapply import drafts

    text = drafts._prompt({"question": "Largest cluster", "type": "text", "options": [], "refused": {**box(), "digits": True}}, {}, facts(), "", "short")
    assert "'Two nodes'" in text and "Enter a whole number" in text and "whole number, as digits" in text


def test_an_accepted_correction_is_kept_for_that_kind_of_box_only(monkeypatch):
    ai(monkeypatch, None)
    refused.accepted([{"question": "Largest Zyxo cluster you ran", "value": "2", "digits": True},
                      {"question": "Why do you want to join us?", "value": "x", "digits": False}], {})
    assert refused.correct(box(), {}) == "2"
    assert refused.correct(box(said="Invalid input"), {}) is None
    assert len(refused._kept()) == 1                 # about one company: not kept


def _open(question, note):
    questions.save({"questions": [{"id": "q1", "key": questions._norm(question), "question": question, "options": [], "type": "text",
                                   "note": note, "jobs": ["j"], "answer": None}], "next": 2})


@pytest.mark.parametrize("question, note, settled", [
    ("Have you worked on Self-Attention in Transformer models?", "LinkedIn said “Invalid input” to: Yes, Y, True", "2"),
    ("From", "LinkedIn said “This field is required” to: ", "(no question: the job is tried again)"),
    ("Current Location?", "LinkedIn said “Invalid input” to: Pune", None),
    ("What is your highest education?", "The answer “Some College” didn't go into the form's box", None),
])
def test_a_refused_question_is_settled_once_the_rules_have_another_answer(question, note, settled):
    _open(question, note)
    assert questions.resolve_known() == (settled is not None)
    assert questions.load()["questions"][0]["answer"] == settled


def test_what_no_run_will_pick_up_leaves_the_waiting_list():
    now = datetime.now().astimezone()
    w = lambda days: {"job": {"role": "r", "company": "c"}, "questions": [], "since": (now - timedelta(days=days)).isoformat()}
    state = {"waiting": {"done": w(1), "old": w(30), "off": w(1), "retry": w(1), "fine": w(1)},
             "tried": {"done": {"status": "applied"}, "retry": {"status": "skipped", "attempts": 1}}}
    left = leave_waiting(state, now, lambda j, job: "its site is switched off" if j == "off" else None)
    assert set(left) == {"done", "old", "off"} and set(state["waiting"]) == {"retry", "fine"}
    assert state["tried"]["old"]["status"] == "waited_too_long" and "off" not in state["tried"]
    assert set(state["left_waiting"]) == {"done", "old", "off"}


def test_a_company_site_job_that_failed_before_it_waited_is_ready_once_answered(monkeypatch):
    from src.atsapply import run

    monkeypatch.setattr(run, "candidates", lambda *a, **k: [])
    monkeypatch.setattr(run, "cfg", lambda: {})
    monkeypatch.setattr(questions, "unanswered", lambda ids: [])
    old = (datetime.now().astimezone() - timedelta(days=3)).isoformat()
    job = {"job_id": "a", "site": "ats:ashby"}
    for attempts, ready in ((1, ["a"]), (3, [])):
        state = {"waiting": {"a": {"job": job, "questions": ["q1"]}}, "tried": {"a": {"status": "skipped", "attempts": attempts, "at": old}}}
        assert [j["job_id"] for j in run.queue(state, False)] == ready


@pytest.mark.parametrize("problems, want", [
    (["LinkedIn: This field is required"], "could not read which question a box asks"),
    (["LinkedIn: What is your notice period? — Invalid input"], "a known answer didn't go into its box"),
    (["Site: Missing entry for required field: Favourite colour of your desk"], "no answer known for a question"),
    (["could not choose: Yes | Are you willing to relocate?"], "a known answer didn't go into its box"),
])
def test_a_stop_says_which_step_failed(problems, want):
    assert refused.why(problems) == want
