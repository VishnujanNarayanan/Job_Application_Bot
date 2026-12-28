"""Questions about the education that no single box holds: which institute, which degrees, when."""

from datetime import date

import pytest

from src.autofill import matcher
from src.autofill.facts import Facts
from src.autofill.matcher import match_form

HELD = {"institution": "Some University, Pune", "degree": "B.Tech", "degree_full": "B.Tech in Computer Science", "field": "Computer Science",
        "score": "", "start": (2021, 8), "end": (2025, 4)}
FACTS = Facts(values={"degree": "B.Tech", "degree_full": HELD["degree_full"], "university": HELD["institution"], "graduation_year": "2025",
                      "start_date": "15 days", "_education": [HELD], "_certificates": ["NPTEL Python (IIT Madras)"]}, answers=[])
YN = ("Yes", "No")


def said(label, options=()):
    f = {"ref": "1", "label": label, "type": "radio" if options else "text", "options": list(options), "required": True}
    return match_form([f], FACTS, {"company": "Acme"}, auto=True)[0].get("value")


@pytest.mark.parametrize("label, want", [
    ("Do you have a degree from IIT?", "No"), ("Are you an IIT graduate?", "No"), ("Are you from a tier 1 college (IIT/NIT/BITS)?", "No"),
    ("Do you have a certificate from IIT?", "Yes"), ("Do you have a certificate from IIM?", "No"),
    ("Do you have a master's degree?", "No"), ("Do you have an M.Tech, MCA or MBA?", "No"), ("Do you hold a PhD?", "No"),
    ("Do you have a bachelor's degree?", "Yes"), ("Have you completed the following level of education: Bachelor's Degree?", "Yes"),
    ("Did you graduate in 2026?", "No"), ("Did you graduate in 2025?", "Yes"),
])
def test_yes_or_no(label, want):
    assert said(label, YN) == want


@pytest.mark.parametrize("label, want", [
    ("Education start year", "2021"), ("Education end year", "2025"), ("College start date", "1 August 2021"), ("When did you start your degree?", "1 August 2021"),
    ("Graduation year", "2025"), ("Batch", "2025"), ("Describe a batch or streaming data pipeline you built and what your role was", None),
    ("Have you built production data pipelines (batch or real-time)? Tell us", None),
])
def test_when(label, want):
    assert said(label) == want


def test_how_long_ago():
    f = {"options": ["Less than 1 year ago", "1–2 years ago", "2–3 years ago", "More than 3 years ago"]}
    ask = lambda day: matcher._education_answer("When did you graduate?", f, FACTS.values, day).text  # noqa: E731
    assert [ask(date(2025, 12, 1)), ask(date(2026, 12, 28)), ask(date(2027, 6, 1)), ask(date(2029, 1, 1))] == f["options"]


def test_one_degree_is_no_dual_degree():
    assert said("Highest qualification", ["B Tech/ B.E.Engg/ M Tech Dual Degree", "Engineering Graduate", "Law Graduate"]) == "Engineering Graduate"
