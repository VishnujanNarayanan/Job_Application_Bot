"""A saved pick or word is not used where the question asks for something else (2026-12-27)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

PICK = {"key": None, "asks": ["Available to join (in days)", "When will you be available to join us?"], "answer": "30 Days", "asked": True,
        "options": ["Immediate", "30 Days", "60 Days"], "source": "learned:l1", "trusted": False, "choose": []}
LEVEL = {"key": "interest_level", "asks": ["level of interest", "interest in this role"], "answer": "High", "source": "answers:interest_level",
         "choose": ["High"], "trusted": True}


def _answer(label, options=(), type_="text"):
    facts = Facts(values={"notice_days": 15}, salary={}, answers=[dict(PICK), dict(LEVEL)])
    return match_form([{"ref": "1", "label": label, "type": type_, "options": list(options), "required": True}], facts, job={"company": "X"})[0]


def test_the_days_box_gets_the_real_notice_period():
    assert _answer("Available To Join (in days)", type_="number")["value"] == "15"


def test_the_same_list_still_gets_the_pick():
    assert _answer("When will you be available to join us?", PICK["options"], "radio")["value"] == "30 Days"


@pytest.mark.parametrize("label", ["What initially sparked your interest in this role?", "What drew you to your interest in this role?"])
def test_an_open_question_never_gets_one_word(label):
    assert _answer(label, type_="textarea").get("value") != "High"


def test_the_level_of_interest_is_still_answered():
    assert _answer("What is your level of interest?")["value"] == "High"


LINKS = {"github": "https://github.com/someone", "portfolio": "https://someone.dev", "linkedin": "https://linkedin.com/in/someone"}


def _fact(label, type_="textarea"):
    facts = Facts(values={**LINKS, "how_heard": "Company website"}, salary={}, answers=[])
    return match_form([{"ref": "1", "label": label, "type": type_, "options": [], "required": True}], facts, job={"company": "X"})[0].get("value")


@pytest.mark.parametrize("label", [
    "Tell us about the product or services your most recent company offers. In 2–3 sentences, explain what it does, and share the company/product website. *",
    "Tell us about the most relevant backend system you have built. Explain the problem and what you delivered. Share a demo, GitHub repository, or walkthrough if available. *"])
def test_asked_to_explain_a_link_alone_is_no_answer(label):
    assert not str(_fact(label) or "").startswith("http")


@pytest.mark.parametrize("label,want", [("Please share your GitHub profile", "github"), ("Tell us your LinkedIn profile link", "linkedin"), ("Portfolio / website", "portfolio")])
def test_a_link_asked_for_is_still_given(label, want):
    assert _fact(label, "text") == LINKS[want]


def test_where_the_job_was_found_is_not_who_referred():
    assert _fact("Where did you find this job opportunity? (e.g., LinkedIn, Twitter). If someone referred you, please mention their name and contact number. "
                 "(Write NA if not applicable). *") == "Company website"
