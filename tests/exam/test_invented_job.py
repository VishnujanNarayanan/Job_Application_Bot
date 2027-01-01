"""A page reads the resume and makes more jobs out of it than there are (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

PAGE = """<!doctype html><form><h3>Work Experience</h3><div id=w></div><button type=button id=add>Add Work Experience</button>
<h3>Certificates</h3><div><label for=cn>Name</label><input id=cn value="Cloud Basics"><button type=button onclick="window.lost=1">Delete certificate</button></div>
<button type=button>Submit</button></form><script>let n=0;
const one=(t,o)=>{const k=n++,d=document.createElement('div');d.className='e';d.innerHTML=`<p><label for=t${k}>Position *</label><input id=t${k} required value="${t}"></p><p><label for=o${k}>Organization *</label><input id=o${k} required value="${o}"></p><button type=button>Delete Work Experience</button>`;d.querySelector('button').onclick=()=>d.remove();w.append(d)};
add.onclick=()=>one('','');JOBS</script>"""


@pytest.mark.parametrize("made, left", [
    ("one('Engineer','Acme Corp');one('Chat bot','')", ["Acme Corp"]),
    ("one('Engineer','Acme Corp');one('Chat bot','');one('Price tracker','')", ["Acme Corp"]),
    ("one('Engineer','Acme Corp');one('Clerk','Example Ltd')", ["Acme Corp", "Example Ltd"]),  # nothing is missing: not touched
    ("one('Engineer','')", ["Acme Corp"]),  # the only one: filled
])
def test_a_job_without_an_employer_goes(page, made, left):
    from src.atsapply.forms.fill import Form
    page.set_content(PAGE.replace("JOBS", made))
    f = Form(page, lambda q, *a: {"Position": "Engineer", "Organization": "Acme Corp"}.get(q), jobs={"work": 1})
    f.page()
    f.close()
    assert page.evaluate("[...document.querySelectorAll('.e input[id^=o]')].map(x => x.value)") == left
    assert not page.evaluate("window.lost") and page.input_value("#cn") == "Cloud Basics"
