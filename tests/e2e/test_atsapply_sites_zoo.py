"""The ATS bot on more site shapes (#290): Lever's key-by-key location box."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

import structlog  # noqa: E402

from src.atsapply import apply as ats  # noqa: E402
from tests.e2e.harness import ZOO  # noqa: E402
from tests.e2e.test_atsapply_zoo import board as _board  # noqa: E402,F401 - fixture reused below
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401

LEVER = "https://jobs.lever.co/exampleco/1111-2222/apply"


@pytest.fixture
def lever(board):  # noqa: F811
    html = (ZOO / "lever.html").read_text()
    board.route("https://jobs.lever.co/**", lambda r, q: r.fulfill(status=200, content_type="text/html", body=html))
    return board


board = _board


def test_lever_location_typed_key_by_key_and_the_right_place_picked(lever) -> None:
    page = lever.new_page()
    job = {"job_id": "lever-exampleco-1111-2222", "site": "ats:lever", "url": LEVER, "apply_url": LEVER,
           "role": "Data Engineer", "company": "Example Co"}
    out = ats.apply(page, job, dry_run=False, log=structlog.get_logger())
    assert out.status == "applied", out
    sent = page.evaluate("() => window.__submitted")
    assert sent["location"] == "Pune, Maharashtra, IND"   # not "Pune, Ontario, CAN", listed first
    assert page.evaluate("() => window.__undone")         # its first pick was undone by the site, and picked again
    assert sent["resume"].endswith(".pdf")
    assert page.evaluate("() => window.__cookies") == "declined"   # the banner went first; declined, not accepted
    assert sent["heard"] == "Company website"   # the question beside the box, not its "Type your response"


RIPPLING = "https://ats.rippling.com/exampleco/jobs/1111-2222/apply?step=application"


def test_rippling_resume_goes_once_and_the_texting_opt_in_is_declined(board) -> None:  # noqa: F811
    """#328: Rippling empties its file input once it has read the resume; every later scan sent the
    resume again (~40 uploads and parses a form), and "Apply" stayed greyed ("no Submit button
    found" on every Rippling job). Its texting opt-in must be answered too: the refusal."""
    html = (ZOO / "rippling.html").read_text()
    board.route("https://ats.rippling.com/**", lambda r, q: r.fulfill(status=200, content_type="text/html", body=html))
    page = board.new_page()
    job = {"job_id": "rippling-exampleco-1111-2222", "site": "ats:rippling", "url": RIPPLING, "apply_url": RIPPLING,
           "role": "Data Engineer", "company": "Example Co"}
    out = ats.apply(page, job, dry_run=False, log=structlog.get_logger())
    assert page.evaluate("() => window.__uploads") == 1
    assert out.status == "applied", out
    assert "No - I do not consent to receiving text messages" in out.review_text   # declined, not left empty
