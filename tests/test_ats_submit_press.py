"""The press on Submit when the browser has stopped drawing (Pearson, 2026-12-27)."""

import pytest

from src.atsapply.apply import _drawn

STUCK = "ElementHandle.click: Timeout 15000ms exceeded.\nCall log:\n  - attempting click action\n    - waiting for element to be visible, enabled and stable"


class Page:
    front = 0

    def bring_to_front(self):
        self.front += 1


def _run(*fails):
    page, left, calls = Page(), list(fails), []

    def act():
        calls.append(1)
        if left:
            raise RuntimeError(left.pop(0))
    return page, act, calls


def test_a_button_never_still_is_pressed_once_the_page_is_brought_up():
    page, act, calls = _run(STUCK)
    _drawn(page, act)
    assert (page.front, len(calls)) == (1, 2)


@pytest.mark.parametrize("said", [
    STUCK + "\n    - element is visible, enabled and stable\n    - performing click action", "Target page has been closed"])
def test_a_press_that_may_have_begun_is_never_made_twice(said):
    page, act, calls = _run(said)
    with pytest.raises(RuntimeError):
        _drawn(page, act)
    assert (page.front, len(calls)) == (0, 1)
