"""A rule and a saved answer that contradict each other are settled by the AI, which knows the standing rules. Made-up facts."""

import json

import pytest

from src.autofill import settle
from src.autofill.facts import Facts, Salary
from src.autofill.matcher import match_form

OFFICE = "This position is based in our office in Hyderabad. Are you comfortable working from the office and willing to relocate to Hyderabad?"


def facts(*answers):
    return Facts(values={"city": "Pune", "country": "India", "citizenship": "India", "years_experience": 2, "notice_days": 15, "willing_to_relocate": "Yes",
                         "email": "asha.rao@example.com"},
                 answers=[{"key": None, "not": [], "choose": [], "options": [], "trusted": True, "source": "learned:l1", **a} for a in answers],
                 salary=Salary(current=5.0, expected_min=8.0))


def said(label, known, kind="combobox", options=(), auto=True):
    return match_form([{"ref": "1", "label": label, "type": kind, "options": list(options), "required": True}], known,
                      {"company": "Acme Corp", "location": "Hyderabad, India"}, site="greenhouse/acme", auto=auto)[0]


@pytest.fixture
def ai(monkeypatch, tmp_path):
    monkeypatch.setattr(settle, "KEPT", tmp_path / "settled.json")
    monkeypatch.setattr("src.autofill.who_applies._ask", lambda text: False)
    asked = []

    def answer(choice):
        def _ask(text):
            asked.append(text)
            if isinstance(choice, Exception):
                raise choice
            return choice
        monkeypatch.setattr(settle, "_ask", _ask)
        return asked
    return answer


TEXTS = "Do you agree to receive our newsletters and marketing text messages?"
SAVED_YES = {"asks": [TEXTS], "answer": "Yes"}


def texts(**more):
    return said(TEXTS, facts(SAVED_YES), "radio", ["Yes", "No"], **more)


def test_the_ai_picks_between_two_answers_and_its_choice_is_kept(ai):
    asked = ai(2)
    first = texts()
    assert first["value"] == "Yes" and first["ref"] == "1" and first["source"] == "learned:l1"
    assert texts()["value"] == "Yes" and len(asked) == 1
    assert "STANDING RULES" in asked[0] and "15 days" in asked[0] and "asha.rao" not in asked[0]
    assert list(json.loads(settle.KEPT.read_text()).values()) == [2]


def test_neither_fits_and_the_question_is_open(ai):
    ai(0)
    got = texts()
    assert got["action"] == "unknown" and "value" not in got and "contradict" in got["reason"]


@pytest.mark.parametrize("choice", [RuntimeError("no AI"), 7])
def test_without_the_ai_the_answer_stays_and_nothing_is_kept(ai, choice):
    ai(choice)
    assert texts()["value"] == "No"
    assert not settle.KEPT.exists()


def test_the_operators_own_browser_never_waits_for_it(ai):
    asked = ai(2)
    assert texts(auto=False)["value"] == "No" and not asked


def test_a_saved_answer_of_another_kind_gives_way_to_the_rule(ai):
    asked = ai(2)
    fields = [{"ref": "1", "label": OFFICE, "type": "combobox", "options": [], "required": True}]
    used = [{"ref": "1", "action": "fill", "key": None, "source": "learned:l1", "value": "Hyderabad", "question": OFFICE}]
    got = settle.settled(fields, used, facts(), {"location": "Hyderabad, India"})[0]
    assert got["value"].startswith("Yes") and len(asked) == 1


def test_texts_about_this_application_are_not_marketing(ai):
    asked = ai(1)
    label = "Check Yes or No to indicate your agreement to receive text message updates from Acme Corp regarding your job application."
    options = ["Yes - I consent to receiving text messages", "No - I do not consent to receiving text messages"]
    assert said(label, facts({"asks": ["receive text message updates"], "answer": "Yes", "choose": [options[0]], "key": "recruiting_texts", "source": "answers:recruiting_texts"}), "radio", options)["value"] == options[0]
    assert said(label, facts(), "radio", options)["action"] == "unknown" and not asked


def test_what_is_no_answer_to_the_question_is_no_rival(ai):
    asked = ai(2)
    label = "Are you currently employed by any department or agency of any national, regional, state or local government?"
    fields = [{"ref": "1", "label": label, "type": "combobox", "options": [], "required": True}]
    used = [{"ref": "1", "action": "fill", "key": None, "source": "learned:l1", "value": "No", "question": label}]
    assert settle.settled(fields, used, facts(), {})[0]["value"] == "No" and not asked


