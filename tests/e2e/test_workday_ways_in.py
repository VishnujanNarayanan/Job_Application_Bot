"""Which way in is taken at a Workday company, and what is said when there is none (#444)."""
import json

import pytest

pytest.importorskip("playwright.sync_api")
from src.atsapply import apply as A
from tests.e2e.test_workday_signin import _Log, page  # noqa: F401

BUTTON = "<button data-automation-id={}>{}</button>"
DOOR = BUTTON.format("GoogleSignInButton", "Sign in with Google") + BUTTON.format("LinkedInSignInButton", "Sign in with LinkedIn") + "<p>OR</p>" + BUTTON.format("SignInWithEmailButton", "Sign in with email")
SIGNIN = "<input data-automation-id=email><input data-automation-id=password type=password>" + BUTTON.format("signInSubmitButton", "Sign In")
HTML = """<!doctype html><body><div id=app>{}</div><script>window.events = [];
document.addEventListener('click', e => {{ const i = e.target.dataset.automationId; if (!i || e.target.localName != "button") return; events.push(i);
  if (i == 'GoogleSignInButton') location.href = 'https://accounts.google.com/v3/signin/identifier';
  if (i == 'SignInWithEmailButton') setTimeout(() => {{ app.innerHTML = `{}`; }}, 300);
  if (i == 'signInSubmitButton') setTimeout(() => {{ app.innerHTML = `{}`; }}, 300); }});</script></body>"""
URL = "https://acme.wd3.myworkdayjobs.com/en-US/careers/login"
FORM = BUTTON.format("pageFooterNextButton", "Save and Continue")


def go(page, after, how=None):
    page.unroute("https://acme.wd3.myworkdayjobs.com/**")
    page.route("https://acme.wd3.myworkdayjobs.com/**", lambda r: r.fulfill(body=HTML.format(DOOR, SIGNIN, after), content_type="text/html"))
    page.route("https://accounts.google.com/**", lambda r: r.fulfill(body="<h1>Sign in</h1><input type=email>", content_type="text/html"))
    if how:
        A.WD_ACCOUNTS.write_text(json.dumps({"acme.wd3/careers": how}))
    page.goto(URL)
    return A.wd_sign_in(page, page.url, _Log())


@pytest.mark.parametrize("how", [None, "email"])
def test_the_email_way_is_taken_where_google_is_offered_too(page, how):
    assert go(page, FORM, how) == "form"
    assert page.evaluate("events") == ["SignInWithEmailButton", "signInSubmitButton"]


def test_a_job_applied_for_before_is_no_page_still_loading(page):
    assert go(page, "<h2>Data Engineer</h2><p>You've already applied for this job.</p>") == "applied"


def test_an_account_made_with_google_says_so_when_google_wants_a_sign_in(page):
    assert go(page, FORM, "google") == "google"
    assert "accounts.google.com" in page.url
