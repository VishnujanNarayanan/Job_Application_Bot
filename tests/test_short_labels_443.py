"""A label of one word that only says which one, and not what, takes no other question's answer (#443)."""

import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import LIKELY, match_form, question_score
from src.autofill.settle import standing


def _facts():
    saved = [{"key": None, "asks": [ask], "answer": answer, "source": f"answers:{n}"} for n, (ask, answer) in enumerate(
        [("Do you have a preferred first name?", "No"), ("Last bonus", "0")])]
    return Facts(values={"first_name": "Asha", "last_name": "Rao", "country": "India"}, answers=saved)


def _ask(*labels):
    return [d.get("value") for d in match_form([{"ref": str(i), "label": x, "type": "text"} for i, x in enumerate(labels)], _facts())]


def test_first_and_last_side_by_side_are_the_name():
    assert _ask("First", "Last") == ["Asha", "Rao"]
    assert _ask("First", "Middle", "Last")[::2] == ["Asha", "Rao"]


@pytest.mark.parametrize("label", ["First", "Last", "Current", "Start", "Previous"])
def test_alone_it_takes_no_answer(label):
    assert _ask(label) == [None]


def test_a_word_that_says_what_is_asked_still_counts():
    assert question_score("Gender", "Gender identity") >= LIKELY > question_score("First", "Do you have a preferred first name?")


def test_each_visa_case_is_told_with_its_own_answer():
    said = " ".join(standing(_facts()))
    assert "no country is named: No." in said and "any other country, when the question names it: Yes." in said
