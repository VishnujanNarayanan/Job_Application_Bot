"""Another country than the job's is answered as it is, and no licence is claimed (HP, Regeneron, 2026-12-25)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form


def _ask(label, options=("Yes", "No"), location="Bengaluru, Karnataka"):
    facts = Facts(values={"country": "India", "city": "Kochi"})
    field = {"ref": "q", "label": label, "type": "combobox" if options else "text", "options": list(options)}
    return match_form([field], facts, {"company": "Acme", "location": location})[0].get("value")


@pytest.mark.parametrize("q", ["Are you located in US?", "Are you currently based in the United States?",
                               "Are you living in Singapore?", "Are you located in the U.S.?"])
def test_another_country_is_no(q):
    assert _ask(q) == "No"


@pytest.mark.parametrize("q", ["Are you based in Chennai?", "Are you located in India?", "Are you currently in Pune?",
                               "Are you based in India or the US?"])
def test_indian_places_stay_yes(q):
    assert _ask(q) == "Yes"


def test_the_jobs_own_country_stays_yes():
    assert _ask("Are you based in Singapore?", location="Singapore") == "Yes"


def test_no_country_for_a_licence_nobody_holds():
    q = ("If licensed in US, please provide the State in which you are licensed. If licensed outside the US, "
         "please provide the Country in which you are licensed")
    assert not _ask(q, options=())
    assert _ask("Country", options=()) == "India"
