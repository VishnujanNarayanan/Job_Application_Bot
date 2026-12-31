"""Citizenship of a list of countries: an export control declaration, answered from the whole list (#443)."""
import pytest

from src.autofill.facts import Facts
from src.autofill.matcher import match_form

FACTS = Facts(values={"citizenship": "India", "country": "India"}, answers=[])
LONG = ("Armenia, Azerbaijan, Belarus, Burma (Myanmar), Cambodia, China(PRC), Cuba, Georgia, Hong Kong, Iran, Iraq, Kazakhstan, Kyrgyzstan, "
        "Laos, Libya, Macao (Macau), Moldova, Mongolia, Nicaragua, North Korea(DPRK), Russia, Sudan(Khartoum), Syria, {}Vietnam, or Yemen")
ASKED = ("For any of the countries listed below: • Are you a citizen or have a passport, or • Have dual citizenship status, or • Have been granted "
         "a permanent resident status, or • Have been granted refugee or asylum status? ")


def said(label):
    f = {"ref": "1", "label": label, "type": "select-one", "options": ["Select One", "YES", "NO"], "required": True}
    return match_form([f], FACTS, {"company": "Acme", "location": "Bengaluru, India"}, auto=True)[0].get("value")


@pytest.mark.parametrize("label, want", [
    (ASKED + LONG.format(""), "No"),              # HPE, 2026-12-29: cut at 300 characters, the job's country said Yes
    (ASKED + LONG.format("India, "), "Yes"),      # on the list, after the cut
    ("Are you a citizen of any of the countries listed: China, Russia, Belarus, Venezuela?", "No"),
    ("Are you a citizen or national of any of the following countries: Cuba, Iran, Syria?", "No"),
    ("Are you a citizen of any of the following countries: Nepal, Bhutan or India?", "Yes"),
    ("This role is in India. Are you a citizen of any of the following countries: Cuba, Iran, Syria?", "No"),
    ("Are you a citizen of India?", "Yes"), ("Are you a citizen of the United States?", "No"),
])
def test_the_list_decides(label, want):
    assert said(label) == want


def test_a_list_that_is_not_there_is_no_yes():
    assert said("Are you a citizen of any of the countries listed below?") != "Yes"
