"""A box that searches whole addresses: one pick by the applicant's postal code fills town, state and code (#444)."""
import time

from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><form id=F></form><script>
const A=[];for(let i=0;i<4000;i++)A.push(['Ward '+i,'Kochi','Ernakulam','Kerala',String(682001+i%90)]);
A.push(['Hill View','Ernakulam','Ernakulam','Kerala','682555'],['Hill View Fort','Ernakulam','Ernakulam','Kerala','682555']);
const say=a=>`${a[0]}, ${a[1]}, ${a[2]}, ${a[3]}, India - ${a[4]}`;
for(const [id,label,at] of [['city','Current City',2],['state','State',3],['zip','Postal Code',4]]){
  const d=document.createElement('div');d.className='field';d.innerHTML=`<label for=${id}>${label} *</label><input id=${id} role=combobox autocomplete=off aria-expanded=false aria-controls=${id}L><div id=${id}L role=listbox style="display:none;height:120px;overflow:auto;width:420px"></div>`;
  F.append(d);const i=d.querySelector('input'),l=d.querySelector('[role=listbox]');let n=0,hits=[];
  const more=()=>{for(const a of hits.slice(n,n+10)){const o=document.createElement('div');o.setAttribute('role','option');o.textContent=say(a);o.style.height='24px';
    o.onmousedown=e=>{e.preventDefault();city.value=a[2];state.value=a[3];zip.value=a[4];l.style.display='none';i.setAttribute('aria-expanded','false');window.picks=(window.picks||0)+1};l.append(o)}n+=10};
  i.oninput=()=>{clearTimeout(i.t);i.t=setTimeout(()=>{hits=A.filter(a=>i.value&&say(a).toLowerCase().includes(i.value.toLowerCase()));l.innerHTML='';n=0;more();l.style.display=hits.length?'block':'none';i.setAttribute('aria-expanded',String(!!hits.length))},250)};
  l.onscroll=()=>{if(l.scrollTop+l.clientHeight>l.scrollHeight-30)setTimeout(more,80)};
  i.onblur=()=>{l.style.display='none';i.setAttribute('aria-expanded','false')};
}
F.insertAdjacentHTML('beforeend','<button type=button>Submit</button>');</script>"""

ANSWERS = {"Current City": "Kochi", "State": "Kerala", "Postal Code": "682555"}


def test_the_own_address_by_its_postal_code_once_for_all_three(page):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM)
    f = Form(page, lambda q, *a: ANSWERS.get(q), home=("Ernakulam", "Kerala", "India", "682555"))
    t = time.time()
    rows = {r["question"]: r for r in f.page()}
    f.close()
    assert [page.input_value("#" + i) for i in ("city", "state", "zip")] == ["Ernakulam", "Kerala", "682555"]
    assert all(rows[q]["filled"] for q in ANSWERS), rows
    assert page.evaluate("window.picks") == 1 and time.time() - t < 40


def test_the_line_inside_the_list_says_what_was_picked(page):
    """The list is the frame around the line (Zoho): it was filled, and read as empty."""
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("<input id=${id} role=combobox autocomplete=off aria-expanded=false aria-controls=${id}L>",
                                  "<div id=${id}B role=combobox aria-haspopup=listbox aria-expanded=false aria-controls=${id}L><input id=${id} autocomplete=off></div>")
                     .replace("i.setAttribute('aria-expanded'", "i.parentElement.setAttribute('aria-expanded'"))
    f = Form(page, lambda q, *a: ANSWERS.get(q), home=("Ernakulam", "Kerala", "India", "682555"))
    rows = {r["question"]: r for r in f.page()}
    f.close()
    assert [page.input_value("#" + i) for i in ("city", "state", "zip")] == ["Ernakulam", "Kerala", "682555"]
    assert all(rows[q]["filled"] for q in ANSWERS) and page.evaluate("window.picks") == 1, rows


def test_what_the_page_filled_itself_is_not_opened_again(page):
    """After the town was picked the state and the code stood there; opened again, both were told of as not filled (2027-01-01)."""
    from src.atsapply.forms.fill import Form

    page.set_content(FORM + "<script>for(const k of ['state','zip'])document.getElementById(k).addEventListener('mousedown',()=>window.opened=(window.opened||0)+1)</script>")
    f = Form(page, lambda q, *a: ANSWERS.get(q), home=("Ernakulam", "Kerala", "India", "682555"))
    f.saved = lambda q, b: ANSWERS.get(q)
    rows = {r["question"]: r for r in f.page()}
    f.close()
    assert all(rows[q]["filled"] for q in ANSWERS), rows
    assert page.evaluate("window.opened || 0") == 0 and page.evaluate("window.picks") == 1


def test_nothing_is_picked_where_the_own_code_is_not_among_them(page):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("'682555'", "'682999'"))
    f = Form(page, lambda q, *a: ANSWERS[q] if q == "Postal Code" else None, home=("Ernakulam", "Kerala", "India", "682555"))
    rows = {r["question"]: r for r in f.page()}
    f.close()
    assert not page.evaluate("window.picks || 0")
    assert rows["Postal Code"]["why"] == "no-option" and page.input_value("#zip") == ""
