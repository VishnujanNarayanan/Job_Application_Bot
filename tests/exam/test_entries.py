"""What comes after "Add", entries that are there already, and boxes that only read the resume (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401


def told(button):
    return ("<!doctype html><main><h2>Apply</h2><h3>Education</h3><div id=x></div><button type=button onclick=\"w.style.display='block'\">Add Education</button>"
            "<div id=w role=dialog aria-modal=true style='display:none;position:fixed;inset:60px;background:#fff'><button type=button aria-label=Close onclick=\"w.style.display='none'\">×</button><h2>Education</h2><p>Tick graduated only if you hold the degree.</p>"
            f"<button type=button onclick=\"w.style.display='none';x.innerHTML='<label>School <input class=s></label>'\">{button}</button></div>")


@pytest.mark.parametrize("button", ["OK", "Continue", "I have read this"])
def test_a_notice_after_add_is_answered_and_the_entry_filled(page, button):
    from src.atsapply.forms.fill import Form
    page.set_content(told(button))
    f = Form(page, lambda q, *a: "Asha College" if q == "School" else None, jobs={"education": 1})
    f.page()
    assert page.evaluate("[...document.querySelectorAll('.s')].map(e => e.value)") == ["Asha College"]
    f.close()


@pytest.mark.parametrize("change", ["Edit", "Modify"])
def test_entries_that_stand_there_already_are_not_added_again(page, change):
    from src.atsapply.forms.fill import Form
    card = f"<div><b>Engineer</b> Acme <button type=button>{change}</button><button type=button>Delete</button></div>"
    page.set_content(f"<!doctype html><main><h3>Work experience</h3>{card}<div id=x></div><button type=button onclick=\"x.innerHTML+='<label>Company <input class=c></label>'\">Add</button>")
    f = Form(page, lambda q, *a: "Acme", jobs={"work": 1})
    rows = f.page()
    assert page.evaluate("document.querySelectorAll('.c').length") == 0 and not rows
    f.p.js(page.main_frame, "S => S.mark()")
    f.close()
    page.set_content(page.content())
    f = Form(page, lambda q, *a: "Acme", jobs={"work": 2})  # the second is still missing
    f.page()
    assert page.evaluate("[...document.querySelectorAll('.c')].map(e => e.value)") == ["Acme"]
    f.close()


@pytest.mark.parametrize("name", ["Import your profile from resume", "Autofill from resume", "Fill the form with your CV"])
@pytest.mark.parametrize("later", ["next", "beside", "nowhere"])
def test_a_box_that_only_reads_the_resume_is_left_where_another_takes_it(page, tmp_path, name, later):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content(f"<!doctype html><p><label>{name} <input type=file id=a></label></p>" + {"next": "<button type=button>Next</button>", "beside": "<p><label>Resume * <input type=file id=b required></label></p>", "nowhere": "<button>Submit application</button>"}[later])
    f = Form(page, lambda *a: None, str(cv))
    f.page()
    assert page.evaluate("[a.files.length, window.b ? b.files.length : 0]") == {"next": [0, 0], "beside": [0, 1], "nowhere": [1, 0]}[later]
    f.close()


@pytest.mark.parametrize("title, ours", [
    ("Government or Regulatory Entity Experience", False), ("Volunteer Experience", False), ("Military Experience", False),
    ("Work Experience", True), ("Work and Volunteer Experience", True), ("Professional Experience", True), ("Employment History", True),
])
def test_the_jobs_are_not_entered_in_a_list_of_another_kind_of_work(page, title, ours):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><h2>Apply</h2><h3>{title}</h3><div id=x></div><button type=button onclick=\"x.innerHTML+='<label>Organisation <input class=c></label>'\">Add {title}</button></main>")
    f = Form(page, lambda q, *a: "Acme", jobs={"work": 1})
    f.page()
    assert page.evaluate("[...document.querySelectorAll('.c')].map(e => e.value)") == (["Acme"] if ours else [])
    f.close()


@pytest.mark.parametrize("first", ["Experience", "Education"])
def test_a_jobs_boxes_are_never_filled_as_the_degrees(page, first):
    """One part of the page holds both, and the card that was just filled stays open in it (Bristlecone, 2027-01-01)."""
    from src.atsapply.forms.fill import Form
    boxes = {"Experience": ["Employer Name", "Start Date"], "Education": ["School", "Start Date"]}
    order = [first, *(x for x in boxes if x != first)]
    page.set_content("<!doctype html><main><p><label>Name <input id=n></label></p><section><h2>Work and Education History</h2><div id=x></div><div id=b></div></section></main><script>"
                     f"const B = {boxes!r}; for (const k of {order!r}) {{ const b = document.createElement('button'); b.type = 'button'; b.textContent = 'Add ' + k; b.onclick = () => {{"
                     "const d = document.createElement('div'); d.className = k; for (const q of B[k]) { const l = document.createElement('label'); l.textContent = q + ' '; const i = document.createElement('input'); i.dataset.was = ''; i.oninput = () => i.dataset.was += i.value + '|'; l.append(i); d.append(l); } x.append(d); }; document.getElementById('b').append(b); }</script>")
    said = {("Employer Name", "Work Experience 1"): "Acme Corp", ("Start Date", "Work Experience 1"): "June 2025", ("School", "Education 1"): "Asha College", ("Start Date", "Education 1"): "August 2021"}
    f = Form(page, lambda q, k, o, b: said.get((q, b.get("section"))), jobs={"work": 1, "education": 1})
    f.page()
    got = lambda k: page.evaluate("k => [...document.querySelectorAll('.' + k + ' input')].map(e => e.value)", k)
    assert (got("Experience"), got("Education")) == (["Acme Corp", "June 2025"], ["Asha College", "August 2021"])
    f.close()