def test_the_same_answer_in_another_form_asks_nobody(ai):
    asked = ai(2)
    fields = [{"ref": "1", "label": "What is your notice period?", "type": "text", "options": [], "required": True}]
    used = [{"ref": "1", "action": "fill", "key": None, "source": "learned:l1", "value": "15", "question": "What is your notice period?"}]
    assert settle.settled(fields, used, facts(), {})[0]["value"] == "15" and not asked


@pytest.mark.parametrize("one, two, want", [
    ("15 days", "15", False), ("Kochi, Kerala, India", "kochi", False), ("Yes", "I acknowledge", False), ("Yes", "Yes, I'm open to relocating.", False),
    ("Yes", "No", True), ("Yes", "Hyderabad", True), ("1 month", "NA - Immediate", True), ("30 days", "Less than 15 days", True), ("", "No", False),
    ("No", "I do not consent", False), ("No notice period", "Immediate", True),
])
def test_what_is_a_contradiction(one, two, want):
    assert settle.contradict(one, two) is want and settle.contradict(two, one) is want


def test_contact_details_and_pay_are_never_sent(ai):
    asked = ai(1)
    said("Email", facts({"asks": ["Email"], "answer": "someone@example.com"}), "text")
    said("Expected salary", facts({"asks": ["Expected salary"], "answer": "Negotiable"}), "text")
    assert not asked


def test_private_facts_are_left_out_of_the_standing_rules(monkeypatch):
    monkeypatch.setattr("src.autofill.reading.own_facts", lambda: {
        "race": {"kind": "value", "says": "race", "value": "X"}, "relatives": {"kind": "yes", "says": "has a relative at the company", "value": False},
        "not_known": {"kind": "yes", "says": "agrees to arbitration", "value": None}})
    lines = settle.standing(facts())
    assert "has a relative at the company: No" in lines
    assert not any("race" in x or "arbitration" in x for x in lines)


def test_the_ai_that_writes_answers_is_told_the_standing_rules(monkeypatch):
    from src.autoapply import drafts
    monkeypatch.setattr(drafts, "bullets", lambda: ())
    monkeypatch.setattr(drafts, "certifications", lambda: ())
    text = drafts._prompt({"question": "How long have you been doing this sort of work?", "type": "text"}, {"role": "Engineer", "company": "Acme Corp"}, facts(), "", "short")
    assert "STANDING RULES" in text and "in anything that is asked about: 2" in text and "Never 0" in text and "asha.rao" not in text


@pytest.mark.parametrize("label, written", [
    ("Are you currently working for a client or vendor of Acme Corp?", True), ("Do you have any agreement that restricts who you may work with, such as a non-compete?", True),
    ("Will you need a visa to work at this location?", True),
    ("What is your date of birth?", False), ("What is your expected Cost to Company?", False), ("Have you ever been convicted of a felony?", False),
    ("What is your passport number?", False), ("If yes, please provide details", False),
])
def test_what_no_saved_fact_answers_goes_to_the_ai_with_the_rules(monkeypatch, label, written):
    """"Working for a client or vendor of ours?": no fact was picked and the question was dropped, which stopped the form."""
    from src.autoapply import drafts, known_facts

    asked = []
    monkeypatch.setattr(known_facts, "answer", lambda q, job: None)
    monkeypatch.setattr(drafts, "_llm", lambda q, job, k: asked.append(k) or {"answer": "No", "source": "standing rules", "by": "llm"})
    got = drafts.draft({"question": label, "options": ["Yes", "No"], "type": "radio"}, {"company": "Acme Corp"})
    assert bool(got) is written and len(asked) == written


def test_a_saved_fact_still_comes_before_the_ai_writes(monkeypatch):
    from src.autoapply import drafts, known_facts

    monkeypatch.setattr(known_facts, "answer", lambda q, job: {"answer": "15 days", "source": "your saved answer: notice", "by": "llm"})
    monkeypatch.setattr(drafts, "_llm", lambda *a: pytest.fail("not needed"))
    assert drafts.draft({"question": "How long is your notice at present?", "options": [], "type": "text"}, {})["answer"] == "15 days"
