"""A saved day in a box that asks for the month and the year only (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401


@pytest.mark.parametrize("picker", [True, False])
@pytest.mark.parametrize("shape, held", [("MM/YYYY", "08/2021"), ("YYYY-MM", "2021-08"), ("MM/DD/YYYY", "08/01/2021")])
def test_month_and_year(page, shape, held, picker):
    from src.atsapply.forms.fill import Form
    months = "".join(f"<div role=option tabindex=-1>{m}</div>" for m in "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())
    page.set_content(f"""<!doctype html><main><p><label>Start date <input id=s inputmode=tel placeholder="{shape}"></label></p><dialog id=d style="position:absolute"><button type=button aria-label="Previous Year">‹</button><b>2026</b><div role=listbox>{months}</div></dialog></main>
<script>const ok = v => new RegExp('^' + "{shape}".replace(/[MDY]/g, '\\\\d') + '$').test(v); s.onfocus = () => {{ if ({str(picker).lower()}) d.show(), s.focus(); }}; s.onblur = () => {{ d.close(); if (!ok(s.value)) s.value = ''; }}; onkeydown = e => {{ if (e.key === 'Escape') d.close(); }};</script>""")
    f = Form(page, lambda *a: "2021-08-01")
    r = f.one(f.p.boxes()[0])
    page.keyboard.press("Tab")
    assert page.input_value("#s") == held and r["filled"], r
    f.close()
