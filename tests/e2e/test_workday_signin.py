"""Workday sign-in as one loop over the page's states (2026-12-18: Crowe judged "login" on a page
still loading, LSEG's refused sign-in, Amgen's link timing out). A fake Workday login page plays
each case; the routine must reach the form and remember the way in."""
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright

from src.atsapply import apply as A
from tests.e2e.harness import chromium_executable

PAGE = """<!doctype html><body><div id=app></div><script>
const mode = new URLSearchParams(location.search).get('mode');
const app = document.getElementById('app');
const show = (html, wait) => setTimeout(() => { app.innerHTML = html; wire(); }, wait || 0);
const SIGNIN = '<input data-automation-id=email><input data-automation-id=password type=password>'
  + '<button data-automation-id=signInSubmitButton>Sign In</button><button data-automation-id=createAccountLink>Create Account</button>';
const CREATE = '<input data-automation-id=email><input data-automation-id=password type=password>'
  + '<input data-automation-id=verifyPassword type=password><input type=checkbox data-automation-id=createAccountCheckbox>'
  + '<button data-automation-id=createAccountSubmitButton>Create Account</button><button data-automation-id=signInLink>Sign In</button>';
const FORM = '<h2>My Information</h2><button data-automation-id=pageFooterNextButton>Save and Continue</button>';
window.events = [];
function wire() {
  const on = (id, f) => { const b = document.querySelector('[data-automation-id=' + id + ']'); if (b) b.onclick = f; };
  on('signInSubmitButton', () => { events.push('signin');
    if ((mode === 'refused' && !window.made) || mode === 'silent' || mode === 'wrong') show(SIGNIN + '<div data-automation-id=errorMessage>Wrong email or password</div>');
    else if (mode === 'fault') show(SIGNIN + '<div data-automation-id=errorMessage>Something went wrong</div>');
    else show('', 0), show(FORM, 4000); });            // blank while the form loads
  on('createAccountLink', () => { events.push('to-create'); show(CREATE, 500); });
  on('signInLink', () => { events.push('to-signin'); show(SIGNIN, 500); });
  on('createAccountSubmitButton', () => { events.push('create');
    if (mode === 'silent') show(SIGNIN, 300);
    else if (mode === 'verify') show(SIGNIN + '<div role=alert>An email has been sent to you. Please verify your account.</div>', 300);
    else if (mode === 'exists') show(CREATE + '<div>An account with this email already exists</div>', 300);
    else { window.made = true; show(FORM, 2000); } });
}
// The login page itself arrives late (Crowe: blank, then the page).
if (['exists', 'silent', 'verify'].includes(mode)) show(CREATE, 3000); else show(SIGNIN, 3000);
</script></body>"""


class _Log:  # prints each state seen (pytest -s)
    def info(self, *a, **k):
        print(k.get("state"), k.get("tries"))


