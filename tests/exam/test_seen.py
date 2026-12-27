"""What real forms taught: a piece of a page, and what the reader must make of it. Each failed once."""
from __future__ import annotations

import pytest

from src.atsapply.forms.act import choose
from src.atsapply.forms.fill import role
from src.atsapply.forms.page import Page, norm
from .stage import launch

O = lambda *t: [{"text": x} for x in t]
HOME = ("Ernakulam", "Kerala", "Keralam", "India", "IND", "IN")

# html -> [(question, kind, options or None)]
SEEN = {
    "a tick called only Yes takes the words above it": ("<div><div>Please confirm, you agree to the Privacy Policy.*</div><div><input type=checkbox id=a><label for=a>Yes</label></div></div>", [("Please confirm, you agree to the Privacy Policy. Yes", "tick", None)]),
    "a file box is not called by its rules": ("<h3>Resume</h3><div><p>Accepted file format: .pdf, .doc, .docx</p><input type=file></div>", [("Resume", "file", None)]),
    "a file box is not called by how a file is given": ("<h2>Resume *</h2><label>Choose a file or drop it here<input type=file></label>", [("Resume", "file", None)]),
    "the locked currency beside an amount is no box": ("<div><label>Expected Salary</label><input value=INR readonly aria-label='Expected Salary'><input aria-label='Expected Salary'></div>", [("Expected Salary", "text", None)]),
    "a question ends at its own heading": ("<h2>Experience</h2><h3>Work history</h3><div><button type=button>Add position</button></div><h3>Summary</h3><div><textarea></textarea></div>", [("Summary", "text", None)]),
    "the code in front of a phone number": ("<div><div role=combobox tabindex=0 aria-haspopup=listbox aria-label='Select country calling code: India (+91)'>+91</div><label>Phone number <input type=tel></label></div>", [("Phone country code", "list", None), ("Phone number", "text", None)]),
    "a question in the fieldset, answers by label": ("<fieldset><legend>Notice period?</legend><label><input type=radio name=n value=1>15 days</label><label><input type=radio name=n value=2>30 days</label></fieldset>", [("Notice period?", "choice", ["15 days", "30 days"])]),
    "two promises under one name stay two": ("<div><input type=checkbox name=c id=a><label for=a>I have read the privacy notice of this company</label></div><div><input type=checkbox name=c id=b><label for=b>I want to hear about other jobs at this company</label></div>", [("I have read the privacy notice of this company", "tick", None), ("I want to hear about other jobs at this company", "tick", None)]),
    "a box only a machine sees is left out": ("<label>Name <input></label><div style='position:absolute;left:-5000px'><label>Leave this empty <input name=hp></label></div><p style='display:none'><textarea></textarea></p>", [("Name", "text", None)]),
    "the first option asks the question": ("<select><option value=''>Select your gender</option><option>Woman</option><option>Man</option></select>", [("gender", "list", None)]),
}


@pytest.fixture(scope="module")
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = launch(p)
        yield b.new_page()
        b.close()


@pytest.mark.parametrize("name", SEEN)
def test_seen(page, name):
    html, want = SEEN[name]
    page.set_content(f"<!doctype html><form>{html}</form>")
    p = Page(page)
    got = [(b["question"], b["kind"], [o["text"] for o in b["options"]] if w[2] else None) for b, w in zip(p.boxes(), want)]
    assert got == want and len(p.boxes()) == len(want)
    p.close()


@pytest.mark.parametrize("items,want,home,hit", [
    (O("India", "British Indian Ocean Territory", "Dominica"), "India", (), "India"),
    (O("British Indian Ocean Territory", "Dominica"), "India", (), None),
    (O("Dominican Republic"), "Dominica", (), None),
    (O("No, I will not need it", "Yes"), "No", (), None),
    (O("Kochi, JPN", "Kochi, Ernākulam, Keralam, IND", "Kochi, Thrissur, Keralam, IND"), "Kochi", HOME, "Kochi, Ernākulam, Keralam, IND"),
    (O("Kochi, JPN", "Kochi, Ernākulam, Keralam, IND"), "Kochi", (), None),
    (O("🇮🇳 India", "🇮🇩 Indonesia"), "India", (), "🇮🇳 India"),
    ([{"text": "India", "off": True}], "India", (), None),
])
def test_choose(items, want, home, hit):
    assert (choose(items, want, home) or {}).get("text") == hit


@pytest.mark.parametrize("text,what", [
    ("Submit application", "submit"), ("Submit your application now", "submit"), ("Send", "submit"), ("Apply", "submit"), ("Submit a referral", "other"),
    ("Next", "next"), ("Save and continue", "next"), ("Continue", "next"), ("Save as draft", "other"), ("Apply with LinkedIn", "other"),
])
def test_role(text, what):
    assert role({"text": text, "label": "", "submits": True}) == what


def test_norm():
    assert norm("Ernākulam  – “x”") == 'ernakulam - "x"'
