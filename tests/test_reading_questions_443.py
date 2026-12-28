"""#443: the AI labels a question once, code answers it from the saved facts. Every fact here is made up."""

from __future__ import annotations

from datetime import date

import pytest

from src.autofill import answering, reading
from src.autofill.facts import Facts, Salary
from src.autofill.reading import Checks, Label, Labels, ValueChecks

YN = ["Yes", "No"]
TODAY = date(2026, 1, 10)
JOB = {"company": "Example Corp", "location": "Pune, India"}


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(reading, "OWN", tmp_path / "own_facts.yaml")
    monkeypatch.setattr(reading, "KEPT", tmp_path / "question_labels.json")


def saved(**answers) -> Facts:
    rows = [{"key": k, "asks": [k], "answer": v[0] if isinstance(v, tuple) else v, "choose": list(v[1]) if isinstance(v, tuple) else [],
             "source": f"answers:{k}", "trusted": True} for k, v in answers.items()]
    return Facts(values={"citizenship": "India", "country": "India", "city": "Testville", "date_of_birth": "2000-01-01", "notice_days": 20,
                         "years_experience": 2, "first_name": "Asha", "_employers": [{"company": "Oldfirm", "current": False}]},
                 salary=Salary(), answers=rows)


def ans(fact, facts=None, options=YN, box="radio", job=JOB, question="q", **label):
    f = {"ref": "q", "label": question, "type": box, "options": options, "required": True}
    return answering.answer(Label(fact=fact, enough=label.pop("enough", True), **label), f, facts or saved(), job, TODAY)


@pytest.mark.parametrize("label, want", [
    (dict(fact="citizenship", places=["India"]), "Yes"),
    (dict(fact="citizenship", places=["United States"]), "No"),
    (dict(fact="citizenship", places=["India"], opposite=True), "No"),
    (dict(fact="work_right"), "Yes"),
    (dict(fact="sponsorship"), "No"),
    (dict(fact="sponsorship", opposite=True), "Yes"),
    (dict(fact="sponsorship", places=["Germany"]), "Yes"),
    (dict(fact="lives_in", places=["Chennai"]), "Yes"),
    (dict(fact="lives_in", places=["United States"]), "No"),
    (dict(fact="adult"), "Yes"),
    (dict(fact="adult", number=30), "No"),
    (dict(fact="adult", opposite=True), "No"),
    (dict(fact="skill", subject="Rust"), "Yes"),
    (dict(fact="employed_here", subject="Oldfirm"), "Yes"),
    (dict(fact="notice_days", number=1, unit="months"), "Yes"),
    (dict(fact="notice_days", number=2, unit="weeks"), "No"),
])
def test_yes_no(label, want):
    got = ans(**label)
    assert (got.status, got.value) == ("answer", want)


def test_any_other_country_is_the_saved_word_on_it():
    other = dict(fact="citizenship", places=["India"], other_than=True)
    assert ans(facts=saved(no_other_citizenship="No"), **other).value == "No"
    assert ans(facts=saved(no_other_citizenship="Yes, one more"), **other).value == "Yes"
    assert ans(**other).status == "leave"


def test_a_place_no_one_knows_is_not_guessed():
    assert ans("work_right", job={"location": "Remote"}).status == "leave"
    assert ans("citizenship", places=["Atlantis"]).status == "leave"


def test_the_options_that_say_yes_and_no():
    opts = ["I prefer not to say", "I have one", "I do not have one"]
    kw = dict(options=opts, yes_options=[2], no_options=[3])
    assert ans("disability", saved(disability="No"), **kw).value == "I do not have one"
    assert ans("disability", saved(disability="Yes"), **kw).value == "I have one"
    assert ans("disability", saved(disability="No"), options=opts, yes_options=[2]).status == "leave"


def test_no_fact_is_asked_and_never_guessed():
    assert ans("disability").status == "no_fact"
    assert ans("other", statement="owns a boat").status == "no_fact"
    assert ans("other").status == "leave"
    assert ans("citizenship", places=["India"], enough=False).status == "no_fact"
    assert ans("identity_card", saved(has_pan="Yes"), subject="voter card").status == "no_fact"
    assert ans("identity_card", saved(has_pan="Yes"), subject="PAN card").value == "Yes"


@pytest.mark.parametrize("label", [dict(fact="essay"), dict(fact="consent"), dict(fact="is_a_bot"), dict(fact="other", this_job_only=True),
                                   dict(fact="citizenship", places=["India"], condition="if you live abroad")])