@pytest.fixture()
def page(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "WD_ACCOUNTS", tmp_path / "accounts.json")
    monkeypatch.setattr(A, "wd_password", lambda: "pw-for-tests")
    import src.autofill.facts as F
    monkeypatch.setattr(F, "load_facts", lambda: SimpleNamespace(values={"email": "me@example.com"}))
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=chromium_executable())
        p = b.new_page()
        p.route("https://acme.wd3.myworkdayjobs.com/**", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        yield p
        b.close()


@pytest.mark.parametrize("mode,expected,how", [
    ("slow", ["signin"], "email"),                              # signs in, waits through the blank load
    ("refused", ["signin", "to-create", "create"], "email"),    # no account yet: one is made
    ("exists", ["create", "to-signin", "signin"], "email"),     # made before: signs in instead
])
def test_sign_in_reaches_the_form(page, mode, expected, how):
    page.goto(f"https://acme.wd3.myworkdayjobs.com/en-US/careers/login?mode={mode}")
    assert A.wd_sign_in(page, page.url, _Log()) == "form"
    assert page.evaluate("window.events") == expected
    assert json.loads(A.WD_ACCOUNTS.read_text()) == {"acme.wd3/careers": how}


def test_a_known_account_goes_straight_to_sign_in(page):
    A.WD_ACCOUNTS.write_text(json.dumps({"acme.wd3/careers": "email"}))
    page.goto("https://acme.wd3.myworkdayjobs.com/en-US/careers/login?mode=exists")
    assert A.wd_sign_in(page, page.url, _Log()) == "form"
    assert page.evaluate("window.events") == ["to-signin", "signin"]     # never tries to create again


def test_create_is_pressed_even_when_the_page_moves_under_it(page):
    """Citi 2026-12-24: a rule line drawn late pushes Sign In to where Create Account was."""
    page.goto("https://acme.wd3.myworkdayjobs.com/en-US/careers/login?mode=exists")
    page.set_content("""<div id=top></div>
      <input type=checkbox checked data-automation-id=createAccountCheckbox>
      <div style="position:relative;height:40px"><button aria-hidden=true data-automation-id=createAccountSubmitButton
        style="width:300px;height:40px">Create Account</button><div data-automation-id=click_filter role=button
        style="position:absolute;inset:0;width:300px"></div></div>
      <button data-automation-id=signInLink style="width:300px;height:40px">Sign In</button>
      <script>window.hit = [];
        document.querySelector('[data-automation-id=click_filter]').onclick = () => hit.push('create');
        document.querySelector('[data-automation-id=signInLink]').onclick = () => hit.push('signin-link');
        setTimeout(() => { document.getElementById('top').style.marginTop = '-40px'; }, 300);</script>""")
    A._wd_press_create(page, _Log())
    assert page.evaluate("window.hit") == ["create"]


def test_a_covered_create_button_is_pressed_itself(page):
    page.set_content("""<button data-automation-id=createAccountSubmitButton onclick="window.hit='create'"
        style="position:absolute;top:0;left:0;width:300px;height:40px">Create Account</button>
      <a data-automation-id=cookieBanner onclick="window.hit='banner'"
        style="position:absolute;top:0;left:0;width:300px;height:40px;z-index:9">cookies</a>""")
    A._wd_press_create(page, _Log())
    assert page.evaluate("window.hit") == "create"


def test_an_account_silently_not_made_is_tried_once(page):
    """Citi 2026-12-24: Create Account sent back to Sign In without a word, the sign-in refused."""
    page.goto("https://acme.wd3.myworkdayjobs.com/en-US/careers/login?mode=silent")
    assert A.wd_sign_in(page, page.url, _Log()) == "refused"
    assert page.evaluate("window.events") == ["create", "signin"]
    assert list(json.loads(A.WD_ACCOUNTS.read_text())) == [A.WD_REFUSED]  # no way in is known


def test_a_new_account_waiting_on_its_email_is_remembered(page):
    page.goto("https://acme.wd3.myworkdayjobs.com/en-US/careers/login?mode=verify")
    assert A.wd_sign_in(page, page.url, _Log()) == "verify"
    assert json.loads(A.WD_ACCOUNTS.read_text()) == {"acme.wd3/careers": "email"}


URL = "https://acme.wd3.myworkdayjobs.com/en-US/careers/login?mode="


def _known_account():
    A.WD_ACCOUNTS.write_text(json.dumps({"acme.wd3/careers": "email"}))


def test_a_refused_password_is_sent_once_and_never_again_at_that_company(page, monkeypatch):
    """Each further job signed in again: enough of them lock the account."""
    _known_account()
    page.goto(URL + "wrong")
    assert A.wd_sign_in(page, page.url, _Log()) == "refused"
    assert page.evaluate("window.events") == ["signin"]
    assert "pw-for-tests" not in A.WD_ACCOUNTS.read_text()
    page.goto(URL + "wrong")
    assert A.wd_sign_in(page, page.url, _Log()) == "refused" and page.evaluate("window.events") == []
    # Another job there, on another of its career sites: the site isn't even opened.
    page.goto("about:blank")
    job = {"job_id": "workday-x", "site": "ats:workday", "company": "Acme",
           "apply_url": "https://acme.wd3.myworkdayjobs.com/interns/job/Pune/Dev_R-2"}
    monkeypatch.setattr(A, "_shot", lambda *a: "")
    out = A.apply(page, job, dry_run=False, log=_Log())
    assert out.status == "login" and "acme.wd3" in out.detail and "refused" in out.detail and page.url == "about:blank"
    assert not A._wd_is_refused(A._wd_company("https://other.wd3.myworkdayjobs.com/careers/job/x_R-1"))


def test_another_password_or_a_reset_tries_again_and_success_forgets(page, monkeypatch):
    _known_account()
    A._wd_note_refused("acme.wd3", "pw-for-tests")
    kept = A.WD_ACCOUNTS.read_text()
    A._wd_clear_refused("acme.wd3")                       # the operator's reset: the entry deleted
    assert not A._wd_is_refused("acme.wd3")
    A.WD_ACCOUNTS.write_text(kept)
    assert A._wd_is_refused("acme.wd3")
    monkeypatch.setattr(A, "wd_password", lambda: "another-for-tests")
    page.goto(URL + "slow")
    assert A.wd_sign_in(page, page.url, _Log()) == "form"
    assert json.loads(A.WD_ACCOUNTS.read_text()) == {"acme.wd3/careers": "email"}


def test_a_passing_fault_is_not_remembered_as_a_refusal(page):
    _known_account()
    page.goto(URL + "fault")
    assert A.wd_sign_in(page, page.url, _Log()) == "login"
    assert A.WD_REFUSED not in json.loads(A.WD_ACCOUNTS.read_text())


def test_companies_on_workdays_shared_site_are_told_apart():
    site = "https://wd1.myworkdaysite.com/en-US/recruiting/%s/External/job/Pune/Dev_R-1"
    assert A._wd_company(site % "acme") == "wd1/acme" != A._wd_company(site % "other")
    assert A._wd_company("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x_R-1") == "acme.wd3"
