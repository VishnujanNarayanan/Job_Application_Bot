"""A list that only the arrow beside its box opens, and that shuts a moment after the box is left: the arrow pressed from
inside the box lost its own list, and on a slow machine the box was given up (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

LIST = """<!doctype html><style>.row{position:relative;width:320px}.pop{position:absolute;top:26px;left:0;width:300px;background:#fff;border:1px solid}.o{padding:5px}</style>
<main><p><label for=n>Name *</label><input id=n required></p><div class=row><label for=b>Country of residence *</label><br>
<input id=b role=combobox aria-expanded=false aria-haspopup=listbox required autocomplete=off><button id=a type=button tabindex=-1 aria-label=Open>v</button></div></main>
<script>let pop = null; const shut = () => { pop && pop.remove(); pop = null; b.setAttribute('aria-expanded', 'false'); };
b.onblur = () => setTimeout(shut, SOON);
a.onclick = () => { b.focus(); if (pop) return shut(); pop = document.createElement('div'); pop.className = 'pop'; pop.setAttribute('role', 'listbox'); b.setAttribute('aria-expanded', 'true');
  for (const t of ['Canada', 'India', 'Kenya']) { const o = document.createElement('div'); o.className = 'o'; o.setAttribute('role', 'option'); o.textContent = t; o.onmousedown = e => e.preventDefault(); o.onclick = () => { b.value = t; shut(); }; pop.append(o); }
  b.parentElement.append(pop); };</script>"""


@pytest.mark.parametrize("soon", [60, 180, 300])
def test_the_arrow_is_pressed_from_outside_the_box(page, soon):
    from src.atsapply.forms.fill import Form
    page.set_content(LIST.replace("SOON", str(soon)))
    f = Form(page, lambda q, *a: "India" if "Country" in str(q) else "Asha")
    f.page()
    assert page.evaluate("[b.value, n.value]") == ["India", "Asha"]
    f.close()
