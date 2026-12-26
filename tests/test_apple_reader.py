"""#361: Apple's own careers site, read from the data inside its pages."""
import json

import pytest

from src.scraper import ats
from src.scraper import ats_poller as poller
from tests.test_more_atses import _lane


def _page(part: str, data: dict) -> str:
    return f"<script>window.__staticRouterHydrationData = JSON.parse({json.dumps(json.dumps({'loaderData': {part: data}}))});</script>"


def _role(pid, city, **kw):
    return {"positionId": pid, "postingTitle": "Data Engineer", "transformedPostingTitle": "data-engineer",
            "postDateInGMT": "2026-12-24T10:04:27.403539506Z", "locations": [{"name": city, "countryName": "India"}], **kw}


def test_every_page_is_read_and_a_roles_places_are_joined():
    lane, http = _lane("apple", (200, _page("search", {"totalRecords": 3, "searchResults": [_role("1", "Bengaluru"), _role("1", "Chennai")]})),
                       (200, _page("search", {"totalRecords": 3, "searchResults": [
                           _role("2", "India", managedPipelineRole=True, postDateInGMT="2026-12-26T00:00:01Z")]})))
    res = poller.fetch_board(lane, poller.Board("apple", "jobs.apple.com"))
    assert res.error is None and res.complete and len(http.calls) == 2
    one, standing = res.postings
    assert one.location == "Bengaluru, India / Chennai, India" and ats.place(one) == "india"
    assert (one.posted_at.year, one.posted_at.day) == (2026, 12 * 2)
    assert one.url == "https://jobs.apple.com/en-in/details/1/data-engineer" == ats.detail_url(one)
    assert standing.location == "India" and standing.posted_at is None   # dated today every day


def test_the_whole_advert_is_read():
    p = ats.Posting(ats="apple", board_id="jobs.apple.com", posting_id="1", title="Data Engineer", location="Hyderabad, India", url="u")
    ats.parse_detail(p, _page("jobDetails", {"jobsData": {"jobSummary": "Say \"hello\".", "description": "Build pipelines.",
                                                          "minimumQualifications": "Python", "preferredQualifications": None}}))
    assert p.description == 'Say "hello".\n\n## Description\n\nBuild pipelines.\n\n## Minimum qualifications\n\nPython'


def test_a_changed_page_fails_loudly():
    lane, _ = _lane("apple", (200, "<html>new design</html>"))
    assert poller.fetch_board(lane, poller.Board("apple", "jobs.apple.com")).error
    with pytest.raises(ValueError):
        ats.parse_list("apple", "jobs.apple.com", "<html></html>")
