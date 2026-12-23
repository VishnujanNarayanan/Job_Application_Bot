"""A saved "Yes - ..." answer fits another wording of the same list (Nasuni, 2026-12-23)."""

from src.autofill.matcher import pick_option

A = ["Yes - I'm excited to work in Nasuni's New Hyderabad office",
     "Maybe - I would prefer only 1-2 days in the office",
     "No - I'm looking for a 100% remote role."]


def test_the_same_lead_word_picks_the_other_wording() -> None:
    saved = "Yes - I'm looking forward to working in Nasuni's new office in Hyderabad"
    assert pick_option(A, [saved]) == A[0]
    assert pick_option(A, ["Maybe - I'd like to learn more first"]) == A[1]


def test_no_lead_word_or_two_options_with_it_picks_nothing() -> None:
    assert pick_option(A, ["I'm looking forward to the new office"]) is None
    two = ["Yes - full time", "Yes - part time", "No - neither"]
    assert pick_option(two, ["Yes - whatever suits"]) is None
