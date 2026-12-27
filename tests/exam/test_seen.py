"""What real forms taught: a piece of a page, and what the reader must make of it. Each failed once."""
from __future__ import annotations

import pytest

from src.atsapply.forms.act import choose
from src.atsapply.forms.fill import role
from src.atsapply.forms.page import Page, norm
from .stage import launch

O = lambda *t: [{"text": x} for x in t]
HOME = ("Ernakulam", "Kerala", "Keralam", "India", "IND", "IN")

JOB = "<form><label>Full name <input></label><label>Email <input type=email></label><label>Resume <input type=file></label><button>Submit application</button></form>"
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
    "ticks of a cookie notice are no questions": ("<label>Name <input></label></form><div><p>We use cookies to make this site better.</p><label><input type=checkbox>Functional</label><label><input type=checkbox>Analytics</label><button>Accept all</button></div>", [("Name", "text", None)]),
    "a promise about cookies in the form itself stays": ("<label>Name <input></label><label><input type=checkbox>I agree to the privacy and cookie policy</label><button>Submit application</button>", [("Name", "text", None), ("I agree to the privacy and cookie policy", "tick", None)]),
    "only the job form, not its neighbours": ("<label>Email address <input type=email></label><button>Subscribe</button></form><label>Language <select><option>English<option>Deutsch</select></label>" + JOB + "<form><label>Name <input></label><label>Email <input type=email></label><label>Message <textarea></textarea></label><button>Send</button>", [("Full name", "text", None), ("Email", "text", None), ("Resume", "file", None)]),
    "an entry with its own Save beside the job form stays": (JOB[6:-7] + "</form><form><label>Job title <input></label><label>Company <input></label><button>Save</button>", [("Full name", "text", None), ("Email", "text", None), ("Resume", "file", None), ("Job title", "text", None), ("Company", "text", None)]),
    "a trap is never a box": ("<label>Name <input></label><div class='x-honeypot'><label>Phone <input></label></div><label>Leave this field empty <input></label>", [("Name", "text", None)]),
    "a name that tells what stands there is no question": ("<div><label>Date available</label><button type=button aria-haspopup=dialog aria-label='Pick a date'></button></div><div><b>Start date</b><input value='02/15/2027' aria-label='The current value is 02/15/2027.'></div>", [("Start date", "text", None)]),
    "the button that opens the calendar is no box of its own": ("<div><label for=d>Date available</label><div><input id=d placeholder='mm/dd/yyyy'><div><button type=button aria-haspopup=dialog aria-label='Pick a date'>D</button></div></div></div>", [("Date available", "date", None)]),
    "a list with its placeholder in its name": ("<div><button type=button aria-haspopup=listbox aria-label='State –Select–'>–Select–</button><p>Please make a selection.</p></div>", [("State", "list", None)]),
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


def test_a_line_kept_open_and_a_frame_that_never_loads_do_not_hold_it_up(page):
    import time
    from src.atsapply.forms.fill import Form
    html = "<!doctype html><form>" + "".join(f"<label>{q} <input name={q}></label>" for q in ("One", "Two", "Three")) + "</form><iframe src=/never width=300 height=200></iframe><script>fetch('/never2')</script>"
    page = page.context.browser.new_page()
    page.route("**/*", lambda r: None if "never" in r.request.url else r.fulfill(status=200, content_type="text/html", body=html))
    page.goto("http://t.test/", wait_until="commit")
    page.wait_for_selector("[name=Three]")
    f, t = Form(page, lambda q, k, o, x: "answer"), time.time()
    f.page()
    assert [r["filled"] for r in f.rows] == [True] * 3 and time.time() - t < 14
    page.close()


def test_what_vanished_is_not_filled(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><label>One <input></label><label>Two <input></label><label>Three <input onchange=\"setTimeout(()=>document.body.innerHTML='Sorry, an error occurred',50)\"></label></form>")
    f = Form(page, lambda q, k, o, x: "answer")
    f.page()
    assert not any(r["filled"] for r in f.rows)
    f.close()


def test_a_box_the_page_resets_is_not_filled(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><label>Phone number <input type=tel value='+91' oninput=\"clearTimeout(window.t);window.t=setTimeout(()=>this.value='+91',600)\"></label><label>City <input></label></form>")
    f = Form(page, lambda q, k, o, x: "9876543210" if "Phone" in q else "Kochi")
    f.page()
    assert [(r["question"], r["filled"]) for r in f.rows if r["question"] == "Phone number"] == [("Phone number", False)]
    f.close()
