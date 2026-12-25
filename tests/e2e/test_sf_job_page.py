"""SuccessFactors job pages (#329): each career-site layout's Apply leads to the application.
Swiss Re's "Apply now »" link and EY's menu were not recognised: "no application form found",
three tries a job, on jobs that were open (2026-12-21 to 24)."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as ats  # noqa: E402
from src.atsapply import sites  # noqa: E402
from tests.e2e.harness import ZOO  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

SITE = "https://careers.example.com"
SIGN_IN = ("<title>Career Opportunities: Sign In</title><h2>Career Opportunities: Sign In</h2>"
           "<input name=username id=username><input type=password name=password id=password><button>Sign In</button>")


@pytest.mark.parametrize("job_page", ["sf_job_link.html", "sf_job_menu.html"])
def test_apply_on_the_job_page_reaches_the_sign_in(browser, monkeypatch, job_page):  # noqa: F811
    monkeypatch.setattr(ats, "sf_password", lambda url: "")  # no account: it stops at the sign-in
    context = browser.new_context()
    pages = {"/job/x/1/": (ZOO / job_page).read_text(), "/signin": SIGN_IN}

    def serve(route, request):
        path = request.url.removeprefix(SITE).split("?")[0]
        # Any other address, the Apply link's own included, is the careers home page.
        route.fulfill(status=200, content_type="text/html; charset=utf-8", body=pages.get(path, "<h1>Careers home</h1>"))

    context.route("**/*", serve)
    page = context.new_page()
    try:
        assert ats._open_form(page, sites.SITES["successfactors"], f"{SITE}/job/x/1/") == "login"
        assert page.url == f"{SITE}/signin"
    finally:
        context.close()


def test_a_position_not_posted_any_longer_is_closed():
    assert sites.CLOSED.search("Sorry, this position is not posted any longer.")
    assert not sites.CLOSED.search("Salary ranges are not posted. Any longer notice period is discussed.")
