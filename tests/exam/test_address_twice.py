"""An address asked for twice is the applicant's both times, unless a heading names somebody else (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

PART = "<p><label>House Number, Building Name * <input required></label></p><p><label>Landmark * <input required></label></p>"


def _fill(page, second):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><form><h2>Present address</h2>{PART}<h2>{second}</h2>{PART}<button type=button>Submit</button></form>")
    f = Form(page, lambda q, *a: {"House Number, Building Name": "12 Rose House", "Landmark": "Old Mill"}.get(q))
    f.page()
    f.close()
    return page.evaluate("[...document.querySelectorAll('input')].map(e => e.value)")


def test_the_same_address_both_times(page):
    assert _fill(page, "Permanent address") == ["12 Rose House", "Old Mill"] * 2


def test_not_where_it_is_somebody_elses(page):
    assert _fill(page, "Emergency contact")[2:] == ["", ""]
