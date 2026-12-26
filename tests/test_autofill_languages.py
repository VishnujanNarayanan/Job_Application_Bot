"""A Languages section's one-word boxes (Genpact's Workday, 2026-12-24)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

LANGUAGES = ["Select One", "Afrikaans", "Dutch", "English", "Estonian", "Gujarati"]
CEFR = ["Select One", "Advanced - C1", "Beginner - A1", "Elementary - A2", "Intermediate - B1", "Proficient - C2",
        "Upper Intermediate - B2"]
ANSWERS = [
    {"key": "languages", "asks": ["languages", "languages known"], "answer": "English, Hindi",
     "choose": ["English", "Hindi"], "source": "answers:languages", "trusted": True},
    {"key": "english", "asks": ["english proficiency", "english level"], "answer": "Fluent",
     "choose": ["Fluent", "Professional", "Advanced", "Proficient"], "source": "answers:english", "trusted": True},
    # What the AI saved for the bare word, taken from the years of experience.
    {"key": None, "asks": ["OVERALL"], "answer": "Intermediate - B1", "options": CEFR, "source": "learned:l1",
     "trusted": True, "asked": True},
]


def _pick(label: str, options: list[str], ftype: str = "combobox"):
    f = {"ref": "r", "label": label, "context": label, "type": ftype, "options": options, "required": True}
    return match_form([f], Facts(answers=[dict(a) for a in ANSWERS]), {"company": "Genpact"}, site="workday/genpact",
                      auto=True)[0]


def test_language_list_takes_english() -> None:
    d = _pick("Language", LANGUAGES)
    assert (d["action"], d["value"]) == ("fill", "English"), d


@pytest.mark.parametrize("label", ["OVERALL", "Overall*", "Speaking", "Reading", "Comprehension", "Proficiency"])
def test_language_levels_take_the_operators_english_level(label) -> None:
    d = _pick(label, CEFR)
    assert (d["action"], d["value"]) == ("fill", "Advanced - C1"), d


def test_other_overall_and_level_boxes_are_left_alone() -> None:
    from src.autofill.matcher import _language_question as q

    for label, options in [("Overall", ["1", "2", "3"]), ("Overall experience", CEFR), ("Language", ["Java", "Python"]),
                           ("Proficiency", ["Beginner", "Intermediate", "Advanced"]), ("Python proficiency", CEFR)]:
        f = {"label": label, "type": "combobox", "options": options}
        assert q(f) is f, label
    text = {"label": "Language", "type": "text", "options": []}
    assert q(text) is text


def test_the_level_is_the_saved_english_not_a_skill_rating() -> None:
    """Bank of America's "Written and Spoken" got "Intermediate", and "fluent" stayed unticked (2026-12-25)."""
    from src.autofill.facts import Facts
    from src.autofill.matcher import match_form

    saved = {"key": "english", "asks": ["english proficiency"], "answer": "Fluent", "choose": ["Fluent", "Advanced"],
             "source": "answers:english", "trusted": True}

    def pick(label, options, kind="combobox", answers=(saved,)):
        f = {"ref": "q", "label": label, "type": kind, "options": options, "required": True}
        return match_form([f], Facts(values={}, answers=list(answers)), {}, auto=True)[0].get("value")
    for label in ("Written and Spoken", "Speaking", "Reading/Writing", "Comprehension"):
        assert pick(label, ["Beginner", "Intermediate", "Advanced"]) == "Advanced", label
        assert pick(label, ["Basic", "Intermediate", "Fluent"]) == "Fluent", label
        assert pick(label, ["Basic", "Intermediate", "Expert"]) == "Expert", label
        assert pick(label, ["1 - Beginner", "2 - Intermediate", "3 - Advanced", "4 - Native"]) == "3 - Advanced", label
    assert pick("I am fluent in this language.", [], "checkbox") is True
    assert pick("I am fluent in this language.", [], "checkbox", ()) is None
