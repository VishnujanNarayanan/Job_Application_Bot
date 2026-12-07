"""#278: plain words, the employer's own name and other acronyms' plurals are not skills."""

from __future__ import annotations

from src.parsing.employer import drop_employer
from src.state import registry
from src.state.vocabulary import scan


def _scan(text: str, *terms: str) -> list[str]:
    return scan(text, tuple((t, t.casefold()) for t in terms), admit=lambda t: True)


def test_another_acronyms_plural_is_not_the_term():
    assert _scan("Prepare SLDs (single line diagrams).", "SLDS") == []
    assert _scan("Build with SLDS components.", "SLDS") == ["SLDS"]


def test_employer_name_is_not_a_skill():
    assert drop_employer(["UiPath", "Python"], "UiPath Inc.", "UiPath is hiring. Python.") == ["Python"]
    assert drop_employer(["Express", "Java"], "American Express", "American Express is hiring. Java.") == ["Java"]


def test_a_skill_named_outside_the_employer_name_stays():
    text = "American Express is hiring. Java and Express needed."
    assert drop_employer(["Express", "Java"], "American Express", text) == ["Express", "Java"]
    assert drop_employer(["Oracle"], "Infosys", "Oracle needed.") == ["Oracle"]
    assert drop_employer(["Oracle"], None, "Oracle needed.") == ["Oracle"]


def _shown(term: str, text: str) -> bool:
    return registry.sense_shown(registry.load().entry(term), text)


def test_capitals_name_written_as_a_plain_word_is_not_shown():
    assert not _shown("SOLID", "Requirements\nSolid understanding of Java and Python.")
    assert _shown("SOLID", "Requirements\nApply SOLID design in Java and Python.")


def test_capitals_name_in_a_tool_list_still_counts():
    assert _shown("YARN", "Requirements\nnpm, Yarn, Webpack and Python.")
    assert not _shown("SOAR", "You will soar to new heights. Python required.")
