"""An answer that says less than its question asks is caught whoever gave it: the reader, a saved fact or the AI (#443)."""

import pytest

from src.autoapply import drafts, reader
from src.autofill import answering, facts, reading
from src.autofill.facts import Facts
from src.autofill.kinds import too_short
from src.llm import client

ASKED = "Have you used any AI tools like Copilot in your development? How do you ensure the code quality?"


@pytest.mark.parametrize("question, kind, options, answer, short", [
    (ASKED, "text", [], "Yes", True),
    (ASKED, "textarea", [], "Yes, I use Copilot and review every change with tests.", False),
    (ASKED, "radio", ["Yes", "No"], "Yes", False),
    ("Do you have experience with SQL?", "text", [], "Yes", False),
    ("Can you start within 30 days?", "text", [], "Yes", False),
])
def test_what_says_too_little(question, kind, options, answer, short):
    assert bool(too_short({"question": question, "type": kind, "options": options}, answer)) is short


def test_a_fact_that_is_only_part_of_the_answer_is_left_for_the_writer(monkeypatch):
    got = type("Got", (), {"status": "answer", "value": "Yes", "fact": "skill"})()
    monkeypatch.setattr(reader, "on", lambda: True)
    monkeypatch.setattr(reader, "_load", dict)
    monkeypatch.setattr(reading, "label_of", lambda *a: None)
    monkeypatch.setattr(answering, "answer", lambda *a: got)
    monkeypatch.setattr(facts, "load_facts", lambda: Facts(values={}, answers=[]))
    assert reader.solve({"question": ASKED, "type": "text", "options": []}, {"job_id": "x"}) is None
    assert reader.solve({"question": "Have you used any AI tools?", "type": "text", "options": []}, {"job_id": "x"})["answer"] == "Yes"


@pytest.mark.parametrize("second, want", [("I use Copilot and check its code with tests and review.", "I use Copilot and check its code with tests and review."), ("Yes", None)])
def test_the_writer_is_asked_once_more_and_never_gives_the_bare_yes(monkeypatch, second, want):
    said, prompts = ["Yes", second], []

    def complete(model, prompt, **_):
        prompts.append(prompt)
        return drafts.Draft(can_answer=True, answer=said.pop(0), source="facts")

    monkeypatch.setattr(client, "complete", complete)
    monkeypatch.setattr(facts, "load_facts", lambda: Facts(values={}, answers=[]))
    monkeypatch.setattr(drafts, "advert", lambda ids: "")
    monkeypatch.setattr(drafts, "_prompt", lambda *a: "PROMPT")
    got = drafts._llm({"question": ASKED, "type": "text", "options": []}, {}, "essay")
    assert (got and got["answer"]) == want and len(prompts) == 2 and "every part" in prompts[1]


@pytest.mark.parametrize("label, key", [
    ("State reason for gaps, if any, in your employment", None),
    ("State the reason for leaving", None),
    ("Please state your notice period", "notice_period"),
    ("State", "state"),
    ("State / Province", "state"),
    ("State of residence", "state"),
])
def test_to_state_something_is_no_state(label, key):
    from src.autofill.matcher import match_form

    saved = Facts(values={"state": "Goa", "notice_period": "15 days"}, answers=[])
    got = match_form([{"ref": "q", "label": label, "type": "text", "options": [], "required": True}], saved, {})[0]
    assert (got.get("key") if got.get("action") == "fill" else None) == key
