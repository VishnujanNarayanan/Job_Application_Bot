"""Signing in on a site never seen (#444): made-up pages, each worded its own way."""
import pytest
from playwright.sync_api import sync_playwright

from src.atsapply import apply, signin
from tests.e2e.harness import chromium_executable

EMAIL, SECRET = "someone@example.com", "Sample-Pass-1!"
LOGIN = """<h1>Application Process</h1><form id=l onsubmit="event.preventDefault();window.sent=(window.sent||0)+1;done(p.value==='Sample-Pass-1!'&&window.has)">
<label for=e>Email address</label><input id=e><label for=p>Password</label><input id=p type=password><button>%s</button></form><a href="#" onclick="event.preventDefault();make()">%s</a>
<script>window.has=%s;function done(ok){document.body.innerHTML=ok?'<h1>Your application</h1><label>City <input></label>':'<p role=alert>Incorrect email or password</p>'+document.body.innerHTML}
function make(){document.body.innerHTML=`<form id=c onsubmit="event.preventDefault();window.got=[...document.querySelectorAll('input')].map(i=>i.type==='checkbox'?i.checked:i.value);%s">
<label for=a>First name *</label><input id=a required><label for=b>Email *</label><input id=b type=email required><label for=x>Choose a password *</label><input id=x type=password required>
<label for=y>Repeat password *</label><input id=y type=password required><label><input id=t type=checkbox required> I agree to the terms</label><button>%s</button></form>`}</script>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=chromium_executable())
        yield b
        b.close()


def _go(browser, html, known=False, may_create=True):
    page, asked = browser.new_page(), []
    page.set_content(html)

    def answer(question, kind, options, box):
        asked.append(question)
        return "Asha" if "First" in question else True

    got = signin.sign_in(page, EMAIL, SECRET, known=known, answer=answer, captcha=apply.captcha, may_create=may_create)
    return page, got, asked


def test_a_known_account_signs_in(browser):
    page, got, _ = _go(browser, LOGIN % ("Login", "Create profile!", "true", "", "x"), known=True)
    assert got == "in"


def test_a_refused_password_is_sent_once(browser):
    page, got, _ = _go(browser, LOGIN % ("Sign in", "Register", "false", "", "x"), known=True)
    assert got == "refused" and page.evaluate("window.sent") == 1


@pytest.mark.parametrize("link,button", [("Create profile!", "Create profile"), ("Register now", "Register"), ("Don't have an account yet? Sign up", "Sign up")])
def test_an_account_is_made(browser, link, button):
    page, got, asked = _go(browser, LOGIN % ("Login", link, "false", "done(true)", button))
    assert got == "made"
    assert page.evaluate("window.got") == ["Asha", EMAIL, SECRET, SECRET, True]
    assert not [q for q in asked if "assword" in q]  # never sent out to be answered


@pytest.mark.parametrize("said,want", [("Check your email to finish", "verify"), ("An account already exists for this address", "exists")])
def test_what_the_site_says_is_told(browser, said, want):
    end = f"document.body.innerHTML='<p>{said}</p>'".replace("'", "&#39;")
    assert _go(browser, LOGIN % ("Login", "Register", "false", end, "Register"))[1] == want


def test_no_account_is_made_without_leave(browser):
    page, got, _ = _go(browser, LOGIN % ("Login", "Register", "false", "done(true)", "Register"), may_create=False)
    assert got == "login" and page.evaluate("window.got") is None


def test_a_captcha_is_left_alone(browser):
    html = (LOGIN % ("Login", "Register", "false", "done(true)", "Register")).replace("<button>Register", "<input name=captcha><button>Register")
    page, got, _ = _go(browser, html)
    assert got == "captcha" and page.evaluate("window.got") is None


def test_sign_up_drawn_as_plain_words(browser):
    html = (LOGIN % ("Sign In", "x", "false", "done(true)", "Sign Up")).replace("""<a href="#" onclick="event.preventDefault();make()">x</a>""",
        "<p>Don't have any account? <span style='cursor:pointer' onclick='make()'>Sign Up</span></p>")
    assert _go(browser, html)[1] == "made"
