"""Workday's own outage page is "down"; an advert that uses the same words is not (its job stayed
first in the queue, never counted as tried, and held every other Workday job)."""
import pytest

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

JOB = "https://acme.wd3.myworkdayjobs.com/en-US/careers/job/Pune/%s_R-1"
ADVERT = """<h2 data-automation-id=jobPostingHeader>Data Engineer</h2><a data-automation-id=adventureButton>Apply</a>
<div data-automation-id=jobPostingDescription>%s</div>"""


@pytest.fixture
def page(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    monkeypatch.setattr(A, "_wd_wait", lambda *a: True)
    monkeypatch.setattr(A, "wd_sign_in", lambda *a: "login")
    p = browser.new_page()
    yield p
    p.close()


def _enter(page, title: str, body: str, status: int = 200) -> str:
    page.route("https://acme.wd3.myworkdayjobs.com/**", lambda r: r.fulfill(status=status, content_type="text/html", body=body))
    return A._wd_enter(page, JOB % title)


@pytest.mark.parametrize("title, words", [
    ("Data-Engineer", "Visa sponsorship is currently unavailable for this role."),
    ("Data-Engineer", "You keep a service up when it is down for maintenance; the site is currently unavailable to visitors."),
    ("Maintenance-Engineer", "Plan the scheduled maintenance of our plant."),
])
def test_an_advert_is_never_an_outage(page, title, words) -> None:
    assert _enter(page, title, ADVERT % words) == "login"


@pytest.mark.parametrize("body, status", [
    ("We are experiencing a service interruption. Your service will be restored as quickly as possible.", 200),
    ("Workday is currently unavailable.", 200),
    ("Workday is down for scheduled maintenance.", 200),
    ("Bad gateway", 503),
])
def test_workdays_own_outage_page_is_down(page, body, status) -> None:
    assert _enter(page, "Data-Engineer", f"<p>{body}</p>", status) == "down"


def test_the_words_alone() -> None:
    assert not A.WD_DOWN.search("Visa sponsorship is currently unavailable for this role.")
    assert A.WD_DOWN_PAGE.search("https://community.workday.com/maintenance-page")
    assert not A.WD_DOWN_PAGE.search(JOB % "Maintenance")
