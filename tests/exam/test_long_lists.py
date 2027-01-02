"""Long lists, with a search box of their own or without (#444)."""
import time

import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

NAMES = [f"Land {i:03}" for i in range(190)] + ["Suriname", "Sweden (Sverige)", "British Indian Ocean Territory", "Indonesia", "India (भारत)"]


def long_list(how: str) -> str:
    """all: every row is there. drawn: only the rows in sight. more: the rest is fetched at the end. asked: rows only for what is typed."""
    return f"""<!doctype html><main><p><label id=lb>Current Country *</label></p><div id=b role=combobox aria-labelledby=lb aria-required=true aria-expanded=false tabindex=0 style="width:300px;border:1px solid;cursor:pointer">Select none</div>
<div id=w style="display:none;position:absolute;background:#fff;width:300px;z-index:5"><input id=s placeholder="Search country"><div id=l role=listbox style="height:260px;overflow:auto;position:relative"></div></div></main><script>
const N = {NAMES!r}, how = {how!r}, H = 30; let have = how == 'more' ? 60 : N.length; window.typed = [];
const row = (n, y) => `<div role=option class=o data-n="${{n}}" style="height:${{H}}px;cursor:pointer;${{y == null ? '' : 'position:absolute;top:' + y + 'px'}}">${{n}}</div>`;
const draw = () => {{ const q = s.value.toLowerCase(), m = N.slice(0, have).filter(n => n.toLowerCase().includes(q));
  if (how == 'asked' && !q) l.innerHTML = '';
  else if (how == 'drawn') {{ const a = Math.floor(l.scrollTop / H); l.innerHTML = `<div style="height:${{m.length * H}}px"></div>` + m.slice(a, a + 12).map((n, i) => row(n, (a + i) * H)).join(''); }}
  else l.innerHTML = m.map(n => row(n)).join(''); }};
s.oninput = () => {{ typed.push(s.value); have = how == 'more' && s.value ? N.length : have; l.scrollTop = 0; draw(); }};
l.onscroll = () => {{ if (how == 'drawn') draw(); if (how == 'more' && have < N.length && l.scrollTop + l.clientHeight > l.scrollHeight - 5) setTimeout(() => {{ have = Math.min(N.length, have + 60); draw(); }}, 250); }};
b.onclick = () => {{ const o = w.style.display == 'none'; w.style.display = o ? 'block' : 'none'; b.setAttribute('aria-expanded', o); if (o) {{ s.value = ''; draw(); s.focus(); }} }};
l.onclick = e => {{ const o = e.target.closest('.o'); if (o) {{ b.innerText = o.dataset.n; w.style.display = 'none'; b.setAttribute('aria-expanded', false); }} }};
document.addEventListener('keydown', e => {{ if (e.key == 'Escape') {{ w.style.display = 'none'; b.setAttribute('aria-expanded', false); }} }});
</script>"""


@pytest.mark.parametrize("how", ["all", "drawn", "more"])
def test_every_option_of_a_long_list_is_read(page, how):
    from src.atsapply.forms.fill import Form
    page.set_content(long_list(how))
    seen, t = [], time.time()
    f = Form(page, lambda q, k, o, b: seen.append(o) or next((x for x in o if x.startswith("India ")), None))
    f.page()
    took = time.time() - t
    assert seen[0] == NAMES and page.inner_text("#b") == "India (भारत)"
    assert how != "all" or took < 9, took  # read at once, not row by row
    f.close()


def test_a_name_with_more_behind_it_is_looked_for_by_the_name(page):
    from src.atsapply.forms.fill import Form
    page.set_content(long_list("asked"))
    f = Form(page, lambda *a: "India (भारत)")
    f.page()
    assert page.inner_text("#b") == "India (भारत)" and page.evaluate("typed[0]") != ""
    f.close()


@pytest.mark.parametrize("saved, right", [("India", "India (भारत)"), ("Sweden", "Sweden (Sverige)"), ("Atlantis", "Land 150"), (None, "Suriname")])
def test_a_long_list_is_asked_for_the_saved_answer_first(page, saved, right):
    from src.atsapply.forms.fill import Form
    page.set_content(long_list("drawn"))
    seen = []
    f = Form(page, lambda q, k, o, b: seen.append(o) or next((x for x in o if x == right), None))
    f.saved = lambda q, b: saved
    f.page()
    assert page.inner_text("#b") == right
    assert len(seen[0]) < 5 if saved in ("India", "Sweden") else seen[0] == NAMES  # not found: the whole list is read
    f.close()


