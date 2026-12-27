"""The universal filler on real dropdown and calendar libraries (#444): each answer goes in and is read back."""
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "widgets"))
import behaviours  # noqa: E402
import libs  # noqa: E402

from src.atsapply import filler  # noqa: E402

pytest.importorskip("playwright.sync_api")
CASES = [(n, "Total years of experience", "5 years") for n in libs.LISTS] + [(n, "Earliest start date", "2027-02-05") for n in [*libs.DATES, *libs.NEW_DATES]]


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    from tests.e2e.harness import chromium_executable

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chromium_executable())
        yield b
        b.close()


def _open(browser, html):
    context = browser.new_context()
    libs.cached(context, Path(tempfile.gettempdir()) / "jab-widget-libs")
    page = context.new_page()
    page.set_default_timeout(4000)
    page.set_content("<!doctype html><body>" + html, wait_until="load", timeout=25000)
    end = time.monotonic() + 10
    while time.monotonic() < end and not filler.read(page):
        time.sleep(0.25)
    time.sleep(0.5)
    return page


@pytest.mark.parametrize("name,question,answer", CASES, ids=[c[0] for c in CASES])
def test_widget_takes_the_answer(browser, name, question, answer):
    page = _open(browser, {**libs.LISTS, **libs.DATES, **libs.NEW_DATES}[name].replace("QQ", question))
    boxes = [b for b in filler.read(page) if question in b["question"] or question in b.get("section", "")]
    assert len(boxes) == 1
    assert filler.fill(page, boxes[0], answer)
    page.close()


def test_an_answer_the_list_does_not_have_leaves_nothing(browser):
    page = _open(browser, libs.LISTS["own divs, no roles"].replace("QQ", "Total years of experience"))
    box = filler.read(page)[0]
    assert not filler.fill(page, box, "7 years")
    assert not any(o in page.locator("#b").inner_text() for o in libs.OPT)
    page.close()


@pytest.mark.parametrize("name", list(libs.CHOICES))
def test_choice_takes_the_answer(browser, name):
    """What the page itself holds afterwards, not only what the filler says."""
    html, answer, held = libs.CHOICES[name]
    page = _open(browser, html.replace("QQ", "Which of these apply to you?"))
    boxes = [b for b in filler.read(page) if "Which of these" in b["question"] or "Which of these" in b.get("section", "")]
    assert len(boxes) == 1
    assert filler.fill(page, boxes[0], answer)
    assert sorted(x.strip() for x in page.evaluate("() => " + held)) == sorted([answer] if isinstance(answer, str) else answer)
    page.close()


def test_a_dialling_code_shown_alone_is_the_answer(browser):
    """Greenhouse shows "+91", Zoho "(+91)", for "India +91"."""
    page = _open(browser, """<label id=q>Country</label><div role=combobox tabindex=0 aria-labelledby=q aria-haspopup=listbox onclick="l.hidden=false">(+1)</div>
<div id=l role=listbox hidden>""" + "".join(f"<div role=option onclick=\"document.querySelector('[role=combobox]').textContent='(+{c})';l.hidden=true\">{n} +{c}</div>"
                                             for n, c in (("Canada", 1), ("India", 91), ("Malta", 356))) + "</div>")
    box = filler.read(page)[0]
    assert filler.fill(page, box, "India +91")
    assert page.inner_text("[role=combobox]") == "(+91)"
    page.close()


def test_the_resume_goes_in_once(browser):
    """A box that shows the file's name afterwards reads as a new question (Zoho got it nine times, 2026-12-27)."""
    page = _open(browser, """<div id=w><span id=s>Resume *</span><input type=file onchange="s.textContent+=' Asha_Resume.pdf'"></div><label>City <input></label>""")
    sent = []

    def upload(box):
        sent.append(box["question"])
        page.set_input_files(f"[data-jf='{box['id']}']", {"name": "Asha_Resume.pdf", "mimeType": "application/pdf", "buffer": b"%PDF"})
        return True

    filler.fill_page(page, lambda *a: "Kochi", upload)
    assert len(sent) == 1
    page.close()


def test_a_captcha_named_only_by_its_label(browser):
    page = _open(browser, "<label>CAPTCHA * <input></label><label>City <input></label>")
    assert filler.captcha(page)
    page.close()


@pytest.mark.parametrize("version", ["18.5.3", "23.0.4", "25.3.1"])
def test_the_flag_beside_a_phone_number(browser, version):
    """intl-tel-input: the flag is a list of its own; the search box in its popup is not a question."""
    at = f"https://cdn.jsdelivr.net/npm/intl-tel-input@{version}/build"
    page = _open(browser, f"""<link rel=stylesheet href="{at}/css/intlTelInput.css"><label for=ph>Phone *</label><input id=ph type=tel required><p>Last</p>
<script src="{at}/js/intlTelInput.min.js"></script><script>window.tel=intlTelInput(ph,{{initialCountry:"us"}})</script>""")
    rows = filler.fill_page(page, lambda q, t, o, b: next(x for x in o if x.startswith("India")) if o else "98765 43210")
    assert [r["filled"] for r in rows] == [True, True]
    assert page.evaluate("() => tel.getSelectedCountryData().iso2") == "in"
    page.close()


def test_suggestions_that_come_late_are_waited_for(browser):
    """Typed words where a suggestion had to be picked look right and leave Next greyed out (Nagarro)."""
    page = _open(browser, """<label for=c>City *</label><input id=c autocomplete=off required><div id=l></div><button id=n disabled>Next</button><script>
c.onkeyup=()=>{clearTimeout(window.t);n.disabled=true;window.t=setTimeout(()=>{l.innerHTML='';for(const x of ['Kochi, Kerala, India','Kochi, Shikoku, Japan']){const d=document.createElement('div');d.textContent=x;d.style.cursor='pointer';d.onclick=()=>{c.value=x;l.innerHTML='';n.disabled=false};l.append(d)}},2500)}</script>""")
    filler.fill_page(page, lambda *a: "Kochi", home=("Kerala", "India"))
    assert page.input_value("#c") == "Kochi, Kerala, India" and page.is_enabled("#n")
    page.close()


PDF = {"name": "Asha_Resume.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"}


@pytest.mark.parametrize("name", list(behaviours.BEHAVIOURS))
def test_every_way_a_box_behaves(browser, name):
    """The page itself holds the answer afterwards, whatever the filler says."""
    _, html, answers, held, want = behaviours.BEHAVIOURS[name]

    def answer(question, _type, options, box):
        section = box.get("section") or ""
        said = f"{section} / {question} {section}".lower()
        value = next((v for words, v in answers.items() if words.lower() in said), None)
        return next((v for v in value if v in options), None if options else value[-1]) if isinstance(value, tuple) else value

    page = browser.new_page()
    page.set_default_timeout(4000)
    page.set_content("<!doctype html><body>" + html)
    form = filler.form_in(page)
    filler.fill_page(form, answer, lambda box: filler.upload(form, box, PDF), entries=("Work Experience 1",))
    assert page.evaluate("() => " + held) == want
    page.close()
