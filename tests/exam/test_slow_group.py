"""One group of a list that does not open at the first press: the others are not thrown away for it (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

LIST = """<!doctype html><style>.row{position:relative;width:320px}.pop{position:absolute;top:44px;left:0;width:300px;background:#fff;border:1px solid}.o{padding:5px}</style>
<main><p><label for=n>Name *</label><input id=n required></p><div class=row><label for=b>How did you hear about us? *</label><br><button id=b type=button aria-haspopup=listbox aria-expanded=false aria-required=true>Select One</button></div></main>
<script>const G = {'Job Board': ['Naukri', 'Monster'], 'Social Media': ['Facebook', 'LinkedIn'], 'Acme Related Source': ['Acme Careers Website', 'Acme Magazine']}; let pop = null, lost = 0;
const shut = () => { pop && pop.remove(); pop = null; b.setAttribute('aria-expanded', 'false'); };
const rows = (list, leaf) => { pop.replaceChildren(...list.map(t => { const o = document.createElement('div'); o.className = 'o'; o.setAttribute('role', 'option');
  if (leaf) { const r = document.createElement('input'); r.type = 'radio'; r.tabIndex = -1; o.append(r, t); } else { const s = document.createElement('span'); s.textContent = t; o.append(s); o.insertAdjacentHTML('beforeend', '<svg width=8 height=8><path d="M0 0L8 4L0 8"/></svg>'); }
  o.onclick = () => { if (leaf) { b.textContent = t; return shut(); } if (t === 'Social Media' && !lost++) return; rows(G[t], true); }; return o; })); };
b.onclick = () => { if (pop) return shut(); pop = document.createElement('div'); pop.className = 'pop'; pop.setAttribute('role', 'listbox'); b.setAttribute('aria-expanded', 'true'); rows(Object.keys(G), false); b.parentElement.append(pop); };
document.addEventListener('keydown', e => e.key === 'Escape' && shut());</script>"""


def test_a_group_that_opens_at_the_second_press(page):
    from src.atsapply.forms.fill import Form

    def says(q, kind, options, box):
        return "Asha" if "Name" in q else "Acme Careers Website" if "Acme Careers Website" in options else "Job Board"

    page.set_content(LIST)
    f = Form(page, says)
    f.page()
    assert page.evaluate("[b.textContent, n.value, lost]") == ["Acme Careers Website", "Asha", 2]
    f.close()
