"""Both bots with ``read_questions`` on (#443): a new question asked once, for a fact, that answers every other wording.

Made-up facts; the AI and Telegram are faked."""

import json

import pytest

from src.autoapply import drafts, questions, reader
from src.autofill import facts, learn, reading
from src.autofill.facts import Facts
from src.autofill.reading import Label

JOB = {"job_id": "linkedin-li-1", "company": "Acme", "role": "Data Engineer", "location": "Pune, India"}
OTHER = {**JOB, "job_id": "linkedin-li-2", "company": "Globex"}
SAYS = "has shipped a chess engine"
FIRST, SECOND = "Have you shipped a chess engine?", "Is it true that you never shipped a chess engine?"


@pytest.fixture
def bot(monkeypatch, tmp_path):
    sent, drafted = [], {}
    monkeypatch.setattr(questions, "STORE", tmp_path / "questions.json")
    monkeypatch.setattr(reader, "JOB_ANSWERS", tmp_path / "job_answers.json")
    monkeypatch.setattr(reading, "OWN", tmp_path / "own_facts.yaml")
    monkeypatch.setattr(reader, "on", lambda: True)
    monkeypatch.setattr(questions, "auto_answer_on", lambda: True)
    monkeypatch.setattr(questions, "not_reusable", lambda q, answer: None)
    monkeypatch.setattr(facts, "load_facts", lambda: Facts(values={"country": "India"}, answers=[]))
    monkeypatch.setattr(learn, "record_submission", lambda *a, **k: None)
    monkeypatch.setattr(learn, "load_learned", lambda *a: [])
    monkeypatch.setattr(questions, "_token", lambda: "t")
    monkeypatch.setattr(questions, "_chat", lambda: "42")

    def call(method, **payload):
        sent.append(payload.get("text") or "")
        return {"message_id": len(sent)}

    monkeypatch.setattr(questions, "_call", call)

    def label_of(question, kind, options):
        same = dict(asks="yes_no", if_true="no" if question == SECOND else "yes", if_false="yes" if question == SECOND else "no",
                    opposite=question == SECOND, yes_options=[1], no_options=[2])
        name = next(iter(reading.own_facts()), None)
        return Label(fact=name, **same) if name else Label(fact="other", statement=SAYS, **same)

    monkeypatch.setattr(reading, "label_of", label_of)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": drafted[q["question"]]} if q["question"] in drafted else None)
    return sent, drafted


def ask(question):
    return {"question": question, "type": "radio", "options": ["Yes", "No"], "answer": None}


def reply(answer):
    with questions._locked():
        state = questions.load()
        questions._keep(state["questions"][-1], answer)
        questions.save(state)


def test_the_job_goes_on_the_operator_is_asked_once_and_the_fact_answers_the_opposite_wording(bot):
    sent, drafted = bot
    drafted.update({FIRST: "No", SECOND: "Yes"})
    assert reader.handle([ask(FIRST)], JOB) == []
    assert reader.job_answers(JOB["job_id"]) == [{"question": FIRST, "value": "No", "fact": "has_shipped_a_chess_engine"}]
    assert len(sent) == 1 and SAYS in sent[0] and "goes on" in sent[0]
    assert reader.handle([ask(SECOND)], OTHER) == [] and len(sent) == 1   # another wording, not asked again
    reply("Yes")
    assert reading.own_facts() == {"has_shipped_a_chess_engine": {"kind": "yes", "says": SAYS, "value": True}}
    drafted.clear()                                                       # from here on the fact answers, no AI
    assert reader.solve(ask(SECOND), OTHER)["answer"] == "No"
    assert reader.solve(ask(FIRST), JOB)["answer"] == "Yes"


def test_asked_the_opposite_way_the_reply_is_turned_round(bot):
    bot[1][SECOND] = "Yes"
    reader.handle([ask(SECOND)], JOB)
    reply("No")
    assert reading.own_facts()["has_shipped_a_chess_engine"]["value"] is True


