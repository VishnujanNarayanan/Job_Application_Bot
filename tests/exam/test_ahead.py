"""A page's questions are asked together, each whole and with all its options, before the first is answered (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

PAGE = """<!doctype html><main><p><label>First name * <input required></label></p>
<p><label>Country * <select id=c required><option value=''></option><option>India</option><option>Norway</option></select></label></p>
<p><span id=sl>State *</span> <button type=button id=s role=combobox aria-labelledby=sl aria-haspopup=listbox aria-controls=l aria-expanded=false>Select</button></p><ul id=l role=listbox hidden style='position:absolute;background:#fff'></ul>
<fieldset><legend>Do you need a visa? *</legend><label><input type=radio name=v required>Yes</label><label><input type=radio name=v>No</label></fieldset></main>
<script>const OF = {'': ['Choose a country first'], India: ['Kerala', 'Goa'], Norway: ['Oslo', 'Viken']};
s.onclick = () => { l.innerHTML = ''; for (const t of OF[c.value]) { const o = document.createElement('li'); o.role = 'option'; o.textContent = t; o.onclick = () => { s.textContent = t; l.hidden = true; s.ariaExpanded = 'false'; }; l.append(o); } l.hidden = !l.hidden; s.ariaExpanded = String(!l.hidden); };
onkeydown = e => { if (e.key === 'Escape') { l.hidden = true; s.ariaExpanded = 'false'; } }</script>"""


def test_one_page_one_question_sheet(page):
    from src.atsapply.forms.fill import Form
    page.set_content(PAGE)
    say = {"First name": "Asha", "Country": "India", "State": "Kerala", "Do you need a visa?": "No"}
    told, late = [], []

    def answer(q, kind, options, box):
        if (q, tuple(options)) not in {(a[0], tuple(a[2])) for a in told[0]}:
            late.append((q, options))
        return say[q] if not options or say[q] in options else options[0]
    f = Form(page, answer)
    f.ahead = told.append
    rows = f.page()
    assert len(told) == 1 and [a[0] for a in told[0]] == list(say)
    assert told[0][3][2] == ["Yes", "No"] and told[0][1][2] == ["India", "Norway"]
    assert page.inner_text("#s") == "Kerala", rows  # its list was another one before the country was given
    assert late == [("State", ["Kerala", "Goa"])]
    assert all(r["filled"] for r in rows), rows
    f.close()
