"""#397: a drafted answer reads as the candidate typed it."""
import re

import pytest

from src.autoapply import drafts

Q = {"id": "q1", "question": "Why do you want to work here?", "type": "textarea", "options": [], "company": "Acme"}


@pytest.fixture
def says(monkeypatch):
    """The model's answers, in turn; returns the prompts it was sent."""
    from src.autofill import facts
    from src.llm import client

    def start(*answers):
        left, prompts = list(answers), []

        def complete(model, prompt, system=None):
            prompts.append(prompt)
            got = left.pop(0)
            if isinstance(got, Exception):
                raise got
            return drafts.Draft(can_answer=True, answer=got, source="advert")

        monkeypatch.setattr(client, "complete", complete)
        monkeypatch.setattr(facts, "load_facts", lambda *a, **k: None)
        monkeypatch.setattr(drafts, "_prompt", lambda *a, **k: "PROMPT")
        monkeypatch.setattr(drafts, "advert", lambda jobs: "")
        return prompts

    return start


def test_a_plain_answer_is_kept_and_not_asked_again(says):
    prompts = says("I build data pipelines in Python, and your team runs many of them.")
    assert drafts._llm(Q, {}, "essay")["answer"] == "I build data pipelines in Python, and your team runs many of them."
    assert len(prompts) == 1


def test_an_ai_phrase_is_redrafted_once(says):
    prompts = says("I'm excited to leverage my skills at Acme.", "I want to work on your data pipelines.")
    assert drafts._llm(Q, {}, "essay")["answer"] == "I want to work on your data pipelines."
    assert len(prompts) == 2 and "excited" in prompts[1]


@pytest.mark.parametrize("second", ["I’m excited to build robust ETL pipelines.", "error"])
def test_what_the_second_draft_still_says_is_put_plainly(says, second):
    from src.llm.client import LLMError

    says("I’m excited to build robust ETL pipelines.", LLMError("busy") if second == "error" else second)
    assert drafts._llm(Q, {}, "essay")["answer"] == "I want to build ETL pipelines."


def test_the_options_of_a_list_are_never_reworded(says):
    q = {**Q, "type": "combobox", "options": ["Excited – very", "Not sure"]}
    says("Excited – very")
    assert drafts._llm(q, {}, "choice")["answer"] == "Excited – very"


@pytest.mark.parametrize("text,plain", [
    ("I leveraged Docker and AWS.", "I used Docker and AWS."),
    ("I built a robust ETL job.", "I built an ETL job."),
    ("Furthermore, my work aligns perfectly with this role.", "My work fits this role."),
    ("I utilized SQL.", "I used SQL."),
    ("I am passionate about data.", "I like data."),
])
def test_plain_words(text, plain):
    assert drafts.plain_words(text) == plain
    assert not drafts.ai_words(plain)


def test_a_term_and_the_questions_own_words_stay():
    assert not drafts.ai_words("Operating leverage rises with fixed costs.")
    assert not drafts.ai_words("I am passionate about cycling.", "What are you passionate about? I am passionate about ...")


def test_marks_no_keyboard_has():
    assert drafts.typed("end‑to‑end work — mostly SQL, 2021–2025, “live”") == 'end-to-end work, mostly SQL, 2021-2025, "live"'
    assert not re.search(r"[–—‑]", drafts.typed("a – b — c‑d"))
