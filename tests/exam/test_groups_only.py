"""A list that shows a few groups and gives its options only to who looks for one by name: Workday's fields of study (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

HTML = """<!doctype html><main><p><label for=b>Field of Study</label></p><input id=b role=combobox aria-expanded=false autocomplete=off placeholder="Search">
<div id=l role=listbox style="display:none;position:absolute;background:#fff;width:300px"></div><p><label for=n>Name *</label><input id=n required></p></main><script>
const N = ['Computer Science', 'Computer Engineering', 'History', 'Law'], G = ['Partial List (First 500 Entries)', 'All']; let held = '', t = 0;
const show = o => { l.style.display = o ? 'block' : 'none'; b.setAttribute('aria-expanded', o); };
const draw = r => { l.innerHTML = r.length ? r.map(n => `<div role=option style="height:24px;cursor:pointer">${n}</div>`).join('') : 'No results'; };
b.onclick = () => { draw(G); show(true); }; b.oninput = () => { clearTimeout(t); t = setTimeout(() => { draw(b.value ? N.filter(n => n.toLowerCase().includes(b.value.toLowerCase())) : G); show(true); }, 150); };
b.onblur = () => setTimeout(() => { show(false); b.value = held; }, 100); l.onmousedown = e => e.preventDefault();
l.onclick = e => { const o = e.target.closest('[role=option]'); if (o && N.includes(o.innerText)) { held = b.value = o.innerText; show(false); } }; b.onkeydown = e => { if (e.key == 'Escape') show(false); };</script>"""


@pytest.mark.parametrize("saved, right", [("Computer Science", "Computer Science"), ("Astrology", ""), (None, "")])
def test_the_saved_answer_is_looked_for_behind_the_groups(page, saved, right):
    from src.atsapply.forms.fill import Form
    page.set_content(HTML)
    f = Form(page, lambda q, k, o, b: "Asha" if q == "Name" else None)
    f.saved = lambda q, b: saved
    row = next(r for r in f.page() if r["question"] == "Field of Study")
    assert page.input_value("#b") == right and row["filled"] == bool(right)
    f.close()
