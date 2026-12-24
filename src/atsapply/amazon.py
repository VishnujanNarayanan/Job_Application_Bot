"""Amazon (atoz.amazon, #290): the way in, the Resume step and moving between steps.

Every job uses one Amazon.jobs account. Its password sign-in always emails a code, which only the
operator can type; after that the sign-in is remembered and the application's own login needs just
the email address (seen 2026-12-24). So the password is pressed at most once in ``CODE_WAIT_H``: a
code is never asked for again and again, one per job.

The form is a list of steps in one page, each named by its heading (Resume, Basic details, ...,
Review & submit). The Resume step is done here; the userscript fills the rest, as on every site.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from src.config import settings

ROOT = Path(__file__).resolve().parents[2]
SIGNIN = ROOT / "data" / "atsapply" / "amazon_signin.json"
CODE_WAIT_H = 20
_JOB = re.compile(r"(?:amazon\.jobs/(?:[\w-]+/)?jobs/|atoz\.amazon(?:\.work)?/[\w/-]*?jobs/(?:job|applications)/)(\d+)", re.I)
CODE = re.compile(r"enter verification code|verify your email|sent a verification code", re.I)
PUBLIC_LOGIN = "[data-testid='jobseeker-card'] button"
APPLIED = re.compile(r"(you.ve|you have) already applied|already submitted (an|your) application|application (was |has been )?submitted", re.I)


def form_url(url: str) -> str:
    """The job's application form, from any address Amazon lists the job under."""
    m = _JOB.search(url or "")
    return f"https://atoz.amazon.work/en-us/jobs/applications/{m.group(1)}/apply" if m else url


def step_name(page) -> str:
    """The step shown now (its heading)."""
    try:
        return (page.locator("main h1").first.inner_text(timeout=2000) or "").strip()
    except Exception:  # noqa: BLE001 - between two steps
        return ""


def _code_asked() -> float:
    """Hours since a password sign-in last made Amazon email a code."""
    try:
        return (time.time() - float(json.loads(SIGNIN.read_text())["code_at"])) / 3600
    except (OSError, ValueError, KeyError, TypeError):
        return float("inf")


def _note_code() -> None:
    SIGNIN.parent.mkdir(parents=True, exist_ok=True)
    SIGNIN.write_text(json.dumps({"code_at": time.time()}))


def _body(page) -> str:
    try:
        return page.inner_text("body", timeout=3000)
    except Exception:  # noqa: BLE001 - the page is navigating
        return ""


def _seen(page, selector: str) -> bool:
    try:
        return page.locator(selector).first.is_visible()
    except Exception:  # noqa: BLE001
        return False


def enter(page, url: str, email: str, log, limit_s: float = 60) -> str:
    """Open the form at its Resume step, signing in on the way. "form", "code" (Amazon wants the
    code it emailed), "closed", "applied", "login" or "none"."""
    from src.atsapply import sites

    if CODE.search(_body(page)):
        return "code"  # still open for the operator to type it: left alone, no second email
    page.goto(form_url(url), wait_until="domcontentloaded", timeout=60000)
    end = time.monotonic() + limit_s
    emailed = pressed = public = False
    while time.monotonic() < end:
        time.sleep(0.7)
        text = _body(page)
        if CODE.search(text):
            return "code"
        if _seen(page, "nav[aria-label='Application progress']"):
            return "form" if _to_resume(page) else "none"
        if not public and _seen(page, PUBLIC_LOGIN):
            # An expired sign-in lands on the employees' login ("Enter your Amazon alias"); applicants
            # go in by the card below it (2026-12-24).
            page.locator(PUBLIC_LOGIN).first.click(timeout=8000, no_wait_after=True)
            public = True
            log.info("atsapply_amazon_public_login")
        elif _seen(page, "#login-email") and not emailed:
            page.fill("#login-email", email)
            page.press("#login-email", "Enter", no_wait_after=True)
            emailed = True
        elif _seen(page, "input[type=password]") and not pressed:
            password = os.environ.get("WORKDAY_PASSWORD", "")
            if not password:
                return "login"
            if _code_asked() < CODE_WAIT_H:
                return "code"  # one was emailed already and not used: no second email
            _note_code()
            page.fill("input[type=password]", password)
            page.press("input[type=password]", "Enter", no_wait_after=True)
            pressed = True
            log.info("atsapply_amazon_password")
        elif APPLIED.search(text):
            return "applied"
        elif sites.CLOSED.search(text):
            return "closed"
    return "login" if emailed or pressed or public or _seen(page, "#login-email") else "none"


def _to_resume(page) -> bool:
    """A saved draft can open at a later step: back to Resume, so this job's own file goes in."""
    for _ in range(20):
        name = step_name(page)
        if name == "Resume":
            return True
        if name:
            break
        time.sleep(0.5)
    page.locator("nav[aria-label='Application progress'] button").first.click(timeout=8000)
    return _wait(lambda: step_name(page) == "Resume", 15)


def _wait(test, limit_s: float) -> bool:
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.4)
    return bool(test())


def resume(page, job_id: str, log) -> tuple[str, str]:
    """This job's tailored PDF in the Resume step, over any file kept from before.
    ("attached", fingerprint), or ("failed", why)."""
    from src.atsapply.apply import _upload_resume

    # A saved file shows as its name, "Uploaded: <when>" and Replace; the upload box is back only
    # after Replace (a reopened draft, 2026-12-24).
    replace = page.get_by_role("button", name=re.compile(r"^\s*replace\s*$", re.I))
    _wait(lambda: replace.count() > 0 or page.locator("main input[type=file]").count() > 0, 10)
    replacing = replace.count() > 0
    if replacing:
        replace.first.click(timeout=8000)
    if not _wait(lambda: page.locator("main input[type=file]").count() > 0, 10):
        return "failed", "no upload box on Amazon's Resume step"
    if replace.count():  # else the old file's words would pass for the new one's
        return "failed", "Amazon kept the earlier resume"
    put = _upload_resume(page, job_id, selector="main input[type=file]")
    if not put:
        return "failed", "the upload to Amazon reported an error"
    if not _wait(lambda: replace.count() > 0 and settings.resume_filename in _body(page), 45):
        return "failed", "Amazon doesn't show the tailored resume after the upload"
    log.info("atsapply_amazon_resume", job_id=job_id, resume=put, replaced=replacing)
    return "attached", put


def go_on(page, before: str, limit_s: float = 30) -> bool:
    """After Continue: to the next step. Its offer to fill the profile from the resume is taken."""
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        yes = page.get_by_role("button", name=re.compile(r"^\s*yes, fill in my profile\s*$", re.I))
        try:
            if yes.count() and yes.first.is_visible():
                yes.first.click(timeout=5000)
        except Exception:  # noqa: BLE001 - gone already
            pass
        now = step_name(page)
        if now and now != before:
            settle(page)
            return True
        time.sleep(0.5)
    return False


def settle(page, limit_s: float = 25) -> None:
    """Basic details is greyed while Amazon reads the resume: until its boxes can be typed in."""
    _wait(lambda: not page.evaluate(
        "() => { const f = [...document.querySelectorAll('main input:not([type=hidden]), main button[aria-haspopup]')]"
        ".filter(e => e.offsetParent); return f.length > 0 && f.every(e => e.disabled); }"), limit_s)
