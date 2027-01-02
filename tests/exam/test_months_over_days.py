"""A calendar with its twelve months always over the days, and a box that says its format only once it was wrong (#444)."""
import time

import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

CAL = """<!doctype html><form><label for=c>Date received *</label><input id=c readonly required></form><div id=p style="display:none;position:absolute;top:80px;width:320px"></div><script>
const N=['January','February','March','April','May','June','July','August','September','October','November','December'];let y=2027,m=0;
const draw=()=>{p.innerHTML=`<div><span role=button aria-label="Previous Month" id=b style="display:inline-block;width:20px;height:20px">&nbsp;</span><a href="javascript:void(0)">${y}</a><span role=button aria-label="Next Month" id=n style="display:inline-block;width:20px;height:20px">&nbsp;</span></div>
<div role=grid>${N.map((x,i)=>`<div role=gridcell aria-label="${x} ${y}" data-m=${i} style="display:inline-block;width:70px">${x.slice(0,3)}</div>`).join('')}</div>
<div role=grid>${[...Array(new Date(y,m+1,0).getDate())].map((_,i)=>`<div role=gridcell data-d=${i+1} style="display:inline-block;width:40px">${i+1}</div>`).join('')}</div>`;
b.onclick=()=>{y--;draw()};n.onclick=()=>{y++;draw()};
p.querySelectorAll('[data-m]').forEach(e=>e.onclick=()=>{m=+e.dataset.m;draw()});p.querySelectorAll('[data-d]').forEach(e=>e.onclick=()=>{c.value=`${String(m+1).padStart(2,'0')}/${String(e.dataset.d).padStart(2,'0')}/${y}`;p.style.display='none'})};
c.onclick=()=>{draw();p.style.display='block'};document.addEventListener('keydown',e=>{if(e.key==='Escape')p.style.display='none'});</script>"""

MONTH = """<!doctype html><form><label for=g>Graduation Date</label><input id=g aria-describedby=e><div id=e role=alert></div></form><script>
g.onchange=()=>{const ok=!g.value||/^(0[1-9]|1[0-2])\\/\\d{4}$/.test(g.value);g.setAttribute('aria-invalid',String(!ok));e.textContent=ok?'':'Please enter a valid date in the format of mm/yyyy.'};</script>"""


@pytest.mark.parametrize("want, holds", [("2025-07-14", "07/14/2025"), ("2027-01-16", "01/16/2027"), ("2026-12-03", "12/03/2026")])
def test_the_day_under_its_own_month_and_year(page, want, holds):
    from src.atsapply.forms.fill import Form
    page.set_content(CAL)
    t = time.time()
    f = Form(page, lambda *a: want)
    rows = f.page()
    f.close()
    assert page.input_value("#c") == holds and rows[0]["filled"], rows
    assert time.time() - t < 20


@pytest.mark.parametrize("want, holds", [("2025-02-01", "02/2025"), ("2024-05-01", "05/2024"), ("2027-01-01", "01/2027")])
def test_a_box_that_keeps_the_month_alone_is_full_once_the_month_is_pressed(page, want, holds):
    from src.atsapply.forms.fill import Form
    page.set_content(CAL.replace("m=+e.dataset.m;draw()", "m=+e.dataset.m;c.value=`${String(m+1).padStart(2,'0')}/${y}`;p.style.display='none'"))
    f = Form(page, lambda *a: want)
    rows = f.page()
    f.close()
    assert page.input_value("#c") == holds and rows[0]["filled"], rows


def test_written_as_the_box_says_once_it_was_wrong(page):
    from src.atsapply.forms.fill import Form
    page.set_content(MONTH)
    f = Form(page, lambda *a: "2025-06-30")
    rows = f.page()
    f.close()
    assert page.input_value("#g") == "06/2025" and rows[0]["filled"], rows


@pytest.mark.parametrize("more", ["", "<script>g.addEventListener('input',()=>{if(!g.value){e.textContent='';g.removeAttribute('aria-invalid')}})</script>"])
def test_a_year_alone_is_asked_again_with_the_month_the_page_wants(page, more):
    from src.atsapply.forms.fill import Form
    page.set_content(MONTH + more)  # the second takes its words back once the box is empty
    asked = []
    f = Form(page, lambda q, *a: asked.append(q) or ("04/2025" if "mm/yyyy" in q else "2025"))
    rows = f.page()
    f.close()
    assert page.input_value("#g") == "04/2025" and rows[0]["filled"] and rows[0]["answer"] == "04/2025", (rows, asked)
