"""Workday's Next pressed again where the first press only closed a list (Intel, 2026-12-24)."""
import pytest

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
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