def test_what_the_ai_must_not_make_up_holds_the_job(bot):
    sent, drafted = bot
    left = reader.handle([ask(FIRST)], JOB)
    ids = questions.ask(left, JOB)
    assert questions.unanswered(ids) == ids and "waits" in sent[0]
    again = questions.ask(reader.handle([ask(SECOND)], OTHER), OTHER)     # waits for the same reply
    assert again == ids and len(sent) == 1
    reply("Yes")
    assert questions.unanswered(ids) == []


def test_a_job_that_must_wait_waits_for_a_question_another_job_did_not_wait_for(bot):
    bot[1][FIRST] = "No"
    reader.handle([ask(FIRST)], JOB)
    ids = questions.ask(reader.handle([ask(SECOND)], OTHER), OTHER)
    assert questions.unanswered(ids) == ids


def test_a_reply_that_says_neither_leaves_no_dead_fact(bot):
    bot[1][FIRST] = "No"
    reader.handle([ask(FIRST)], JOB)
    reply("ask me later")
    assert reading.own_facts() == {}


def test_off_or_an_essay_or_no_ai_is_as_before(bot, monkeypatch):
    essay = {"question": "Tell us about a project you are proud of and why it mattered.", "type": "textarea"}
    assert reader.solve(essay, JOB) is None
    monkeypatch.setattr(reading, "label_of", lambda *a: 1 / 0)
    assert reader.handle([ask(FIRST)], JOB) == [ask(FIRST)]
    monkeypatch.setattr(reader, "on", lambda: False)
    assert reader.solve(ask(FIRST), JOB) is None


def test_a_jobs_own_answers_fill_only_the_boxes_nothing_else_answers(bot):
    reader.keep_for_job("a", FIRST, "No")
    page = {"url": "x/autofill/match", "data": json.dumps({"fields": [
        {"ref": "1", "label": FIRST, "type": "radio", "options": ["Yes", "No"]}, {"ref": "2", "label": FIRST, "type": "checkbox"}]})}
    reply_ = {"text": json.dumps({"decisions": [{"ref": "1", "action": "unknown"}, {"ref": "2", "action": "unknown"}]})}
    got = json.loads(reader.fill_unknown(page, reply_, reader.job_answers("a"))["text"])["decisions"]
    assert got[0]["action"] == "fill" and got[0]["value"] == "No" and got[1]["action"] == "unknown"
    assert reader.job_answers("b") == []


def test_one_application_never_says_two_things(bot):
    sent, drafted = bot
    drafted.update({FIRST: "No", SECOND: "No"})                           # the AI would contradict itself
    assert reader.handle([ask(FIRST), ask(SECOND)], JOB) == []
    assert [a["value"] for a in reader.job_answers(JOB["job_id"])] == ["No", "Yes"] and len(sent) == 1
    assert reading.own_facts()["has_shipped_a_chess_engine"]["value"] is None   # taken for this job, not a fact


def test_the_operators_word_replaces_what_the_ai_had_said(bot, monkeypatch):
    bot[1][FIRST] = "No"
    reader.handle([ask(FIRST)], JOB)
    row = {"ask": FIRST, "type": "radio", "options": ["Yes", "No"]}
    learned = [{**row, "id": "l1", "answer": "No", "by": "llm"}, {**row, "id": "l2", "answer": "Yes", "by": "llm"},
               {**row, "id": "l3", "answer": "No", "by": None}]
    dropped = []
    monkeypatch.setattr(learn, "load_learned", lambda *a: learned)
    monkeypatch.setattr(learn, "drop_rows", lambda ids: dropped.append(ids) or len(ids))
    monkeypatch.setattr(reading, "kept_label", lambda q, o: reading.label_of(q, "radio", o))
    reply("Yes")
    assert reader.job_answers(JOB["job_id"]) == []                        # an application still open asks the fact again
    assert dropped == [{"l1"}]                                            # never the operator's own
