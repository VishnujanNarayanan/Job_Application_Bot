"""Workday's Resume/CV box: the tailored PDF goes in once, and a failed upload never passes
unnoticed (#353: the check on the first step saw no box, and the bot only logged a warning)."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from src.config import settings  # noqa: E402
from src.resume_fingerprint import fingerprint  # noqa: E402
from tests.e2e.harness import FAKE_PDF  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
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


NAMED = """<div role=group aria-labelledby="%s"><h4 id="%s">%s</h4>""" + PAGE.split(">", 1)[1]


@pytest.mark.parametrize("group, heading", [
    ("CV-section", "Upload your CV"), ("Attach-1", "Curriculum Vitae"), ("Docs", "R\u00e9sum\u00e9"),
    ("Resume/CV-section", "Resume/CV"), ("Documents-section", "CV and cover letter")])
def test_a_cv_box_is_the_resume_box(page, group, heading) -> None:
    page.set_content(NAMED % (group, group, heading, "true"))
    assert A.wd_resume(page, "workday-x", structlog.get_logger()) == ("attached", fingerprint(FAKE_PDF))


@pytest.mark.parametrize("heading", ["Cover letter or other documents", "Certificates", "Presume nothing", "CVE reports"])
def test_another_documents_box_never_gets_it(page, heading) -> None:
    page.set_content(NAMED % ("Other-section", "Other-section", heading, "true"))
    assert A.wd_resume(page, "workday-x", structlog.get_logger()) is None
    assert page.locator("[data-automation-id=file-upload-item]").count() == 0


def test_a_saved_file_whose_box_is_gone_is_still_seen(page) -> None:
    """One file allowed: Workday takes the box away once it is there."""
    page.set_content(f"""<div role=group aria-labelledby=CV-section><h4 id=CV-section>CV</h4>
      <div data-automation-id=file-upload-item>{settings.resume_filename} Successfully Uploaded!</div></div>""")
    assert A.wd_resume(page, "workday-x", structlog.get_logger())[0] == "unread"


FLOW = """<div data-automation-id=applyFlowXPage><li data-automation-id=progressBarActiveStep>step 1 My Information</li>
<div id=c>text</div></div><button data-automation-id=pageFooterNextButton>Save and Continue</button><script>
window.submitted = 0; let n = 1; const [b, li, c] = ['button', 'li', '#c'].map(s => document.querySelector(s));
b.onclick = () => { n++;
  if (n === 2) { li.textContent = 'step 2 My Experience'; c.innerHTML = %s;
    const f = c.querySelector('input'); if (f) f.onchange = () => { const d = document.createElement('div');
      d.setAttribute('data-automation-id', 'file-upload-item'); d.textContent = f.files[0].name + ' Successfully Uploaded!'; f.after(d); }; }
  else if (n === 3) { li.textContent = 'step 3 Review'; c.innerHTML = %s; b.textContent = 'Submit'; }
  else { window.submitted++; document.body.innerHTML = 'Application submitted'; } };</script>"""
BOX = "`<div role=group aria-labelledby=X><h4 id=X>%s</h4><input type=file data-automation-id=file-upload-input-ref></div>`"


@pytest.mark.parametrize("dry", [True, False])
@pytest.mark.parametrize("step, review, sent", [
    (BOX % "Upload your CV", "'review'", True),                               # a step held it
    ("'nothing'", f"'Resume/CV: {settings.resume_filename}'", True),          # a saved draft: Review names it
    ("'nothing'", "'Resume/CV: No Response'", False),
    (BOX % "Attachments", "'review'", False),                                 # a box it doesn't know
])
def test_nothing_is_sent_without_a_resume(board, monkeypatch, dry, step, review, sent) -> None:  # noqa: F811
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Reply())
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    board.route("https://acme.wd3.myworkdayjobs.com/**",
                lambda r, _: r.fulfill(status=200, content_type="text/html", body=FLOW % (step, review)))
    p = board.new_page()
    job = dict(_job("https://acme.wd3.myworkdayjobs.com/x/job/y_R1"), site="ats:workday", job_id="workday-x")
    out = A.apply(p, job, dry_run=dry, log=structlog.get_logger())
    if sent:
        assert out.status == ("dry_run" if dry else "applied") and out.resume, out
    else:
        assert out.status == "skipped" and "no resume is attached" in out.detail and not out.resume, out
    assert (p.evaluate("() => window.submitted") == 1) == (sent and not dry)
