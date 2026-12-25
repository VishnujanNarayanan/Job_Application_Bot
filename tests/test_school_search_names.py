"""A school list is searched by the school's other names too (Accenture's Workday, 2026-12-18)."""
from src.autofill.facts import load_facts
from src.autofill.matcher import match_form, school_answer


def test_school_names_go_plain_short_full_then_other() -> None:
    a = school_answer("University of Petroleum and Energy Studies (UPES), Dehradun")
    assert a.choose[:3] == ["University of Petroleum and Energy Studies", "UPES",
                            "University of Petroleum and Energy Studies (UPES), Dehradun"]
    assert "University of Petroleum & Energy Studies" in a.choose  # Cisco's list may write "&" (2026-12-25)
    assert "Other" in a.choose


def test_an_education_entry_school_box_gets_every_name() -> None:
    import pytest

    facts = load_facts()
    if not (facts.values or {}).get("university"):
        pytest.skip("no profile here (CI)")
    # As Accenture's page sends it: a search box inside "Education 1".
    f = {"ref": "f7", "label": "School or University *", "context": "Minimized", "type": "prompt", "options": [],
         "placeholder": "Search", "group": "Education 1", "field_id": "formField-school", "id": "education-11--school",
         "automation_id": "searchBox", "required": True}
    d = match_form([f], facts, {"company": "Acme"}, auto=True)[0]
    assert d["action"] == "fill" and "UPES" in (d.get("alts") or []), d


def test_a_placeholder_option_does_not_make_two_questions_one() -> None:
    """JLL (2026-12-18): both lists "Select One / Yes / No"; the relatives question got the background
    check's Yes."""
    from src.autofill.matcher import question_score, SAME

    o = ["Select One", "Yes", "No"]
    assert question_score("Are you related to a current company employee?",
                          "Are you willing to submit background checks required by company or our clients?", o, o) < SAME
