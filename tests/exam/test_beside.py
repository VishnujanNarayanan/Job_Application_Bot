"""What appears beside a box is told apart from its list, and what "Add" brings up belongs to its entry wherever it is drawn (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401


@pytest.mark.parametrize("says", ["Success!", "Resume uploaded", "Saved"])
def test_a_word_beside_a_plain_line_is_no_list(page, says):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><p>Resume *</p><p><label>Full name * <input id=n required onfocus=\"s.style.display='block'\"></label></p><div id=s style='display:none;position:absolute;background:#efe'><span>{says}</span></div></main>")
    f = Form(page, lambda *a: "Asha Rao")
    r = f.one(f.p.boxes()[0])
    assert r["filled"] and page.input_value("#n") == "Asha Rao", r
    f.close()


ENTRY = """<!doctype html><main><p><label>City * <input id=c required></label></p><div id=ed><div><p id=el style="font-weight:700;font-size:18px">Education <small>(Optional)</small></p><button type=button aria-label="Add Education" onclick="add(this, ed, ['School', 'Start date', 'End date'])">+ Add</button></div></div>
<div id=ex><div><p style="font-weight:700;font-size:18px">Experience <small>(Optional)</small></p><button type=button aria-label="Add Experience" onclick="add(this, ex, ['Title', 'Company', 'Start date', 'End date'])">+ Add</button></div></div><p><label>Notice period * <input id=w required></label></p></main>
<script>const add = (b, to, qs) => { b.disabled = true; const u = document.createElement('ul'); u.innerHTML = '<li>' + qs.map(q => `<div><label><strong>${q}</strong> <input name="${to.id} ${q}"></label></div>`).join('') + '<button type=button>Update</button><button type=button>Cancel</button></li>'; to.append(u);
  u.querySelector('button').onclick = () => { const v = [...u.querySelectorAll('input')].map(i => i.name + '=' + i.value).join('; '); u.innerHTML = '<li>' + v + '</li>'; b.disabled = false; (window.kept = window.kept || []).push(v); }; };</script>"""


@pytest.mark.parametrize("open_already", [False, True])
def test_what_add_brings_up_next_to_its_section(page, open_already):
    from src.atsapply.forms.fill import Form
    page.set_content(ENTRY)
    if open_already:
        page.evaluate("document.querySelectorAll('button[aria-label^=Add]').forEach(b => { b.click(); b.disabled = false; b.onclick = null; })")
    say = {("", "City"): "Kochi", ("", "Notice period"): "15 days", ("Education 1", "School"): "State University", ("Education 1", "Start date"): "2021", ("Education 1", "End date"): "2025",
           ("Work Experience 1", "Title"): "Engineer", ("Work Experience 1", "Company"): "Acme", ("Work Experience 1", "Start date"): "2025", ("Work Experience 1", "End date"): "2026"}
    asked = []
    f = Form(page, lambda q, k, o, b: asked.append((b.get("section") or "", q)) or say.get((b.get("section") or "", q)), jobs={"work": 1, "education": 1})
    rows = f.page()
    assert set(asked) == set(say), rows
    assert page.evaluate("window.kept") == ["ed School=State University; ed Start date=2021; ed End date=2025", "ex Title=Engineer; ex Company=Acme; ex Start date=2025; ex End date=2026"], rows
    assert not [r for r in rows if not r["filled"]], rows
    f.close()


def test_the_next_question_of_the_form_is_no_open_entry(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><main><div><p style='font-weight:700;font-size:18px'>Education</p><button type=button aria-label='Add Education'>+ Add</button></div><p><label>Notice period * <input></label></p><p><label>City <input></label></p></main>")
    f = Form(page, lambda *a: None)
    e = f.p.gather("entries")[0]
    assert f.p.js(page.main_frame, "(S, a) => S.beside(a)", e["add"]) is None
    f.close()
