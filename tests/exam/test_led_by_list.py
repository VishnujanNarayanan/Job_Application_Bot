"""One name over a list and a line to write in: both are answered, and "-None-" is no answer (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

LIST = """<input role=combobox class=c readonly value="-None-" aria-expanded=false id=%(i)s onclick="const l=document.getElementById('%(i)sl');l.style.display='block';this.setAttribute('aria-expanded','true')" aria-controls=%(i)sl>
<ul id=%(i)sl role=listbox style="display:none">%(o)s</ul>"""
ITEM = """<li role=option onclick="%(i)s.value=this.innerText;%(i)sl.style.display='none';%(i)s.setAttribute('aria-expanded','false')">%(t)s</li>"""


def _list(i, *options):
    return LIST % {"i": i, "o": "".join(ITEM % {"i": i, "t": t} for t in ("-None-", *options))}


FORM = f"""<!doctype html><form><div class=field><label>First Name *</label><div>{_list('t', 'Mr.', 'Mrs.', 'Ms.')}<input id=first></div></div>
<div class=field><label for=last>Last Name *</label><input id=last></div>
<div class=field><label>Mobile *</label><div>{_list('code', 'India +91', 'Germany +49', 'France +33', 'Spain +34')}<input id=mobile></div></div>
<div class=field><label for=g>Gender *</label>{_list('g', 'Female', 'Male')}</div><button type=button>Submit</button></form>"""


def _fill(page, **more):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM)
    answers = {"First Name": "Asha", "Last Name": "Rao", "Mobile": "9000000000", "Phone": "9000000000", "Phone country code": "India +91", "Gender": "Female", **more}
    f = Form(page, lambda q, t, options, b: "Ms." if q.startswith("Title") else answers.get(q))
    rows = {r["question"]: r for r in f.page()}
    got = {i: page.input_value("#" + i) for i in ("t", "first", "last", "code", "mobile", "g")}
    f.close()
    return rows, got


def test_the_line_beside_the_list_gets_what_is_asked(page):
    _, got = _fill(page)
    assert got == {"t": "Ms.", "first": "Asha", "last": "Rao", "code": "India +91", "mobile": "9000000000", "g": "Female"}


def test_none_between_dashes_is_empty_and_no_choice(page):
    rows, _ = _fill(page, Gender=None)
    assert rows["Gender"]["why"] == "no-answer" and "-None-" not in rows["Gender"]["options"]
