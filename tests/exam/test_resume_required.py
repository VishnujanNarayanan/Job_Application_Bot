"""The resume box says in its help that the site will parse it, and that it is required only to a screen reader (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><main><h3>My Experience</h3>SUMMARY<p><label for=c>Company *</label><input id=c required></p><p><label for=t>Job Title *</label><input id=t required></p>
<div role=group aria-labelledby=h><h4 id=h>Resume/CV</h4><p>Please upload your most recent resume. This will help our system accurately parse your details.</p>
<div><label id=l><span>Upload a file (5MB max)STAR</span></label><div aria-labelledby=l><div>Drop files here</div><button type=button aria-describedby=r onclick="f.click()">Select files</button>
<input id=f type=file multiple style="display:none"><span id=r style="position:absolute;width:1px;height:1px;overflow:hidden">WORD</span></div></div></div><p><button type=button>Save and Continue</button></p></main>
<script>f.onchange = () => { r.insertAdjacentHTML('beforebegin', '<div>' + f.files[0].name + '</div>'); };</script>"""
SUMMARY = """<div><h3>Errors Found</h3><ol><li><button type=button aria-describedby=q><span>Error</span><div aria-hidden=true>-</div>Upload a file (5MB max)</button><div id=q>The field is required.</div></li></ol></div>"""


@pytest.fixture
def cv(tmp_path):
    x = tmp_path / "resume.pdf"
    x.write_bytes(b"%PDF-1.4 x")
    return str(x)


@pytest.mark.parametrize("star, word, summary", [("*", "Required", ""), ("", "Required", ""), ("*", "", ""), ("*", "Required", SUMMARY)])
def test_a_required_resume_is_given_whatever_its_help_says(page, cv, star, word, summary):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("STAR", star).replace("WORD", word).replace("SUMMARY", summary))
    f = Form(page, lambda q, k, o, b: "X", upload=cv)
    rows = f.page()
    files = [r for r in rows if r["kind"] == "file"]
    assert len(files) == 1 and files[0]["filled"] and files[0]["required"], files
    assert page.evaluate("f.files.length") == 1
    f.close()


def test_one_that_is_not_required_and_only_reads_the_file_is_left(page, cv):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("STAR", "").replace("WORD", "").replace("SUMMARY", ""))
    f = Form(page, lambda q, k, o, b: "X", upload=cv)
    f.page()
    assert page.evaluate("f.files.length") == 0 and f.passed
    f.close()


@pytest.mark.parametrize("opens, why", [(True, ""), (False, "unknown")])
def test_a_box_kept_out_of_sight_is_shown_by_its_own_link(page, tmp_path, opens, why):
    """Simeio (JazzHR): the file was in the box, hidden until "Attach resume" is pressed; nothing on the page named it."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4 x")
    page.set_content(f"""<!doctype html><form><p><label>Name <input></label></p><div><label for=r>Resume*</label>
        <div><a id=up href="#" onclick="document.body.dataset.up=1;{'w.style.display=&quot;block&quot;;' if opens else ''}return false">Attach resume</a> or <a id=paste href="#" onclick="document.body.dataset.paste=1;return false">Paste resume</a></div>
        <div id=w style="display:none"><input type=file id=r></div></div></form>""")
    f = Form(page, lambda q, *a: "Asha", upload=str(cv))
    row = [r for r in f.page() if r["kind"] == "file"][0]
    assert row["why"] == why and page.evaluate("[document.body.dataset.up, document.body.dataset.paste, r.files.length]") == ["1", None, 1]
    f.close()


def test_a_chosen_file_goes_up_with_the_attach_button(page, tmp_path):
    """Dassault (Taleo): the file was chosen, "Attach" beside it was not pressed, and the page said that a file must be attached."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4 x")
    page.set_content("""<!doctype html><form><p><label>Name <input></label></p><h3>Please attach your resume to your application</h3><div><label for=r>Select the file to attach</label> <input type=file id=r>
        <p><label>Comments about the file <input id=c></label></p>
        <input type=button value=Attach onclick="if (r.files[0]) { sent.insertAdjacentHTML('beforeend', '<li>' + r.files[0].name + ' <button type=button>Delete</button></li>'); r.value = ''; }"></div><ul id=sent></ul><button>Continue</button></form>""")
    f = Form(page, lambda q, *a: "Asha" if q == "Name" else None, upload=str(cv))
    row = [r for r in f.page() if r["kind"] == "file"][0]
    assert row["why"] == "" and page.locator("#sent li").count() == 1
    f.close()


@pytest.mark.parametrize("works, why", [(True, ""), (False, "unknown")])
def test_a_page_that_says_no_resume_is_attached(page, tmp_path, works, why):
    """Infinite (BrassRing): "No résumé/CV selected." and a link to add one; the form came to its Submit without the resume."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4 x")
    page.set_content("""<!doctype html><h3 id=h>Résumé/CV</h3><form><div id=r><p>No résumé/CV selected.</p><p><a href="#0" title="Add résumé/CV" onclick="ask(); return false">Add résumé/CV</a></p></div>
        <p><label><input type=checkbox> Use my profile</label></p><button>Save and continue</button></form><script>
        function ask() { if (!WORKS) return; const i = document.createElement('input'); i.type = 'file'; i.onchange = () => { r.innerHTML = '<p>' + i.files[0].name + ' <button type=button>Remove</button></p>'; }; i.click(); }</script>""".replace("WORKS", str(works).lower()))
    f = Form(page, lambda q, *a: None, upload=str(cv))
    rows = [r for r in f.page() if r["kind"] == "file"]
    assert [r["why"] for r in rows] == [why] and ("Asha_Rao_Resume.pdf" in page.inner_text("#r")) == works
    f.close()
