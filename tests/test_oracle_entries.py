"""Entries an Oracle site makes from the resume itself: which are put right."""

import pytest

from src.atsapply.oracle import misread

SCHOOL = "University of Applied Data and Engineering Studies"


@pytest.mark.parametrize("kind, said, name, bad", [
    ("experience", "Unnamed Job Title Acme From No date provided to No date provided", "Acme", True),   # Pearson
    ("experience", "Data Engineer Acme From No date provided to No date provided", "Acme", True),
    ("experience", "Data Engineer Acme 06/2025", "Acme", False),
    ("experience", "Unnamed Job Title Other Co", "Acme", False),   # not the operator's job: left
    ("education", "Computer Science UADES Pune 12/2025", SCHOOL, True),   # Photon
    ("education", f"Computer Science {SCHOOL} (UADES) From No date provided to No date provided", SCHOOL, False),
    ("license", " Other Certification  Valid Through 10/01/2026", "", True),
    ("license", "Unnamed License Valid Through 10/01/2026 Fields to fix: 1", "", True),
    ("license", "AWS Cloud Practitioner Valid Through 10/01/2028", "", False),
    ("education", "Class XII Some School 2021", SCHOOL, False),
])
def test_an_entry_the_site_misread(kind, said, name, bad):
    assert misread(kind, said, name) is bad
