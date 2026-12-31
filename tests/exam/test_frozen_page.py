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
