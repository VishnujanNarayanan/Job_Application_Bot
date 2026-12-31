"""Ways in for those who are new: a part beside the sign-in that begins with the resume, and "Create one now" (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

LOGIN = '<section><h2>Already registered?</h2><form id=in><label>Username * <input name=u required></label><label>Password * <input type=password name=p required></label><button>Login</button></form></section>'
NEW = ('<section><h2>First time here?</h2><p>Please click the button below to upload your resume.</p><a role=button tabindex=0 onclick="extra.style.display=\'\'">With resume</a>'
       '<form id=new><fieldset id=extra style="display:none"><label for=cv>With resume *</label><input id=cv type=file required><button>Continue</button></fieldset></form></section>')


def test_new_here_begins_with_the_resume_beside_the_sign_in(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content(f"<!doctype html><main><h1>Apply: Data Engineer</h1>{NEW}{LOGIN}</main>")
    f = Form(page, lambda q, k, o, b: str(cv) if k == "file" else "asha@example.com")
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "joined"
    rows = f.page()
    assert page.evaluate("cv.files.length") == 1 and [r["kind"] for r in rows if r["filled"]] == ["file"]
    assert page.input_value("[name=u]") == "" and page.input_value("[name=p]") == "" and not [r for r in rows if r["why"]]
    f.close()


def test_a_sign_in_alone_is_still_a_sign_in(page):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><h1>Apply: Data Engineer</h1>{LOGIN}</main>")
    f = Form(page, lambda *a: "asha@example.com")
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "sign-in" and page.input_value("[name=p]") == ""
    f.close()


def test_a_form_for_a_new_account_with_a_resume_keeps_all_its_boxes(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><main><form><label>Email * <input type=email required></label><label>Password * <input type=password required></label><label>Resume * <input type=file required></label><button>Register</button></form></main>")
    f = Form(page, lambda *a: None)
    f.page()
    assert len(f.p.boxes()) == 3
    f.close()


@pytest.mark.parametrize("words", ["Create one now.", "Create one", "Create an account", "Don't have an account? Create one"])
def test_words_for_a_new_account(words):
    from src.atsapply.forms.fill import role
    assert role({"text": words, "label": "", "submits": False}) == "create"
