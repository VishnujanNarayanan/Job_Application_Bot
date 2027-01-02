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
    if label.pop("enough", True):
        no = label.get("opposite", False)
        label = {"if_true": "no" if no else "yes", "if_false": "yes" if no else "no", "gives": True, **label}
    return answering.answer(Label(fact=fact, **label), f, facts or saved(), job, TODAY)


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
    assert ans("other", question="Do you own a boat?", statement="owns a boat").status == "no_fact"
    assert ans("other", statement="has a month", enough=False).status == "leave"
    assert ans("other").status == "leave"
    assert ans("citizenship", places=["India"], enough=False).status == "leave"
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


def test_how_soon_is_the_notice_period_whatever_the_reading_took_it_for():
    steps = ["Immediate", "15 Days - 30 days", "30 Days - 45 days"]
    assert ans("start_immediately", saved(start_immediately="Yes"), options=steps, yes_options=[1], no_options=[2, 3]).value == steps[1]
    assert ans("start_immediately", saved(start_immediately="Yes")).value == "Yes"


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
    assert all(allowed == set(reading.FREE) and "gemini" not in allowed for *_, allowed in calls)   # never the paid key


@pytest.mark.parametrize("said, opposite, true, false", [
    (("yes", "no"), False, True, False), (("no", "yes"), True, False, True), (("no", "yes"), False, None, None),
    (("yes", "cannot_tell"), False, True, None), (("cannot_tell", "no"), False, None, False), (("cannot_tell", "cannot_tell"), False, None, None)])
def test_the_second_look_decides_by_the_side_that_holds(monkeypatch, said, opposite, true, false):
    fake(monkeypatch, checks=[said])
    got = reading.check(["q"], [Label(fact="bankruptcy", opposite=opposite)])[0]
    assert (got.follows(True), got.follows(False)) == (true, false)


def test_only_the_side_that_holds_answers():
    facts = saved(criminal_record="No", willing_to_relocate="Yes")
    assert ans("criminal_record", facts, if_true="yes", if_false="cannot_tell").status == "leave"
    assert ans("willing_to_relocate", facts, if_true="yes", if_false="cannot_tell").value == "Yes"


def test_a_no_answers_a_request_for_the_details_and_a_yes_does_not():
    box = dict(options=[], box="text", asks="words")
    assert ans("relatives", saved(relatives="No"), **box).value == "No"
    assert ans("relatives", saved(relatives="Yes"), **box).status == "leave"


def test_written_facts_are_looked_at_twice_too(monkeypatch):
    calls = fake(monkeypatch, gives=["no", "yes"])
    got = reading.check(["Manager's name", "Your name"], [Label(fact="full_name", asks="words")] * 2)
    assert [x.gives for x in got] == [False, True] and calls[0][0] is ValueChecks


def test_options_in_another_order_keep_their_meaning(monkeypatch):
    fake(monkeypatch, [{"fact": "disability", "yes_options": [1], "no_options": [2]}], [("yes", "no")])
    reading.label_of("Disability", "radio", ["I have one", "I have none"])
    assert reading.kept_label("Disability", ["I have none", "I have one"]).yes_options == [2]


def test_a_new_fact_is_asked_once_and_answers_other_wordings(monkeypatch):
    calls = fake(monkeypatch, [{"fact": "other", "statement": "owns a two-wheeler"}], [("yes", "no")])
    q1, q2 = "Do you own a two-wheeler?", "Are you without a motorbike of your own?"
    label = reading.label_of(q1, "radio", YN)
    f = {"ref": "q", "type": "radio", "options": YN}
    assert answering.answer(label, {**f, "label": q1}, saved(), JOB).status == "no_fact"
    name = reading.add_fact(reading.missing_fact(label))
    assert reading.add_fact(reading.missing_fact(label)) == name                       # the same thing is one fact
    assert reading.kept_label(q1, YN) is None                    # read again now that a fact may fit
    fake(monkeypatch, [{"fact": name, "opposite": True}], [("no", "yes")])
    other = reading.label_of(q2, "radio", YN)
    assert answering.answer(other, {**f, "label": q2}, saved(), JOB).status == "pending"
    assert reading.settle_fact(name, True)
    assert answering.answer(other, {**f, "label": q2}, saved(), JOB).value == "No"
    assert len(calls) == 2


def test_a_listed_fact_never_answered_is_asked_once():
    label = Label(fact="disability", if_true="yes", if_false="no")
    assert reading.add_fact(reading.missing_fact(label)) == "disability"
    assert ans("disability").status == "pending"
    reading.settle_fact("disability", False)
    assert ans("disability").value == "No"
    card = reading.add_fact(reading.missing_fact(Label(fact="identity_card", subject="voter card")))
    assert card != "identity_card" and "voter card" in reading.catalog()["yes"][card]