def test_left_as_before(label):
    assert ans(**label).status == "leave"


def test_written_facts_take_the_boxes_shape():
    assert ans("first_name", options=[], box="text", asks="words", question="Given name").value == "Asha"
    assert ans("notice_days", options=["Immediate", "15 to 30 days", "60 days"], asks="amount", question="Notice period").value == "15 to 30 days"
    marks = saved(cgpa="8.1", twelfth="70%")
    assert ans("marks", marks, options=[], box="text", asks="amount", subject="12th", question="12th marks").value == "70%"
    assert ans("marks", marks, options=[], box="text", asks="amount", subject="CGPA", question="CGPA").value == "8.1"


def fake(monkeypatch, read=(), checks=(), gives=()):
    from src.llm import client

    calls = []

    def complete(model, prompt, system=None, **_):
        calls.append((model, prompt, client._allowed.get()))
        if model is Labels:
            return Labels(items=[{"n": i, **x} for i, x in enumerate(read, 1)])
        rows, field = (checks, None) if model is Checks else (gives, "gives")
        return model(items=[{"n": i, "gives": x} if field else {"n": i, "if_true": x[0], "if_false": x[1]} for i, x in enumerate(rows, 1)])

    monkeypatch.setattr(client, "complete", complete)
    return calls


def test_read_once_checked_and_kept(monkeypatch):
    calls = fake(monkeypatch, [{"fact": "citizenship", "places": "India", "number": ""}], [("yes", "no")])
    first = reading.label_of("Are you a citizen of India?", "radio", YN)
    assert first.enough and first.places == ["India"] and len(calls) == 2
    assert reading.label_of("are you a citizen of INDIA", "radio", ["No", "Yes"]) == first.model_copy(update={"n": 0})
    assert len(calls) == 2                                       # the same wording: no AI
    assert all(allowed == {"groq", "gemini-free"} for *_, allowed in calls)   # never the paid key


@pytest.mark.parametrize("said, opposite, enough", [
    (("yes", "no"), False, True), (("no", "yes"), True, True), (("no", "yes"), False, False),
    (("yes", "cannot_tell"), False, False), (("cannot_tell", "cannot_tell"), False, False)])
def test_the_second_look_decides(monkeypatch, said, opposite, enough):
    fake(monkeypatch, checks=[said])
    assert reading.check(["q"], [Label(fact="bankruptcy", opposite=opposite)])[0].enough is enough


def test_written_facts_are_looked_at_twice_too(monkeypatch):
    calls = fake(monkeypatch, gives=["no", "yes"])
    got = reading.check(["Manager's name", "Your name"], [Label(fact="full_name", asks="words")] * 2)
    assert [x.enough for x in got] == [False, True] and calls[0][0] is ValueChecks


def test_options_in_another_order_keep_their_meaning(monkeypatch):
    fake(monkeypatch, [{"fact": "disability", "yes_options": [1], "no_options": [2]}], [("yes", "no")])
    reading.label_of("Disability", "radio", ["I have one", "I have none"])
    assert reading.kept_label("Disability", ["I have none", "I have one"]).yes_options == [2]


def test_a_new_fact_is_asked_once_and_answers_other_wordings(monkeypatch):
    calls = fake(monkeypatch, [{"fact": "other", "statement": "owns a two-wheeler"}])
    q1, q2 = "Do you own a two-wheeler?", "Are you without a motorbike of your own?"
    label = reading.label_of(q1, "radio", YN)
    f = {"ref": "q", "type": "radio", "options": YN}
    assert answering.answer(label, {**f, "label": q1}, saved(), JOB).status == "no_fact"
    name = reading.add_fact(label)
    assert reading.add_fact(label) == name                       # the same thing is one fact
    assert reading.kept_label(q1, YN) is None                    # read again now that a fact may fit
    fake(monkeypatch, [{"fact": name, "opposite": True}], [("no", "yes")])
    other = reading.label_of(q2, "radio", YN)
    assert answering.answer(other, {**f, "label": q2}, saved(), JOB).status == "pending"
    assert reading.settle_fact(name, True)
    assert answering.answer(other, {**f, "label": q2}, saved(), JOB).value == "No"
    assert len(calls) == 1


def test_every_fact_named_in_the_code_is_in_the_list():
    listed = reading.catalog()
    assert set(answering._SAVED) <= set(listed["yes"])
    assert set(answering._KEYS) | set(answering._ANSWERS) | set(answering._BY_SUBJECT) <= set(listed["value"])
