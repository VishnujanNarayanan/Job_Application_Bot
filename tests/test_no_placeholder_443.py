""""-None-" is what a list shows before anything is chosen: never an answer, and no guess stands before the profile (#443)."""

from src.autoapply import drafts
from src.autofill.facts import Facts
from src.autofill.learn import worth_keeping
from src.autofill.matcher import match_form, real_options

TITLES = ["-None-", "Mr.", "Mrs.", "Ms."]


def _facts(**row):
    saved = {"key": None, "asks": ["First Name"], "answer": "-None-", "source": "learned:l1", "options": TITLES, "trusted": False, "by": "llm", **row}
    return Facts(values={"first_name": "Asha"}, answers=[saved])


def _ask(facts, **field):
    return match_form([{"ref": "0", "label": "First name", "type": "text", "required": True, **field}], facts)[0].get("value")


def test_what_the_ai_once_said_never_stands_before_the_profile():
    assert _ask(_facts()) == "Asha"
    assert _ask(_facts(answer="Ash", by=None, asked=True)) == "Ash"  # the operator's own word does


def test_nothing_chosen_is_no_option():
    assert real_options(TITLES) == ["Mr.", "Mrs.", "Ms."]
    assert real_options(["None", "-- None --", "1"]) == ["None", "1"]
    assert _ask(_facts(), type="combobox", options=TITLES) != "-None-"


def test_the_ai_is_not_shown_it_and_it_is_not_kept(monkeypatch):
    seen = []
    monkeypatch.setattr(drafts, "_draft", lambda q, job: seen.append(q["options"]))
    drafts.draft({"question": "Salutation", "type": "combobox", "options": TITLES})
    assert seen == [["Mr.", "Mrs.", "Ms."]]
    assert not worth_keeping({"question": "Salutation", "type": "combobox", "value": "-None-", "options": TITLES})
    assert worth_keeping({"question": "Salutation", "type": "combobox", "value": "Ms.", "options": TITLES})


def test_a_phone_box_for_digits_gets_the_whole_number():
    facts = Facts(values={"phone": "90000 00000", "phone_full": "+91-90000-00000", "phone_country_code": "+91"}, answers=[])
    got = match_form([{"ref": "0", "label": "Your contact number", "type": "number"}], facts)[0]
    assert str(got["value"]) == "9000000000"


def test_a_bio_is_asked_for_in_words(monkeypatch):
    seen = []
    monkeypatch.setattr(drafts, "_draft", lambda q, job: seen.append((q["question"], drafts.kind(q))))
    drafts.draft({"question": "Bio *", "type": "textarea", "options": []})
    assert "professional bio" in seen[0][0] and seen[0][1] == "essay"
