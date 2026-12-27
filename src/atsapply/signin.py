"""Signing in on a site the bot has no code for (#444): an email box, a password box, and a way to
make an account, whatever the site calls them.

The page is read the way the filler reads a form. Signing in is tried only where an account is known
to exist (``known``); otherwise the site's "Create account" is pressed and that form filled. A
password is sent once: a refusal is reported, never tried again, so no account gets locked.
A CAPTCHA is never answered. The password comes from the caller and is never logged.
"""
from __future__ import annotations

import re
import time

import structlog

from . import apply, filler

log = structlog.get_logger(__name__)

CREATE = re.compile(r"^\W*(create|make|set up|open)\b.{0,25}\b(account|profile)\b|^\W*(register|sign ?up|join now|new user|first[- ]time (applicant|user))\b"
                    r"|^\W*(don.?t|do not) have an account", re.I)
SEND_NEW = re.compile(r"^\W*((create|make)\b.{0,25}\b(account|profile)|register|sign ?up|submit|continue|next)\W*$", re.I)
SEND = re.compile(r"^\W*(log ?in|sign ?in|continue|next|submit)\W*$", re.I)
WRONG = re.compile(r"\b(incorrect|invalid|wrong|not recogni[sz]ed|does ?n.t match|do not match|no account|not found|failed)\b", re.I)
VERIFY = re.compile(r"verify your (email|account)|verification (email|link|code)|check your (email|inbox)|confirm your email|(activation|confirmation) (email|link)", re.I)
EXISTS = re.compile(r"already (exists|in use|registered|taken|have an account)", re.I)


#: The site's own refusal for want of a CAPTCHA, which it had not shown until then (Darwinbox, 2026-12-27).
_CHALLENGE = re.compile(r"\b(perform|complete|solve|verify|invalid|missing|fill)\b.{0,25}\bcaptcha\b|\bcaptcha\b.{0,30}\b(required|failed|invalid|missing)\b", re.I)


def _passwords(page) -> list:
    return [b for b in page.locator("input[type=password]").all() if b.is_visible()]


def _text(page) -> str:
    return page.evaluate("() => (document.body.innerText || '').slice(0, 6000)")


def _press(page, wording: re.Pattern, inside=None) -> bool:
    """The control with that wording; the one in the password's own form first."""
    found = [b for b in (inside or page).locator("button, a, [role=button], input[type=submit], input[type=button]").all()
             if b.is_visible() and wording.search((b.get_attribute("value") or b.inner_text() or b.get_attribute("aria-label") or "").strip())]
    if not found:
        # Drawn as plain words that answer a click (Darwinbox's "Sign Up"): the smallest element that says it.
        words = (inside or page).locator("span, p, div, b, strong, label").all()
        found = [w for w in words if w.is_visible() and w.evaluate("e => !e.children.length && getComputedStyle(e).cursor === 'pointer'")
                 and wording.search((w.inner_text() or "").strip())]
    if not found:
        return False
    try:
        found[0].click(timeout=5000, no_wait_after=True)
    except Exception:  # noqa: BLE001 - covered by a banner: pressed from inside the page
        found[0].evaluate("e => e.click()")
    return True


def _settle(page) -> None:
    page.wait_for_timeout(1500)
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:  # noqa: BLE001 - busy pages never go idle
        pass


def _form_of(page, box):
    form = box.locator("xpath=ancestor::form[1]")
    return form if form.count() else page


def sign_in(page, email: str, password: str, *, known: bool, answer, captcha, may_create: bool, upload=None) -> str:
    """"in"; "made" (a new account, signed in); "onward" (no account needed: the way for new applicants
    leads into the application itself, Deloitte 2026-12-27); "verify" (the site emailed something to confirm);
    "exists" (it says there is an account already); "refused"; "captcha"; "login" (no way in)."""
    if not (email and password):
        return "login"
    boxes = _passwords(page)
    if known and len(boxes) == 1:
        form = _form_of(page, boxes[0])
        name = form.locator("input[type=email], input[type=text], input:not([type])")
        name = next((n for n in name.all() if n.is_visible()), None)
        if name is None:
            return "login"
        name.fill(email)
        apply._type_secret(boxes[0], password)
        if captcha(page):
            return "captcha"
        if not _press(page, SEND, form):
            boxes[0].press("Enter", no_wait_after=True)
        _settle(page)
        if VERIFY.search(_text(page)):
            return "verify"
        if not _passwords(page):
            return "in"
        return "captcha" if _CHALLENGE.search(_text(page)) else "refused"
    if not may_create:
        return "login"
    if len(boxes) < 2:
        before = page.url
        if not _press(page, CREATE):
            return "login"
        _settle(page)
        boxes = _passwords(page)
        if not boxes and page.url.split("?")[0] != before.split("?")[0] and not re.search(r"log-?in|sign-?in", page.url, re.I):
            return "onward"
    if not boxes:
        return "login"
    # The rest of the form (name, country, agreements) is filled like any other. A password box is
    # left alone there: its question never goes out to be answered.
    def ours(question, kind, options, box):
        if kind == "password" or box.get("type") == "password" or re.search(r"pass ?(word|code)|\bpin\b", question, re.I):
            return None
        if re.search(r"e-?mail|user ?name", question, re.I) and not options and kind != "checkbox":
            return email
        return answer(question, kind, options, box)

    filler.fill_page(page, ours, upload)
    for box in _passwords(page):
        apply._type_secret(box, password)
    if captcha(page):
        return "captcha"
    before = page.url
    if not _press(page, SEND_NEW, _form_of(page, _passwords(page)[0])):
        return "login"
    _settle(page)
    said = _text(page)
    if EXISTS.search(said):
        return "exists"
    if VERIFY.search(said):
        return "verify"
    if _passwords(page):
        log.info("signin_not_made", moved=page.url != before, wrong=bool(WRONG.search(said)))
        return "captcha" if _CHALLENGE.search(said) else "refused"
    return "made"