@pytest.mark.parametrize("there", ["Kochi, Kerala", "Cochin, Kerala", "Kochi, Keralam, India"])
def test_a_town_beyond_the_first_names_is_looked_for(page, there):
    """The list shows 150 towns until something is typed; the one lived in is not among them."""
    from src.atsapply.forms.fill import Form
    page.set_content(f"""<!doctype html><main><form><label for=c>City or Town *</label><input id=c role=combobox aria-expanded=false aria-controls=l required autocomplete=off>
<div id=l role=listbox style="display:none;height:200px;overflow:auto;background:#fff"></div></form></main><script>
const N = [...Array(150).keys()].map(i => 'Aa' + String.fromCharCode(97 + i % 26) + 'pur' + i + ', Kerala'), ALL = [...N, {there!r}];
const draw = q => {{ l.innerHTML = (q ? ALL.filter(n => n.toLowerCase().includes(q)) : N).map(n => `<div role=option style="height:24px">${{n}}</div>`).join(''); l.style.display = 'block'; c.setAttribute('aria-expanded', true); }};
c.onfocus = c.onclick = () => draw(''); c.oninput = () => draw(c.value.toLowerCase()); const shut = () => {{ l.style.display = 'none'; c.setAttribute('aria-expanded', false); }};
l.onmousedown = e => e.preventDefault(); l.onclick = e => {{ const o = e.target.closest('[role=option]'); if (o) {{ c.value = c.dataset.v = o.innerText; shut(); }} }};
c.onblur = () => {{ c.value = c.dataset.v || ''; shut(); }}; c.onkeydown = e => {{ if (e.key == 'Escape') shut(); }};</script>""")
    f = Form(page, lambda q, k, o, b: next((x for x in o if x.startswith("Aab")), None), home=("Kerala", "Keralam", "India"))
    f.saved = lambda q, b: "Kochi, Kerala, India"
    rows = f.page()
    assert page.input_value("#c") == there and not rows[0]["why"], rows
    f.close()


@pytest.mark.parametrize("held, right", [("Kochi, Keralam, India", True), ("Kochi, Kerala, India", True), ("Kochi, Japan", False), ("Kochinda, Kerala, India", False), ("Chennai", False), ("Kochi", False)])
def test_a_state_in_another_spelling_is_still_home(held, right):
    """The list writes "Keralam"; its pick was wiped as if it were another town."""
    from src.atsapply.forms.act import Hand
    hand = Hand.__new__(Hand)
    hand.home = ("Kerala", "Keralam", "India")
    assert hand.shows({"value": held, "shown": []}, "Kochi, Kerala, India", {}) == right


@pytest.mark.parametrize("extra, held", [("", "Python, SQL, Airflow"), ("maxlength=12", "Python, SQL")])
def test_a_line_for_skills_gets_all_of_them(page, extra, held):
    """PalTech, Orange Mantra: "Big Data" alone, once picked from a list elsewhere, stood under "Skills"."""
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><form><p><label>Name <input></label></p><p><label>Skills <input id=s {extra}></label></p><p><label>Skills you want to learn <input id=w></label></p></form>")
    f = Form(page, lambda q, *a: "Big Data" if "Skills" in q else "Asha", skills=["Python", "SQL", "Airflow"])
    f.page()
    assert page.input_value("#s") == held and page.input_value("#w") == "Big Data"
    f.close()


@pytest.mark.parametrize("there, held", [("560001, Bengaluru, Karnataka", "560001, Bengaluru, Karnataka"), ("560099, Anekal, Karnataka", "")])
def test_a_postal_code_beyond_the_first_ones_is_looked_for(page, there, held):
    """500 codes are shown, of another state; a code is typed like a name, and a near one is never taken for it."""
    from src.atsapply.forms.fill import Form
    page.set_content(f"""<!doctype html><main><form><label for=c>Pin Code *</label><input id=c role=combobox aria-expanded=false aria-controls=l required autocomplete=off>
<div id=l role=listbox style="display:none;height:200px;overflow:auto;background:#fff"></div></form></main><script>
const N = [...Array(150).keys()].map(i => (110001 + i) + ', New Delhi, Delhi'), ALL = [...N, {there!r}];
const draw = q => {{ l.innerHTML = (q ? ALL.filter(n => n.toLowerCase().includes(q)) : N).map(n => `<div role=option style="height:24px">${{n}}</div>`).join(''); l.style.display = 'block'; c.setAttribute('aria-expanded', true); }};
c.onfocus = c.onclick = () => draw(''); c.oninput = () => draw(c.value.toLowerCase()); const shut = () => {{ l.style.display = 'none'; c.setAttribute('aria-expanded', false); }};
l.onmousedown = e => e.preventDefault(); l.onclick = e => {{ const o = e.target.closest('[role=option]'); if (o) {{ c.value = c.dataset.v = o.innerText; shut(); }} }};
c.onblur = () => {{ c.value = c.dataset.v || ''; shut(); }}; c.onkeydown = e => {{ if (e.key == 'Escape') shut(); }};</script>""")
    f = Form(page, lambda *a: None, home=("Karnataka", "India"))
    f.saved = lambda q, b: "560001"
    rows = f.page()
    assert page.input_value("#c") == held and bool(rows[0]["why"]) is (not held), rows
    f.close()


def test_a_code_takes_its_own_line_and_no_other():
    from src.atsapply.forms.act import choose
    of = lambda *t: [{"text": x} for x in t]
    assert choose(of("110001, New Delhi", "560001, Bengaluru, Karnataka"), "560001")["text"].startswith("560001,")
    assert choose(of("5600011, Elsewhere", "560001-4321", "Plot 560001, Karnataka"), "560001") is None
