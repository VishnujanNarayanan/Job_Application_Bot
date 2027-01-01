"""The way to a job's form from pages that are none: a list of jobs, a job that was taken down, an enquiry form (#444)."""
import pytest

from src.atsapply.forms.reach import is_form, reach, taken_down
from tests.exam.test_seen import browser_, page  # noqa: F401

JOBS = """<!doctype html><h1>Careers</h1><label>Search jobs <input type=search></label>%s<footer>About</footer>"""
CARD = """<div class=card><h3>%s</h3><p>Full time</p><button type=button onclick="document.body.innerHTML='<h1>%s</h1><form><p><label>First name <input required></label></p><p><label>Email <input type=email required></label></p><p><label>Resume <input type=file required></label></p></form>'">Apply</button></div>"""


def _box(q, kind="text", **more):
    return {"question": q, "kind": kind, "input": "", "must": False, **more}


def test_the_apply_beside_the_job_is_pressed(page):
    page.set_content(JOBS % "".join(CARD % (t, t) for t in ("Data Analyst", "Senior Data Engineer", "Data Engineer", "Tester")))
    page, state = reach(page, title="Data Engineer")
    assert state == "form" and page.inner_text("h1") == "Data Engineer"


def test_without_its_title_none_is_pressed(page):
    page.set_content(JOBS % "".join(CARD % (t, t) for t in ("Data Analyst", "Tester", "Cook")))
    assert reach(page, title="Data Engineer")[1] == "no-apply"


def test_a_page_that_cannot_be_read_does_not_end_the_visit(page, monkeypatch):
    page.set_content(JOBS % CARD % ("Data Engineer", "Data Engineer"))

    def stuck(*a, **k):
        raise TimeoutError("busy")
    monkeypatch.setattr(page, "inner_text", stuck)
    assert reach(page)[1] == "form"


@pytest.mark.parametrize("now, down", [("https://acme.com/search/jobs", True), ("https://acme.com/en/jobs/1860860-data-engineer", False)])
def test_a_job_that_leads_to_the_search_is_taken_down(now, down):
    assert taken_down("https://acme.com/jobs/1860860-data-engineer", now, [_box("Search jobs by keyword")]) is down


def test_an_enquiry_is_no_application():
    asks = [_box("Your name"), _box("Email"), _box("Phone")]
    assert is_form(asks)
    assert not is_form([*asks, _box("What's your company name?")])
    assert is_form([*asks, _box("Current company name")]) and is_form([*asks, _box("Company name"), _box("Resume", "file")])
