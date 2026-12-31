"""No job is dropped for being senior, on any pipeline (operator, 2026-12-31)."""

import pytest

from src import ats_pipeline
from src.config import settings
from src.scraper import ats, filters


def test_the_live_settings_name_no_limit():
    assert settings.filters.get("years_ceiling") is None
    assert list(settings.filters.get("job_level_blocklist") or []) == []


@pytest.mark.parametrize("band", ["7-10 Yrs", "15+ Yrs", "12-20 Yrs", None])
def test_no_experience_band_is_too_high(band):
    assert not filters.experience_exceeds_ceiling(band, settings.filters.get("years_ceiling"))
    assert filters.experience_exceeds_ceiling("12-20 Yrs", 6)  # a number still works


@pytest.mark.parametrize("title, level", [("Principal Data Engineer", None), ("Director of Data Engineering", "Director"), ("Head of Data Platform", "Executive"),
                                          ("Senior Staff DevOps Engineer", "Mid-Senior level")])
@pytest.mark.parametrize("by_advert", [True, False])
def test_a_senior_posting_goes_on(title, level, by_advert):
    rules = ats_pipeline.rules_from(settings)
    if not by_advert:
        rules["min_core_skills"] = 0  # the title filters, as before #412
    p = ats.Posting(ats="greenhouse", board_id="acme", posting_id="1", title=title, location="Pune, India", level=level)
    assert ats_pipeline.classify(p, rules) is None
