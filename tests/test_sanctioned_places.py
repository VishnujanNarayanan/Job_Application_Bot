"""A sanctioned place is never "I'm based there: Yes" (Amazon, 2026-12-24)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

FACTS = {"country": "India", "city": "Kochi", "based_in_place": "Yes", "willing_to_relocate": "Yes"}


def _ask(q: str, context: str = "", answers=()):
    f = {"ref": "r", "label": q, "context": context or q, "type": "radio", "options": ["Yes", "No"], "required": True}
    d = match_form([f], Facts(values=dict(FACTS), answers=[dict(a) for a in answers]), {"company": "Amazon", "location": "Chennai, India"},
                   site="atoz.amazon.work", auto=True)[0]
    return d.get("value") if d["action"] in ("fill", "review") else None


@pytest.mark.parametrize("q", [
    "Are you living in or are you currently physically located in any of the sanctioned countries or regions?",
    "Are you located in any of the following countries or regions: Crimea, Cuba, Iran, North Korea, Syria?",
    "Are you currently based in an embargoed country?"])
def test_never_yes(q) -> None:
    assert _ask(q) != "Yes"


def test_the_places_may_be_named_only_in_the_note_below() -> None:
    assert _ask("Are you currently located in any of these countries?", "Countries: Cuba, Iran, North Korea, Syria") != "Yes"


def test_an_ordinary_place_is_still_yes() -> None:
    assert _ask("Are you currently based in Pune?") == "Yes"
