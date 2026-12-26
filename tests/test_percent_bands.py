"""A percentage picks the band it falls in, never the bare "0%" next to it."""
import pytest

from src.autofill.matcher import pick_option

SAVED = ["1%", "0-5%", "0-10%", "Up to 10%", "0-25%", "Up to 25%", "Less than 25%", "10%", "25%"]


@pytest.mark.parametrize("options, want", [
    (["0%", "0-25%", "25-50%", "50-75%"], "0-25%"),
    (["No travel", "0% - 25%", "26%-50%"], "0% - 25%"),
    (["0", "1-25%", "26-50%"], "1-25%"),
    (["None", "Up to 25%", "Up to 50%"], "Up to 25%"),
    (["Less than 25%", "25% - 50%"], "Less than 25%"),
    (["0%", "10%", "25%", "50%"], "10%"),
    (["0%", "25%", "50%", "75%", "100%"], "25%"),
    (["0 - 25", "25 - 50"], "0 - 25"),
])
def test_one_percent(options, want):
    assert pick_option(options, SAVED) == want


def test_a_mark_is_not_rounded_up():
    assert pick_option(["60%", "70%", "80%"], ["73%"]) is None
    assert pick_option(["60-70%", "70-80%"], ["73%"]) == "70-80%"
    assert pick_option(["0", "15", "30"], ["15"]) == "15"
