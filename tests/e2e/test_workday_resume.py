"""Workday's Resume/CV box: the tailored PDF goes in once, and a failed upload never passes
unnoticed (#353: the check on the first step saw no box, and the bot only logged a warning)."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from src.config import settings  # noqa: E402
from src.resume_fingerprint import fingerprint  # noqa: E402
from tests.e2e.harness import FAKE_PDF  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

PAGE = """<div role=group aria-labelledby="Resume/CV-section">
<input type=file data-automation-id=file-upload-input-ref><div id=list></div></div><script>
document.querySelector('input').onchange = (e) => { if (!%s) return;
  const d = document.createElement('div'); d.setAttribute('data-automation-id', 'file-upload-item');
  d.textContent = e.target.files[0].name + ' Successfully Uploaded!'; document.getElementById('list').append(d); };</script>"""


class _Reply:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return FAKE_PDF


@pytest.fixture
def page(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Reply())
    page = browser.new_page()
    yield page
    page.close()


def test_uploaded_once_and_fingerprinted(page) -> None:
    page.set_content(PAGE % "true")
    log = structlog.get_logger()
    assert A.wd_resume(page, "workday-x", log) == ("attached", fingerprint(FAKE_PDF))
    assert A.wd_resume(page, "workday-x", log)[0] == "unread"  # listed: no second copy
    assert page.locator("[data-automation-id=file-upload-item]").count() == 1
    assert settings.resume_filename in page.locator("#list").inner_text()


def test_a_step_without_the_box_says_nothing(page) -> None:
    page.set_content("<p>My Information</p>")
    assert A.wd_resume(page, "workday-x", structlog.get_logger()) is None


def test_an_upload_workday_never_lists_is_failed(page) -> None:
    page.set_content(PAGE % "false")
    assert A.wd_resume(page, "workday-x", structlog.get_logger())[0] == "failed"


def test_a_resume_that_cannot_be_built_is_failed(page, monkeypatch) -> None:
    def refuse(*a, **k):
        raise OSError("HTTP Error 500")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    page.set_content(PAGE % "true")
    assert A.wd_resume(page, "workday-x", structlog.get_logger())[0] == "failed"
