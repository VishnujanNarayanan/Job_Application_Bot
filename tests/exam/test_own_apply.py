""" "Apply with Acme" on Acme's own site is its Apply; with another company's name it is not (#444)."""
import pytest

from src.atsapply.forms.reach import ways


def button(text):
    return {"text": text, "label": "", "off": False, "sends": False, "link": False, "href": ""}


@pytest.mark.parametrize("text, at, taken", [
    ("Apply with Acme", "https://app.acme.so/jobs/1", True), ("Apply with Acme Jobs", "https://acmejobs.com/1", True),
    ("Apply with Acme", "https://jobs.other.com/1", False), ("Apply with LinkedIn", "https://www.linkedin.com/jobs/1", False),
    ("Apply with com", "https://app.acme.com/jobs/1", False)])
def test_whose_apply(text, at, taken):
    assert bool(ways([button("Log in"), button(text)], at)) == taken
