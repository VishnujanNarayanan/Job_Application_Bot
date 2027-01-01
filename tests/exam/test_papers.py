"""A cover letter and a portfolio go only where the form insists on them (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><main><p><label>Resume * <input type=file required id=r></label></p><p><label>Cover Letter * <input type=file required id=c></label></p>
<p><label>Portfolio %s <input type=file %s id=p></label></p><p><label>Degree certificate * <input type=file required id=d></label></p></main>"""


def test_only_required_papers_are_given(page, tmp_path):
    from src.atsapply.forms.fill import Form
    made = {k: tmp_path / f"{k}.pdf" for k in ("resume", "letter", "portfolio")}
    for x in made.values():
        x.write_bytes(b"%PDF-1.4")
    for must in (True, False):
        page.set_content(FORM % (("*", "required") if must else ("", "")))
        f = Form(page, lambda *a: None, str(made["resume"]))
        f.papers = lambda kind: str(made[kind])
        f.page()
        held = page.evaluate("['r','c','p','d'].map(i => [...document.getElementById(i).files].map(x => x.name)[0] || '')")
        assert held == ["resume.pdf", "letter.pdf", "portfolio.pdf" if must else "", ""]
        f.close()
