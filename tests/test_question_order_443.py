"""The order for step 2 of #443: own exact answer, the reading, then a rule that is about the question."""

import json

import pytest

from src.autoapply import order, reader
from src.autofill import answering, reading
from src.autofill.facts import Facts
from src.autofill.reading import Label

FACTS = Facts(values={"email": "a@b.c", "city": "Pune", "phone": "99", "citizenship": "India"},
              answers=[{"source": "learned:l1", "asks": ["Any relatives here?"], "answer": "Yes", "by": None},
                       {"source": "learned:l2", "asks": ["Any friends here?"], "answer": "Yes", "by": "llm"}])


def d(question, value, source, key=None, **more):
    return {"ref": "1", "question": question, "value": value, "source": source, "key": key, "action": "fill" if value else "unknown", **more}


@pytest.mark.parametrize("decision, box, may", [
    (d("Any relatives here?", "Yes", "learned:l1"), "text", False),       # the operator's own words for it
    (d("Any friends here?", "Yes", "learned:l2"), "text", True),          # the AI's once
    (d("Any relatives working here?", "Yes", "learned:l1"), "text", False),      # close to it
    (d("Any relatives working here?", "Yes", "answers:relatives"), "text", True),
    (d("Right to work?", "Yes", "fact:work_authorization", "work_authorization"), "checkbox_group", False),
    (d("Right to work?", None, None, "work_authorization"), "checkbox_group", True),
    (d("I agree to the terms", "Yes", "fact:consent_box", "consent_box"), "checkbox", False),
    (d("From month", "06", "fact:profile"), "text", False),
    (d("Preferred location", "Pune", "fact:preferred_place", "preferred_place"), "text", False),
])
def test_what_may_be_read_over(decision, box, may):
    assert order.may_change(decision, {"type": box}, order.own_words(FACTS)) is may


@pytest.mark.parametrize("decision, fact, read, want", [
    (d("Are you in Pune?", "Yes", "fact:based_in_place", "based_in_place"), "lives_in", "No", ("No", "read")),
    (d("Which email platforms have you used?", "a@b.c", "fact:email", "email"), "skill", None, (None, "stopped")),
    (d("Email", "a@b.c", "fact:email", "email"), "email", "other", ("a@b.c", "rule")),
    (d("Phone", "99", "fact:phone", "phone"), "phone", "+91 99", ("99", "rule")),
    (d("City", "Pune", "fact:city", "city"), "location", None, ("Pune", "rule")),
    (d("Why us?", None, None), "other", None, (None, "rule")),
])
def test_who_answers(monkeypatch, decision, fact, read, want):
    monkeypatch.setattr(answering, "answer", lambda *a, **k: answering.Answered("answer" if read else "leave", read, fact))
    assert order.decide(decision, {"type": "text"}, Label(fact=fact), FACTS, {}) == want


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(order, "on", lambda: True)
    monkeypatch.setattr(order, "_where", lambda j: "Pune, India")
    monkeypatch.setattr("src.autofill.facts.load_facts", lambda *a: FACTS)
    monkeypatch.setattr(reader, "_load", lambda: {})
    monkeypatch.setattr(reading, "kept_label", lambda q, o: None)
    monkeypatch.setattr(reading, "keep", lambda rows, labels: None)
    fields = [{"ref": "1", "label": "Which email platforms have you used?", "type": "text"}, {"ref": "2", "label": "Email", "type": "text"}]
    said = [d("Which email platforms have you used?", "a@b.c", "fact:email", "email"), {**d("Email", "a@b.c", "fact:email", "email"), "ref": "2"}]
    return {"data": json.dumps({"job_id": "j", "url": "https://x.com", "fields": fields})}, {"status": 200, "text": json.dumps({"decisions": said, "job": {}})}


def test_a_page_is_read_once_and_only_the_wrong_one_taken_back(page, monkeypatch):
    calls = []
    monkeypatch.setattr(reading, "read_well", lambda rows: calls.append(len(rows)) or [Label(fact="other"), Label(fact="email", gives=True, asks="words")])
    got = json.loads(order.put_first(*page)["text"])["decisions"]
    assert [(x["action"], x.get("value")) for x in got] == [("unknown", None), ("fill", "a@b.c")] and calls == [2]


def test_with_no_ai_the_rules_stand(page, monkeypatch):
    monkeypatch.setattr(reading, "read_well", lambda rows: (_ for _ in ()).throw(RuntimeError("used up")))
    assert order.put_first(*page) == page[1]
    monkeypatch.setattr(order, "on", lambda: False)
    assert order.put_first(*page) is page[1]
