"""The universal filler on real dropdown and calendar libraries (#444): each answer goes in and is read back."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "widgets"))
import libs  # noqa: E402

from src.atsapply import filler  # noqa: E402

pytest.importorskip("playwright.sync_api")
CASES = [(n, "Total years of experience", "5 years") for n in libs.LISTS] + [(n, "Earliest start date", "2027-02-05") for n in [*libs.DATES, *libs.NEW_DATES]]


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    from tests.e2e.harness import chromium_executable

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chromium_executable())
        yield b
        b.close()


def _open(browser, html):
    page = browser.new_page()
    page.set_default_timeout(4000)
    page.set_content("<!doctype html><body>" + html, wait_until="load", timeout=25000)
    end = time.monotonic() + 10
    while time.monotonic() < end and not filler.read(page):
        time.sleep(0.25)
    time.sleep(0.5)
    return page


@pytest.mark.parametrize("name,question,answer", CASES, ids=[c[0] for c in CASES])
def test_widget_takes_the_answer(browser, name, question, answer):
    page = _open(browser, {**libs.LISTS, **libs.DATES, **libs.NEW_DATES}[name].replace("QQ", question))
    boxes = [b for b in filler.read(page) if question in b["question"] or question in b.get("section", "")]
    assert len(boxes) == 1
    assert filler.fill(page, boxes[0], answer)
    page.close()


def test_an_answer_the_list_does_not_have_leaves_nothing(browser):
    page = _open(browser, libs.LISTS["own divs, no roles"].replace("QQ", "Total years of experience"))
    box = filler.read(page)[0]
    assert not filler.fill(page, box, "7 years")
    assert not any(o in page.locator("#b").inner_text() for o in libs.OPT)
    page.close()


@pytest.mark.parametrize("name", list(libs.CHOICES))
def test_choice_takes_the_answer(browser, name):
    """What the page itself holds afterwards, not only what the filler says."""
    html, answer, held = libs.CHOICES[name]
    page = _open(browser, html.replace("QQ", "Which of these apply to you?"))
    boxes = [b for b in filler.read(page) if "Which of these" in b["question"] or "Which of these" in b.get("section", "")]
    assert len(boxes) == 1
    assert filler.fill(page, boxes[0], answer)
    assert sorted(x.strip() for x in page.evaluate("() => " + held)) == sorted([answer] if isinstance(answer, str) else answer)
    page.close()
