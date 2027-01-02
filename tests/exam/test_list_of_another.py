"""A page that is slow to take its last list away: the next box must not be read with that one's options (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><form><div><label for=a>Area of study *</label><input id=a role=combobox readonly aria-expanded=false aria-controls=L required></div>
<div><label for=b>Is it your highest level of education? *</label><input id=b role=combobox readonly aria-expanded=false aria-controls=L required></div>
<div id=L role=listbox style="display:none"></div><button type=button>Submit</button></form><script>
const O={a:['Accounts','Biology','Chemistry','Computer Science','Drawing','Economics','French','Geography','History'],b:['No','Yes']};let last=0,now=null;
const draw=k=>{L.innerHTML='';for(const t of O[k]){const o=document.createElement('div');o.setAttribute('role','option');o.textContent=t;o.onclick=()=>{now.value=t;shut()};L.append(o)}L.style.display='block'};
const shut=()=>{if(now){now.setAttribute('aria-expanded','false');last=Date.now();now=null}L.style.display='none'};
for(const i of [a,b])i.onclick=()=>{const late=Date.now()-last<700&&i===b;if(now)shut();now=i;i.setAttribute('aria-expanded','true');draw(late?'a':i.id)};
document.addEventListener('keydown',e=>{if(e.key==='Escape')shut()});document.addEventListener('mousedown',e=>{if(!L.contains(e.target)&&e.target!==now)shut()});</script>"""


def test_the_last_list_is_not_taken_for_the_next(page):
    from src.atsapply.forms.fill import Form
    seen = {}

    def answer(q, kind, options, b):
        seen[q] = options
        return {"Area of study": "Computer Science", "Is it your highest level of education?": "Yes"}[q]

    page.set_content(FORM)
    f = Form(page, answer)
    rows = {r["question"]: r for r in f.page()}
    f.close()
    assert seen["Is it your highest level of education?"] == ["No", "Yes"]
    assert [page.input_value("#" + i) for i in "ab"] == ["Computer Science", "Yes"], rows
