"""One box never uses up the time of the whole form (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><main><p><label for=c>City *</label></p><input id=c role=combobox aria-expanded=false aria-required=true autocomplete=off>
<div id=l role=listbox style="display:none">Loading...</div><p><label>First name * <input id=n required></label></p></main>
<script>c.oninput = c.onclick = () => { l.style.display = 'block'; c.setAttribute('aria-expanded', 'true'); };</script>"""


def test_a_list_that_never_comes_is_left_and_the_next_box_filled(page, monkeypatch):
    import time

    from src.atsapply.forms import fill
    monkeypatch.setattr(fill, "BOX_S", 2)
    page.set_content(FORM)
    f, t = fill.Form(page, lambda q, *a: "Pune" if q == "City" else "Asha"), time.time()
    rows = {r["question"]: r for r in f.page()}
    assert rows["City"]["why"] and not rows["City"]["filled"] and rows["First name"]["filled"]
    assert rows["City"].get("error") == "took too long" and time.time() - t < 45
    f.close()
