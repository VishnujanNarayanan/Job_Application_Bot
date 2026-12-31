"""The answers of a question are on the page before the question itself is (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><main><h2>Application Questions</h2><p>Please answer the following questions.</p>
<div role=radiogroup aria-labelledby=q><label id=q></label><div><input type=radio id=a name=r required><label for=a>Yes</label><input type=radio id=b name=r required><label for=b>No</label></div></div>
<p><button type=button>Next</button></p></main><script>setTimeout(() => { q.innerText = 'Do you have a relative who works here?'; }, MS);</script>"""


@pytest.mark.parametrize("ms", [0, 500, 1500])
def test_the_question_is_waited_for(page, ms):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("MS", str(ms)))
    asked = []
    f = Form(page, lambda q, k, o, b: asked.append(q) or ("No" if "relative" in q else "Yes"))
    rows = f.page()
    assert asked == ["Do you have a relative who works here?"] and rows[0]["filled"] and page.is_checked("#b") and not page.is_checked("#a")
    f.close()
