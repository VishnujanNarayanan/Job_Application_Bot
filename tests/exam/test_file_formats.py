"""What a file box takes is not what it is for: "PDF, image, or Word" (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401


@pytest.mark.parametrize("words, given", [("Drag and drop files here PDF, image, or Word (.docx), up to 5MB", True), ("Choose a file (JPG, PNG or PDF)", True),
                                          ("Upload your photo (JPG or PNG)", False), ("Profile image", False), ("Other documents, PDF or Word", False)])
def test_the_resume_goes_by_what_is_asked(page, tmp_path, words, given):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4 x")
    page.set_content(f"<!doctype html><main><p><label for=n>Name *</label><input id=n required></p><p><label for=f>{words}</label><input id=f type=file></p></main>")
    f = Form(page, lambda *a: "Asha", upload=str(cv))
    f.page()
    assert page.evaluate("f.files.length") == int(given)
    f.close()