def test_a_refused_fact_is_read_anew_without_it(monkeypatch):
    calls = fake(monkeypatch, [{"fact": "criminal_record"}], [("cannot_tell", "cannot_tell")])
    label = reading.label_of("Have you been bankrupt?", "radio", YN)
    assert not label.enough
    assert [m is Labels for m, *_ in calls] == [True, False, False, True, False]
    assert "its fact is not criminal_record" in calls[3][1]


def test_every_fact_named_in_the_code_is_in_the_list():
    listed = reading.catalog()
    assert set(answering._SAVED) <= set(listed["yes"])
    assert set(answering._KEYS) | set(answering._ANSWERS) | set(answering._BY_SUBJECT) <= set(listed["value"])


def test_a_date_beside_a_signature_is_not_the_date_of_birth():
    label = Label(fact="date_of_birth", asks="words", gives=True)
    f = {"ref": "1", "type": "text", "options": []}
    assert answering.answer(label, {**f, "label": "Date : day"}, saved()).status == "leave"
    assert answering.answer(label, {**f, "label": "Date of birth"}, saved()).status == "answer"


def test_an_option_read_as_both_yes_and_no_is_no_answer():
    assert ans("start_immediately", saved(start_immediately="Yes"), options=["Yes", "No"], yes_options=[1], no_options=[1]).value == "Yes"
    assert ans("travel", saved(), options=["Image missing", "Image missing"], yes_options=[1], no_options=[1]).status != "answer"


@pytest.mark.parametrize("question, fact", [("Please enter the state you reside in:", "state"), ("Select the country you live in", "country"),
                                            ("Your current city, state and country", "location"), ("Living in Rome? If not, where?", "location")])
def test_where_one_lives_written_out_is_the_part_asked_for(question, fact):
    got = answering.answer(Label(fact="lives_in", asks="words"), {"ref": "1", "label": question, "type": "text", "options": []}, saved())
    assert got.fact == fact


@pytest.mark.parametrize("question", ["If yes, please provide the name", "If you answered \"Yes\" to the previous question, which studio was it?"])
def test_a_follow_up_is_no_question_of_its_own(question):
    assert ans("other", statement="provides a name", question=question, box="text", options=[], asks="words").status == "leave"


def test_a_plain_answer_in_a_box_for_words():
    box = {"options": [], "box": "textarea", "asks": "words"}
    assert ans("skill", question="Do you have experience with Rust?", **box).value == "Yes"
    assert ans("skill", question="Have you tuned a model? Describe the data.", **box).status == "leave"
    assert ans("relatives", saved(relatives="No"), question="Do you have relatives here?", **box).value == "No"
    assert ans("relatives", saved(relatives="No"), question="Name of relative(s):", **box).value == "N/A"


def test_yes_in_the_words_of_the_form():
    assert ans("travel", saved(travel="Yes"), options=["Select One", "Yes, I do", "No, I don't"]).value == "Yes, I do"


def test_a_company_is_no_place():
    job = {**JOB, "location": "Pune, India"}
    asked = "Will you now or later require sponsorship for employment at Acme?"
    assert ans("sponsorship", question=asked, places=["Acme"], job=job).value == "No"
    assert ans("sponsorship", question="Will you require sponsorship to work in Atlantis?", places=["Atlantis"], job=job).status == "leave"


def test_the_years_asked_for_are_given_whatever_the_second_look_said():
    got = ans("years_skill", question="How many years of experience do you have with Terraform?", options=["None", "1+ years", "5+ years"], enough=False)
    assert got.value == "1+ years"


def test_a_fact_named_in_the_wrong_place_is_still_that_fact(monkeypatch):
    import src.llm.client as client

    reply = Labels(items=[{"n": 1, "asks": "words", "subject": "phone_type"}, {"n": 2, "asks": "words", "subject": "Rust"}])
    monkeypatch.setattr(client, "complete", lambda *a, **k: reply)
    assert [x.fact for x in reading.read([("Phone type", "text", []), ("Rust?", "text", [])])] == ["phone_type", "other"]


def test_all_the_years_offered_are_too_many():
    assert ans("years_skill", question="How many years of SQL?", options=["3 to 4 years", "4 to 5 years", "5+ years"], asks="amount").value == "3 to 4 years"


def test_a_language_never_named_is_never_claimed():
    facts = saved(languages="English", english="Fluent")
    offered = ["Spanish: professional / native fluency", "Portuguese: professional / native fluency"]
    assert ans("languages", facts, question="Which languages do you speak at a professional level?", options=offered, box="checkbox_group", asks="which").status == "leave"


def test_one_thing_is_ticked_once():
    got = ans("notice_days", question="Your notice period?", options=["Immediate", "15 to 30 days", "60 days"], box="checkbox_group", asks="amount")
    assert got.value == ["15 to 30 days"]
