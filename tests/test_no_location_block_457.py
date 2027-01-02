"""#457: no place in India is excluded, on any pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from src import ats_pipeline, tailor
from src.config import settings
from src.scraper import ats, filters

PLACES = ["Delhi", "New Delhi, Delhi, India", "Gurgaon", "Gurugram, Haryana, India", "Noida, Uttar Pradesh, India",
          "Greater Noida", "Ghaziabad", "Faridabad", "Delhi NCR", "Pune, Maharashtra, India"]
NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)


def test_the_shipped_config_excludes_no_place():
    config = Path(__file__).resolve().parents[1] / "config" / "config.yaml"
    assert yaml.safe_load(config.read_text())["filters"]["disallowed_regions"] == []


@pytest.mark.parametrize("place", PLACES)
def test_the_linkedin_and_naukri_pipeline_keeps_it(place):
    assert not filters.location_disallowed(place, list(settings.filters.disallowed_regions))


@pytest.mark.parametrize("place", PLACES)
def test_the_company_board_pipeline_keeps_it(place):
    posting = ats.Posting(ats="lever", board_id="acme", posting_id="1", title="Data Engineer", location=place,
                          remote=None, employment_type=None, level=None, description=None)
    assert ats_pipeline.classify(posting, ats_pipeline.rules_from(settings, now=NOW)) is None


@pytest.mark.parametrize("place", PLACES)
def test_a_tailored_job_is_not_marked_for_its_place(place):
    job = SimpleNamespace(jd_text="", site="linkedin", location=place, company="Acme", role="Data Engineer", applicants_count=None)
    parsed = SimpleNamespace(years_required=None, job_type=None)
    verdicts = {v.name: v.would_reject for v in tailor.filter_verdicts(None, job, parsed, NOW)}
    assert verdicts["location"] is False


def test_a_listed_place_is_still_excluded():
    """The list can be filled again without touching the code."""
    assert filters.location_disallowed("Gurugram, India", ["Gurugram"])


def test_the_board_reader_knows_every_city_the_resume_line_knows():
    """A posting that gives the town alone ("Ghaziabad") was dropped as a place abroad."""
    from src.endpoint import relocation

    unknown = [city for city in relocation.CITIES if not ats.in_india(city)]
    assert unknown == []
