"""An answer is worked out for the box it is for: a pick holds for its own list, a side note is not the question (#443)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

ROW = {"asked": True, "company_name": "Other Co", "key": None}


def ask(q, answers, options=(), values=None):
    return match_form([{"ref": "q", "label": q, "type": "select" if options else "text", "options": list(options), "required": True}], Facts(values=values or {}, answers=answers),
                      {"company": "Acme", "location": "Pune"}, site="x", auto=False)[0].get("value")


JOIN = {**ROW, "source": "learned:l1", "asks": ["When can you join us?"], "answer": "30 Days", "options": ["Immediate", "30 Days", "60 Days"]}
GENDER = {**ROW, "source": "learned:l2", "asks": ["Gender"], "answer": "Male", "options": ["Male", "Female"]}
CLOUD = {**ROW, "source": "learned:l3", "asks": ["Which best describes your cloud work?"], "answer": "Hands-on in AWS", "options": ["Hands-on in AWS", "None"]}


def test_the_nearest_figure_of_one_list_is_not_used_elsewhere():
    assert ask("When can you join us?", [JOIN]) is None
    assert ask("When can you join us?", [JOIN], ["Immediate", "15 Days", "30 Days"]) is None  # a nearer one may stand there
    assert ask("When can you join us?", [JOIN], ["Immediate", "30 Days", "60 Days"]) == "30 Days"


def test_words_hold_where_they_are_offered():
    assert ask("Gender", [GENDER], ["Female", "Male", "Prefer not to say"]) == "Male"
    assert ask("Gender", [GENDER], ["Man", "Woman"]) != "Male"
    assert ask("Which best describes your cloud work?", [CLOUD]) == "Hands-on in AWS"


DAY = {"source": "answers:last_working_day", "key": "last_working_day", "asks": ["last working day"], "answer": "Not serving notice"}
NOTICE = {"source": "answers:notice", "key": "notice", "asks": ["notice period"], "answer": "15 days"}


@pytest.mark.parametrize("q, said", [
    ("What is your official notice period? If you are serving notice, please mention official last working day.", "15 days"),
    ("What is your notice period? If you are currently serving notice, please mention your last working day. If you’re not employed, please mention that", "15 days"),
    ("If you are serving notice, what is your last working day?", "Not serving notice"),
    ("Last working day", "Not serving notice"),
    ("When does your notice end? Please give your last working day.", "Not serving notice"),
])
def test_a_side_note_is_not_the_question(q, said):
    assert ask(q, [NOTICE, DAY]) == said
