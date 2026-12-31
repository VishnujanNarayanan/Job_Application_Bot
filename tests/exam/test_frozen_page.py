"""A page whose own code never ends does not hold the filler for ever (#444)."""
import time

import pytest

from src.atsapply.forms import page as looking
from tests.exam.test_seen import browser_, page  # noqa: F401
from tests.exam.test_unit_beside import fill


@pytest.mark.parametrize("when", ["onfocus", "oninput"])
def test_a_frozen_page_is_given_up(page, monkeypatch, when):
    monkeypatch.setattr(looking, "PATIENCE", 3, raising=False)
    began = time.time()
    with pytest.raises(looking.Frozen):
        fill(page, f"<p><label for=a>City</label><input id=a {when}='const t = Date.now(); while (Date.now() - t < 25000);'></p>", {"City": "Pune"})
    assert time.time() - began < 20


def test_a_pause_that_is_never_answered_is_given_up(page, monkeypatch):
    """The line to the browser itself is stuck: not even a pause ends."""
    import asyncio
    monkeypatch.setattr(looking, "PATIENCE", 2, raising=False)
    p = looking.Page(page)
    p.nap(30)
    assert "_sync" not in vars(page)

    async def never(ms):
        await asyncio.sleep(12)
    monkeypatch.setattr(page._impl_obj, "wait_for_timeout", never)
    began = time.time()
    with pytest.raises(looking.Frozen):
        p.nap(30)
    assert time.time() - began < 6


def test_a_part_of_the_page_that_never_says_where_it_stands_is_left_out(page, monkeypatch):
    """Asked for its place with no limit of time, one stuck frame would stop the whole run."""
    import asyncio
    monkeypatch.setattr(looking, "ASIDE_PATIENCE", 1, raising=False)
    page.set_content("<!doctype html><iframe srcdoc='<p>Stuck</p>' width=300 height=200></iframe><form><p><label>City <input></label></p></form>")
    page.wait_for_timeout(200)
    e = page.frames[1].frame_element()

    async def never(*a, **k):
        await asyncio.sleep(9)
    monkeypatch.setattr(e._impl_obj, "bounding_box", never)
    monkeypatch.setattr(type(e._impl_obj), "bounding_box", never)
    p, began = looking.Page(page), time.time()
    assert [b["question"] for b in p.boxes()] == ["City"] and [b["question"] for b in p.boxes()] == ["City"]
    assert time.time() - began < 6
