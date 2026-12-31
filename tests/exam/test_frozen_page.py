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
