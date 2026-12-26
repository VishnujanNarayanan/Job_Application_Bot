"""Workday's Next pressed again where the first press only closed a list (Intel, 2026-12-24)."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from src.config import settings  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

PAGE = """<ol><li data-automation-id=progressBarActiveStep>%s</li></ol>
<button data-automation-id=pageFooterNextButton %s>%s</button><script>
window.presses = 0; let open = true;
document.querySelector('button').onclick = () => { window.presses++;
  if (open) { open = false; return; }             // the first press only closes the open list
  document.querySelector('li').textContent = 'current step 5 of 5 Review'; };</script>"""
STEP = "current step 4 of 5 Voluntary Disclosures"


@pytest.fixture
def page(browser):  # noqa: F811
    p = browser.new_page()
    yield p
    p.close()


def test_a_lost_press_is_made_again(page) -> None:
    page.set_content(PAGE % (STEP, "", "Save and Continue"))
    page.click("button")
    assert not A._wd_moved(page, STEP)
    assert A._wd_press_again(page, STEP) and A._wd_moved(page, STEP)
    assert page.evaluate("window.presses") == 2


@pytest.mark.parametrize("now, attrs, words", [
    ("current step 5 of 5 Review", "", "Submit"),                  # the page moved on meanwhile
    ("current step 5 of 5 Review", "", "Save and Continue"),
    (STEP, "", "Submit"),
    (STEP, "disabled", "Save and Continue"),
    (STEP, "aria-disabled=true", "Save and Continue"),
])
def test_never_pressed_where_it_could_submit(page, now, attrs, words) -> None:
    page.set_content(PAGE % (now, attrs, words))
    assert not A._wd_press_again(page, STEP)
    assert not A._wd_press_again(page, now)
    assert page.evaluate("window.presses") == 0


ERRORS = """<div data-automation-id=errorHeading><ol><li><h4>Error - Page Error</h4>
<div>%s</div></li></ol></div>"""


def test_the_sites_own_error_list_is_read(page) -> None:
    page.set_content(PAGE % (STEP, "", "Save and Continue"))
    assert A.wd_errors(page) == []
    page.set_content(ERRORS % "You can't proceed with the job application because the job is no longer posted.")
    [said] = A.wd_errors(page)
    assert said.startswith("Site: Error - Page Error You can't proceed") and A.sites.CLOSED.search(said)
    page.set_content(ERRORS % "The field From is required and must have a value.")
    [said] = A.wd_errors(page)
    assert "From is required" in said and not A.sites.CLOSED.search(said)


SLOW_SAVE = """<div data-automation-id=applyFlowXPage><ol><li data-automation-id=progressBarActiveStep>%s</li></ol>
<div id=e></div><p>Resume/CV: RESUME_NAME</p></div><button data-automation-id=pageFooterNextButton>Save and Continue</button><script>
window.submitted = 0; const [b, li, e] = ['button', 'li', '#e'].map(s => document.querySelector(s));
b.onclick = () => { if (b.textContent === 'Submit') { window.submitted++; return; }
  e.innerHTML = '<div role=alert data-automation-id=errorMessage>Error: could not save, retrying</div>';
  setTimeout(() => { e.innerHTML = ''; li.textContent = 'current step 5 of 5 Review'; b.textContent = 'Submit'; }, 2500); };
</script>""".replace("RESUME_NAME", settings.resume_filename) % STEP


def test_a_practice_run_never_submits_when_the_page_moves_on_by_itself(board, monkeypatch) -> None:  # noqa: F811
    """An error shown for a moment, then Review: the second Next must not land on Submit."""
    board.route("https://acme.wd3.myworkdayjobs.com/**",
                lambda r, _: r.fulfill(status=200, content_type="text/html", body=SLOW_SAVE))
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    job = dict(_job("https://acme.wd3.myworkdayjobs.com/x/job/y_R1"), site="ats:workday", job_id="workday-x")
    p = board.new_page()
    out = A.apply(p, job, dry_run=True, log=structlog.get_logger())
    assert p.evaluate("window.submitted") == 0, out
    assert out.status == "dry_run", out


@pytest.mark.parametrize("looks, ends", [(3, "dry_run"), (99, "skipped")])
def test_a_box_filled_late_is_waited_for_but_not_for_ever(board, monkeypatch, looks, ends) -> None:  # noqa: F811
    """The Hartford, 2026-12-25: its list was still being read when the job was given up."""
    quick = SLOW_SAVE.replace("e.innerHTML = '<div role=alert", "e.title = '<div role=alert").replace("2500", "300")
    board.route("https://acme.wd3.myworkdayjobs.com/**",
                lambda r, _: r.fulfill(status=200, content_type="text/html", body=quick))
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    seen = []
    monkeypatch.setattr(A, "empty_required", lambda page: seen.append(1) or (["Source"] if len(seen) <= looks else []))
    monkeypatch.setattr(A, "wait_filled", lambda page, **k: None)
    job = dict(_job("https://acme.wd3.myworkdayjobs.com/x/job/y_R1"), site="ats:workday", job_id="workday-x")
    out = A.apply(board.new_page(), job, dry_run=True, log=structlog.get_logger())
    assert out.status == ends, out
    assert len(seen) <= A.WD_LOOKS + 8
