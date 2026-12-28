"""Options in months beside options in years: months are not read as years (FlexTrade, 2026-12-27)."""
import pytest

from src.autofill.matcher import _numeric_option


@pytest.mark.parametrize("options,years,want", [
    (["Less than 6 months", "Less than 1 year", "1-2 Years", "2+ years"], 2, "1-2 Years"),
    (["0-6 months", "6-12 months", "1-3 years", "3+ years"], 2, "1-3 years"),
    (["Under 3 months", "6 months - 1 year", "1 to 2 years", "Over 2 years"], 2, "1 to 2 years"),
    (["Less than 6 months", "6 months - 1 year", "1-2 years"], 0.75, "6 months - 1 year"),
])
def test_months_are_part_of_a_year(options, years, want):
    assert _numeric_option(options, years) == want
