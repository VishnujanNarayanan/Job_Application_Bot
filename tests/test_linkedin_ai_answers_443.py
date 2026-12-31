"""The AI's answers reach the LinkedIn form of the job they were made for, and what kept them out (#443).

Made-up facts; the AI, Telegram and LinkedIn are faked."""

import json
from datetime import datetime, timedelta

import pytest

from src.autoapply import drafts, linkedin, questions, reader
from src.autofill import facts as facts_module
from src.autofill import who_applies
from src.autofill.facts import Facts, Salary
from src.autofill.matcher import match_form, years_too

VALUES = {"city": "Pune", "country": "India", "phone": "9000000001", "phone_full": "+91-9000000001", "phone_country_code": "+91", "years_experience": 2}


def facts():
    return Facts(values=dict(VALUES), answers=[], salary=Salary(current=5.0, expected_min=8.0))


def said(label, kind="text", options=(), site="www.linkedin.com", company="Other"):
    return match_form([{"ref": "1", "label": label, "type": kind, "options": list(options), "required": True}], facts(), {"company": company}, site=site)[0]


class Page:
    """A page that takes each function once, as Playwright's does."""

    def __init__(self):
        self.given = {}

    def expose_function(self, name, fn):
        if name in self.given:
            raise RuntimeError("already registered")
        self.given[name] = fn


def test_every_job_of_a_run_gets_its_own_answers(monkeypatch):
    page, asked = Page(), {"question": "Have you used Zyxo?", "ref": "1", "action": "unknown"}
    monkeypatch.setattr(reader, "job_answers", lambda job: {"a": [{"question": "Have you used Zyxo?", "value": "No"}],
                                                            "b": [{"question": "Have you used Zyxo?", "value": "Yes"}]}.get(job, []))
    monkeypatch.setattr(facts_module, "load_facts", facts)
    monkeypatch.setattr(linkedin, "_forward", lambda r: {"status": 200, "text": json.dumps({"decisions": [dict(asked)]})})
    monkeypatch.setattr(reader.question_log, "record", lambda *a, **k: None)
    request = {"url": "http://x/autofill/match", "data": json.dumps({"url": "https://www.linkedin.com/jobs/view/1", "fields": [
        {"ref": "1", "label": "Have you used Zyxo?", "type": "text", "options": []}]})}
    got = []
    for job in ("a", "b", "c"):
        linkedin.on_job(page, job)
        got.append(json.loads(page.given["__jabRequest"](request)["text"])["decisions"][0])
    assert [d.get("value") for d in got] == ["No", "Yes", None]
    assert got[1]["alts"] == ["2"]  # a box that refuses the word gets the years


@pytest.mark.parametrize("label, want", [
    ("Mention your CURRENT CTC (write 10, if it's 10LPA)", "5"), ("Mention your EXPECTED CTC (write 20, if it's 20LPA)", "8"),
    ("CTC", "500000"), ("Current CTC", "500000"), ("Expected CTC", "800000"),
])
def test_pay_in_the_unit_the_label_shows(label, want):
    assert said(label)["value"] == want


def test_both_pays_in_one_box_are_written_out_on_linkedin():
    got = said("What is your current and expected CTC?")
    assert got["action"] == "fill" and "5" in got["value"] and "8" in got["value"]


def test_years_with_mobile_in_the_question_is_no_phone_box():
    assert said("How many years of fullstack experience do you have? Need experience in APIs, iOS/Android, mobile sdks and more.")["value"] == "2"
    assert "9000000001" in said("Mobile number")["value"].replace("-", "")


def test_a_small_word_is_no_part_of_the_companys_name():
    ask = "Do you have experience in ZYXO data platform?"
    assert said(ask, "radio", ["Yes", "No"], company="Datavruti")["value"] == "Yes"
    assert said("Have you worked with Envoy?", "radio", ["Yes", "No"], company="envoyglobalinc").get("value") != "Yes"


@pytest.mark.parametrize("label, years", [
    ("Have you worked on Self-Attention in Transformer models?", True), ("Do you have hands-on experience with Terraform?", True),
])
def test_a_skill_box_that_refuses_yes_gets_the_years_last(label, years):
    got = said(label)
    assert got["value"] == "Yes" and (got["alts"][-1] == "2") is years
    assert "2" not in (said(label, site="greenhouse").get("alts") or [])


@pytest.mark.parametrize("label", ["Are you comfortable working in night shifts?", "What is your primary motivation for exploring new opportunities?"])
def test_no_years_where_no_skill_is_asked(label):
    decision = {"action": "fill", "value": "Yes", "key": None}
    assert years_too(decision, {"label": label, "type": "text"}, facts(), "www.linkedin.com") == decision


def test_a_bare_skill_label_that_refuses_a_sentence_gets_the_years():
    decision = {"action": "fill", "value": "I have used Terraform for AWS.", "key": None}
    label = "Infrastructure as Code using Terraform, ARM templates, or Bicep"
    assert years_too(decision, {"label": label, "type": "text"}, facts(), "www.linkedin.com")["alts"] == ["2"]


def test_how_many_years_is_never_a_check_of_who_applies(monkeypatch):
    monkeypatch.setattr(who_applies, "_ask", lambda text: True)
    monkeypatch.setattr(who_applies, "_kept", lambda: {"how many years of experience do you have with ai-powered image editing?": True})
    assert not who_applies.asks_who_applies("How many years of experience do you have with AI-powered image editing?")
    assert who_applies.asks_who_applies("Was AI used to complete this application?", ask_ai=False)


def test_questions_asked_while_no_ai_could_be_reached_are_put_to_it_again(monkeypatch, tmp_path):
    monkeypatch.setattr(questions, "STORE", tmp_path / "questions.json")
    monkeypatch.setattr(questions, "_chat", lambda: "42")
    monkeypatch.setattr(questions, "_call", lambda method, **k: {"message_id": 1})
    monkeypatch.setattr(questions, "_show", lambda *a, **k: True)
    monkeypatch.setattr(questions, "auto_answer_on", lambda: True)
    monkeypatch.setattr(questions, "drafts_on", lambda: True)
    monkeypatch.setattr(questions, "_keep", lambda q, answer, by=None, **k: q.update(answer=answer, by=by))
    now = datetime.now()

    def q(n, hours=1, **more):
        return {"id": n, "key": n, "question": n, "options": [], "type": "text", "jobs": [], "answer": None, "message_id": 1,
                "asked_at": (now - timedelta(hours=hours)).isoformat(timespec="seconds"), **more}

    questions.save({"questions": [q("new"), q("old", 90), q("refused", note="LinkedIn said no"), q("fact", fact={"name": "x"})], "offset": 0, "next": 5})
    tried = []
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: tried.append(q["id"]))
    for _ in range(5):
        assert questions.answer_later() == 0
    assert tried == ["new"] * questions.AGAIN_TRIES  # no AI all day: not for ever

    state = questions.load()
    state["questions"][0]["again"] = 0
    questions.save(state)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "Yes", "source": "profile", "by": "llm"})
    assert questions.answer_later() == 1
    assert [x["answer"] for x in questions.load()["questions"]] == ["Yes", None, None, None]
