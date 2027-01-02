"""A job page that says it was applied to already is told apart from one that got lost (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

JOB = "<!doctype html><main><h1>Backend Engineer</h1><p>Build services in Python with a small team. Remote, India.</p>{}<h2>More roles</h2><p><a href='#a'>Frontend Engineer</a></p></main>"


@pytest.mark.parametrize("words, state", [
    ("<p>You've already applied. <a href='#mine'>View your application</a>.</p>", "applied"),
    ("<p>You\u2019ve already applied.</p>", "applied"),
    ("<p>You have already submitted an application for this job.</p>", "applied"),
    ("<p>Applied researchers wanted.</p>", "no-apply"),
    ("<p>If you have already applied, there is no need to apply again.</p><form><label>First name * <input name=f required></label><label>Email * <input type=email name=e required></label><label>Resume * <input type=file name=r required></label><button>Submit application</button></form>", "form"),
])
def test_what_the_page_says(page, words, state):
    from src.atsapply.forms.reach import reach
    page.set_content(JOB.format(words))
    assert reach(page)[1] == state
