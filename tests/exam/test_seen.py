"""What real forms taught: a piece of a page, and what the reader must make of it. Each failed once."""
from __future__ import annotations

from pathlib import Path
import pytest

from src.atsapply.forms.act import choose
from src.atsapply.forms.fill import role
from src.atsapply.forms.page import Page, norm
from .stage import launch

O = lambda *t: [{"text": x} for x in t]
HOME = ("Tumakuru", "Karnataka", "Karnātaka", "India", "IND", "IN")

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
    "a label that names a whole group beats the heading of its section": ("<fieldset><legend style='position:absolute;width:1px;height:1px;overflow:hidden'>More questions</legend><label for=g>Do you know anybody here?</label><div role=radiogroup id=g aria-labelledby=gone><input type=radio name=k id=y aria-label='Yes, Do you know anybody here?'><label for=y>Yes</label><input type=radio name=k id=n aria-label='No, Do you know anybody here?'><label for=n>No</label></div></fieldset>", [("Do you know anybody here?", "choice", None)]),
    "the switch of a menu asks nothing": ("<div style='height:80px'><input type=checkbox id=m style='display:none'><nav><a href='#a'>Company website</a></nav></div><label>Name <input></label>", [("Name", "text", None)]),
    "the line that shows the name of a file is the file box": ("<div><label><p>Resume<span>*</span></p></label><div><div><input type=file style='display:none'><div><input readonly tabindex=-1 placeholder='Select the attachment'></div></div><div role=button>Browse</div></div></div><label>Name <input></label>", [("Resume", "file", None), ("Name", "text", None)]),
    "a tick is called by the words behind it, not by the buttons below": ("<label>Name <input></label><div><div style='display:flex'><button type=button role=checkbox aria-checked=false style='width:20px;height:20px'></button><input type=checkbox aria-hidden=true tabindex=-1 style='position:absolute;opacity:0'><span>I agree to the <a href='#t'>terms</a></span></div><button>Apply now</button><button type=button>Cancel</button></div>", [("Name", "text", None), ("I agree to the terms", "tick", None)]),
    "the search line in a closed list of codes is not the box, its button is": ("<div><div><button type=button aria-expanded=false aria-haspopup=dialog aria-controls=dd aria-label='Change country, selected India (+91)' title=India><span style='display:block;width:20px;height:14px'></span></button><div id=dd role=dialog style='display:none'><input type=search role=combobox aria-label=Search aria-controls=ll aria-expanded=true><ul id=ll role=listbox><li role=option>Iran (+98)</li><li role=option>India (+91)</li></ul></div></div><input type=tel aria-label='Mobile No.'></div>", [("Phone country code", "list", None), ("Mobile No.", "text", None)]),
    "a button to choose files is no list": ("<label>Name <input></label><div><p>Upload CV</p><div>Drop files here or</div><button type=button>Select files</button><input type=file style='display:none'></div>", [("Name", "text", None), ("Upload CV", "file", None)]),
    "a group dressed as one tick is a group": ("<p>Required services:</p><div role=checkbox tabindex=0><label><input type=checkbox name=a>Mail</label><label><input type=checkbox name=a>Box</label><label><input type=checkbox name=a>Link</label></div>", [("Required services", "checks", ["Mail", "Box", "Link"])]),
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
def browser_():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            b = launch(p)
        except Exception:  # noqa: BLE001 - no browser on this machine
            pytest.skip("no browser")
        yield b
        b.close()


@pytest.fixture
def page(browser_):
    g = browser_.new_page()  # its own for each test: names one page gives stay in its window
    yield g
    g.close()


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
    (O("Tiptur, JPN", "Tiptur, Tumakūru, Karnataka, IND", "Tiptur, Mandya, Karnataka, IND"), "Tiptur", HOME, "Tiptur, Tumakūru, Karnataka, IND"),
    (O("Tiptur, JPN", "Tiptur, Tumakūru, Karnataka, IND"), "Tiptur", (), None),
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
    assert norm("Tumakūru  – “x”") == 'tumakuru - "x"'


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
    f = Form(page, lambda q, k, o, x: "9876543210" if "Phone" in q else "Tiptur")
    f.page()
    assert [(r["question"], r["filled"]) for r in f.rows if r["question"] == "Phone number"] == [("Phone number", False)]
    f.close()


WINDOW = """<!doctype html><form><label>Resume <input type=file id=f></label><p id=n></p></form><script>
window.yes = 0; f.onchange = () => { const name = f.files[0].name; f.value = ''; const d = document.createElement('div'); d.setAttribute('role', 'dialog'); d.style = 'position:fixed;top:40px;left:40px;width:400px';
d.innerHTML = '<p>%s</p><button>Cancel</button><button>Confirm</button>'; document.body.append(d); d.lastChild.onclick = () => { window.yes = 1; d.remove(); n.textContent = name; }; };</script>"""


@pytest.mark.parametrize("words,done", [
    ("Please confirm, you agree to the Privacy Policy.", True),
    ("Please confirm you agree to the Privacy Policy and to receive marketing messages.", False),
    ("Please confirm that you want to replace your resume.", False),
])
def test_an_upload_that_waits_for_a_yes_to_the_privacy_notice(page, tmp_path, words, done):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content(WINDOW % words)
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [r["filled"] for r in f.rows if r["kind"] == "file"] == [done] and bool(page.evaluate("window.yes")) == done
    f.close()


def test_a_list_that_shows_its_pick_late(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label for=c>Country code</label><div><input id=c role=combobox aria-controls=l readonly><ul id=l role=listbox hidden style='position:absolute'><li role=option>Iran</li><li role=option>India</li></ul></div></form><script>
c.onclick = () => l.hidden = false; for (const o of l.children) o.onclick = () => { l.hidden = true; setTimeout(() => c.value = o.textContent, 900); };</script>""")
    f = Form(page, lambda *a: "India")
    f.page()
    assert [r["filled"] for r in f.rows] == [True] and page.evaluate("c.value") == "India"
    f.close()


def test_a_frame_that_gives_no_answer_is_left_out(page):
    """Asked anything, such a frame keeps the asker waiting for ever."""
    import time

    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html><label>Email <input></label><iframe style='width:300px;height:200px' srcdoc='<label>City <input></label>'></iframe>")
    page.wait_for_timeout(200)
    p = Page(page)
    assert [b["question"] for b in p.boxes()] == ["Email", "City"]
    stuck = page.frames[1]
    stuck.evaluate("() => { window.requestAnimationFrame = () => 0; }")
    real, stuck.wait_for_function = stuck.wait_for_function, lambda *a, **k: real("() => new Promise(() => 0)", timeout=k["timeout"])
    start = time.time()
    assert [b["question"] for b in p.boxes()] == ["Email"] and [b["question"] for b in p.boxes()] == ["Email"]
    assert time.time() - start < 2.5
    p.close()


def test_a_day_the_page_writes_its_own_way_still_stands(page):
    from src.atsapply.forms.fill import Form
    f = Form(page, lambda *a: None)
    row, box = {"answer": "2027-02-03", "stood": "03/02/2027"}, {"kind": "text", "key": (0, "d", 1), "held": "03/02/2027"}
    assert not f.moved(row, box) and f.moved(row, {**box, "held": "05/06/2027"})
    f.close()


LIST = """<!doctype html><form><div class=f><label for=c>%s</label><div class=w><input id=c role=combobox aria-controls=l aria-expanded=false readonly placeholder=Select><ul id=l role=listbox hidden style='position:absolute'>%s</ul></div>%s</div></form><script>
var show = x => { l.hidden = !x; c.setAttribute('aria-expanded', x); }; c.onclick = () => show(1); c.onkeydown = e => e.key === 'Escape' && show(0); for (const o of l.children) o.onclick = () => { show(0); %s };</script>"""


def test_a_pick_that_is_lost_when_the_box_is_left_too_soon(page):
    from src.atsapply.forms.fill import Form
    page.set_content(LIST % ("Gender", "<li role=option>Male</li><li role=option>Female</li>", "", "c.focus(); const t = setTimeout(() => c.value = o.textContent, 500); c.onblur = () => clearTimeout(t);"))
    f = Form(page, lambda *a: "Female")
    f.page()
    assert [r["filled"] for r in f.rows] == [True] and page.evaluate("c.value") == "Female"
    f.close()


def test_help_under_a_list_is_not_its_pick(page):
    from src.atsapply.forms.fill import Form
    page.set_content(LIST % ("Where do you want to work?", "<li role=option>Remote</li><li role=option>Onsite</li>", "<div><p>Onsite</p></div>", "c.value = o.textContent;"))
    f = Form(page, lambda *a: "Onsite")
    assert f.p.boxes()[0]["held"] == ""
    f.page()
    assert [r["filled"] for r in f.rows] == [True] and page.evaluate("c.value") == "Onsite"
    f.close()


def test_a_list_that_ignores_a_press_right_after_it_opens(page):
    from src.atsapply.forms.fill import Form
    page.set_content(LIST % ("Shift", "<li role=option>Day</li><li role=option>Night</li>", "", "if (Date.now() - window.at < 500) return; c.value = o.textContent;"))
    page.evaluate("() => c.addEventListener('click', () => window.at = Date.now())")
    f = Form(page, lambda *a: "Night")
    f.page()
    assert [r["filled"] for r in f.rows] == [True] and page.evaluate("c.value") == "Night"
    f.close()


def test_a_list_changed_by_a_later_answer_is_not_called_filled(page):
    """A number typed without its country's code can make a page pick another country."""
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><label>Country <select id=s><option>Select<option>India<option>Iran</select></label><label>Phone <input type=tel id=t></label></form>")
    page.evaluate("() => { t.oninput = () => { if (t.value.startsWith('98')) s.value = 'Iran'; }; s.onchange = () => { if (s.value === 'India') setTimeout(() => s.value = 'Iran', 300); }; }")
    f = Form(page, lambda q, *a: "India" if q == "Country" else "9876543210")
    f.page()
    assert page.evaluate("s.value") == "India" or not next(r for r in f.rows if r["question"] == "Country")["filled"]
    f.close()


def test_a_button_whose_words_come_through_a_slot(page):
    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html><x-b>Next</x-b><x-c>Submit <b>now</b></x-c><script>for (const n of ['x-b', 'x-c']) customElements.get(n) || customElements.define(n, class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'open'}).innerHTML = '<button><span><slot></slot></span></button>'; } });</script>")
    p = Page(page)
    assert [b["text"] for b in p.gather("buttons")] == ["Next", "Submit now"]
    p.close()


def test_the_bubble_that_explains_a_box_is_no_list(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label for=c>Date of Birth</label><div style='width:300px'><input id=c onkeydown='return event.key === "Tab"'><button type=button id=o aria-label='Open calendar'><svg width=10 height=10></svg></button></div></form><script>
c.onfocus = () => { const t = document.createElement('div'); t.className = 'x-tooltip'; t.id = 'tip'; t.style = 'position:absolute;top:60px;left:20px'; t.innerHTML = '<div>Select date from the picker</div>'; document.body.append(t); }; c.onblur = () => document.getElementById('tip')?.remove();
o.onclick = () => { const d = document.createElement('div'); d.setAttribute('role', 'dialog'); d.style = 'position:absolute;top:60px;left:20px'; d.innerHTML = '<b>May 2001</b><table><tr>' + [...Array(31)].map((_, i) => '<td><button type=button>' + (i + 1) + '</button></td>' + (i % 7 === 6 ? '</tr><tr>' : '')).join('') + '</tr></table>';
document.body.append(d); d.onclick = e => { if (e.target.localName === 'button') { c.value = '5/' + e.target.textContent + '/2001'; d.remove(); } }; };</script>""")
    f = Form(page, lambda *a: "2001-05-17")
    f.page()
    assert page.evaluate("c.value") == "5/17/2001" and [r["filled"] for r in f.rows] == [True]
    f.close()


def test_a_list_keeps_its_question_once_its_pick_stands_in_it(page):
    """The pick is drawn between the question and the line: it is not what is asked."""
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><form><div><label>Country</label><div><div id=k style='border:1px solid;display:flex;width:300px;height:36px'><div id=v style='display:grid;width:280px'><div id=s style='grid-area:1/1/2/3'>Country</div><div style='grid-area:1/1/2/3'><input role=combobox aria-expanded=false style='border:0;width:20px'></div></div></div></div></div><label>City <input></label></form>""")
    p = Page(page)
    assert [b["question"] for b in p.boxes()] == ["Country", "City"]
    page.evaluate("() => { s.textContent = 'Haiti'; }")
    assert [(b["question"], b["held"]) for b in p.boxes()] == [("Country", "Haiti"), ("City", "")]
    p.close()


def test_a_box_that_takes_the_name_of_its_answer_is_not_asked_again(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><label id=l for=c>Country</label><input id=c onchange='l.textContent = c.value'></form>")
    asked = []
    f = Form(page, lambda q, *a: asked.append(q) or "Kenya")
    f.page()
    assert set(asked) == {"Country"} and [(r["question"], r["filled"]) for r in f.rows] == [("Country", True)]
    f.close()


def test_a_tick_that_lies_under_its_own_label(page):
    from src.atsapply.forms.fill import Form
    row = "<span style='position:relative;display:inline-block;width:200px;height:50px'><input type=%s name=%s id=%s style='position:absolute;inset:0;width:200px;height:50px;margin:0'><label for=%s style='position:absolute;inset:0;background:#fff'>%s</label></span>"
    page.set_content("<!doctype html><form><fieldset><legend>Are you 18?</legend>" + row % ("radio", "a", "y", "y", "Yes") + row % ("radio", "a", "n", "n", "No") + "</fieldset><p>" + row % ("checkbox", "t", "t", "t", "I agree to the <a href='/terms'>terms</a>") + "</p></form>")
    f = Form(page, lambda q, k, *a: "No" if "18" in q else True)
    f.page()
    assert page.evaluate("[y.checked, n.checked, t.checked]") == [False, True, True] and all(r["filled"] for r in f.rows)
    f.close()


def test_the_privacy_window_that_comes_after_the_name_is_shown(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("""<!doctype html><form><label>Resume <input type=file id=f></label><p id=n></p><label>City <input id=c></label></form><script>
f.onchange = () => { n.textContent = f.files[0].name; setTimeout(() => { const d = document.createElement('div'); d.setAttribute('role', 'dialog'); d.style = 'position:fixed;inset:0;background:#fff'; d.innerHTML = '<p>Please confirm you agree to the Privacy Policy.</p><button>Cancel</button><button>Confirm</button>'; document.body.append(d); d.lastChild.onclick = () => d.remove(); }, 500); };</script>""")
    f = Form(page, lambda *a: "Tiptur", upload=str(cv))
    f.page()
    assert not page.query_selector("[role=dialog]") and page.evaluate("c.value") == "Tiptur" and all(r["filled"] for r in f.rows)
    f.close()


def test_a_number_that_lost_its_countrys_code_in_a_plain_line(page):
    from src.atsapply.forms.act import Hand
    h = Hand.__new__(Hand)
    assert h.same_text({"input": "text"}, "9876543210", "+919876543210") and not h.same_text({"input": "text"}, "9876543211", "+919876543210")


def test_a_far_off_year_by_the_heading_of_the_calendar(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label for=c>Date of Birth</label><div style='width:300px'><input id=c readonly></div></form><script>
const M = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC']; let y = 2026, m = 11, from = 2016, view = 'd', n = 0; window.count = () => n;
const w = document.createElement('div'); w.setAttribute('role', 'dialog'); w.hidden = true; w.style = 'position:absolute;top:60px;left:20px;background:#fff;width:320px'; document.body.append(w);
const b = (t, f, l) => { const e = document.createElement('button'); e.type = 'button'; e.textContent = t; if (l) e.setAttribute('aria-label', l); e.onclick = () => { n++; f(); draw(); }; w.append(e); };
const step = k => { if (view === 'y') from += k * 24; else { m += k; if (m < 0) { m = 11; y--; } if (m > 11) { m = 0; y++; } } };
function draw() { w.innerHTML = ''; b(view === 'd' ? M[m] + ' ' + y : view === 'y' ? from + ' – ' + (from + 23) : '' + y, () => view = view === 'd' ? 'y' : 'd', 'Choose month and year'); b('', () => step(-1), 'Previous'); b('', () => step(1), 'Next');
if (view === 'd') for (let i = 1; i <= new Date(y, m + 1, 0).getDate(); i++) b(i, () => { c.value = i + ' ' + M[m] + ' ' + y; w.hidden = true; }); if (view === 'y') for (let i = from; i < from + 24; i++) b(i, () => { y = i; view = 'm'; }); if (view === 'm') M.forEach((t, i) => b(t, () => { m = i; view = 'd'; })); }
c.onclick = () => { draw(); w.hidden = false; }; document.onkeydown = e => { if (e.key === 'Escape') w.hidden = true; };</script>""")
    f = Form(page, lambda *a: "2001-05-17")
    f.page()
    assert page.evaluate("c.value") == "17 MAY 2001" and [r["filled"] for r in f.rows] == [True] and page.evaluate("count()") < 12
    f.close()


@pytest.mark.parametrize("cls", ["error", "note"])
def test_a_refused_answer_is_not_filled_when_the_box_takes_the_refusal_into_its_name(page, cls):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><form><label>Contact number <span class='{cls}' id=m></span><input id=c type=tel></label></form><script>c.oninput = c.onblur = () => {{ if (c.value) {{ c.setAttribute('aria-invalid', 'true'); m.textContent = 'Please enter a valid number.'; }} }};</script>")
    f = Form(page, lambda *a: "+91 9876543210")
    f.page()
    assert [(r["question"], r["filled"]) for r in f.rows] == [("Contact number", False)]
    f.close()


def test_a_list_of_dialling_codes_is_asked_as_one_whatever_it_is_called(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><label>Phone <button type=button id=k aria-haspopup=listbox aria-label=Phone>Select</button></label><ul id=l role=listbox hidden style='position:absolute'>" + "".join(f"<li role=option>{x}</li>" for x in ("Albania+355", "India+91", "Iran+98", "Kenya+254", "Peru+51")) + "</ul><label>City <input></label></form><script>k.onclick = () => l.hidden = false; document.onkeydown = e => e.key === 'Escape' && (l.hidden = true); for (const o of l.children) o.onclick = () => { k.textContent = o.textContent; l.hidden = true; };</script>")
    asked = []
    f = Form(page, lambda q, t, o, b: asked.append(q) or ("India+91" if q == "Phone country code" else None))
    f.page()
    assert "Phone country code" in asked and page.evaluate("k.textContent") == "India+91" and f.rows[0]["filled"]
    f.close()


def test_a_slow_upload_is_waited_for_while_it_shows_progress(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("""<!doctype html><form><label>Resume <input type=file id=f></label><p id=n></p></form><script>
f.onchange = () => { const name = f.files[0].name; f.value = ''; n.innerHTML = '<div role=progressbar style="width:200px;height:8px"></div>'; setTimeout(() => n.textContent = name, 6000); };</script>""")
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [r["filled"] for r in f.rows if r["kind"] == "file"] == [True]
    f.close()


def test_words_for_a_screen_reader_are_no_options(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><div style='position:relative'><span style='position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0px,0px,0px,0px)'><span id=v style='white-space:nowrap'></span></span></div>" + (LIST % ("Shift", "<li role=option>Day</li><li role=option>Night</li>", "", "c.value = o.textContent; v.textContent = 'option ' + o.textContent + ', selected.';")).replace("<!doctype html><form>", ""))
    f = Form(page, lambda *a: "Night")
    f.page()
    assert f.rows[0]["options"] == ["Day", "Night"] and f.rows[0]["filled"]
    x = f.p.boxes()[0]
    page.evaluate("v.textContent = ''")
    f.p.js(x["frame"], "S => S.mark()")
    page.evaluate("v.textContent = 'option Night, selected.'")
    assert not f.hand.popup(x)["open"]
    f.close()


def test_a_box_taken_away_by_a_later_answer_is_not_filled(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><p id=p><label>State <input></label></p><label>Country <input id=c></label><label>City <input></label></form><script>c.onchange = () => p.remove();</script>")
    f = Form(page, lambda *a: "India")
    f.page()
    assert [(r["question"], r["filled"], r["why"]) for r in f.rows] == [("State", False, "gone"), ("Country", True, ""), ("City", True, "")]
    f.close()


def test_a_box_that_formats_while_one_types(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label>Telephone <input id=c></label></form><script>
let at = 0; c.oninput = () => { const d = c.value.replace(/\\D/g, '').slice(0, 10); c.value = d.length > 6 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : d.length > 3 ? `(${d.slice(0, 3)}) ${d.slice(3)}` : d; const n = c.value.length; c.setSelectionRange(0, 0); setTimeout(() => c.setSelectionRange(n, n), 25); };</script>""")
    f = Form(page, lambda *a: "+91 9876543210")
    f.page()
    assert page.evaluate("c.value") == "(987) 654-3210" and f.rows[0]["filled"]
    f.close()


def test_picks_that_stand_on_a_line_of_their_own_in_the_box(page):
    from src.atsapply.forms.page import Page
    chip = "<div style='display:flex'><div>{}</div><div role=button aria-label='Remove {}'>x</div></div>"
    page.set_content("<!doctype html><form><label id=l>Roles</label><div style='border:1px solid;width:400px'><div>" + chip.format("Agent", "Agent") + chip.format("Broker", "Broker") + "<div style='width:380px;height:30px'><input role=combobox aria-labelledby=l aria-expanded=false style='border:0;width:8px'></div></div></div><p>Pick all that fit</p></form>")
    p = Page(page)
    assert [b["held"] for b in p.boxes()] == ["Agent; Broker"]
    p.close()


def test_a_drawn_tick_without_a_label(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><div style='width:900px'><input type=checkbox id=c aria-labelledby=w style='position:absolute;opacity:0;width:0;height:0'><div id=w style='display:flex'><span id=s aria-hidden=true style='pointer-events:none;width:20px;height:20px;border:1px solid'></span><div>I agree to the <a href='#x'>Privacy Policy</a></div></div><div role=alert style='min-height:24px'></div></div></form><script>w.onclick = e => { if (e.target.localName !== 'a') c.checked = !c.checked; };</script>""")
    f = Form(page, lambda *a: True)
    f.page()
    assert page.evaluate("c.checked") and [r["filled"] for r in f.rows] == [True]
    f.close()


@pytest.mark.parametrize("must,sticks,done", [("", "", True), (" required", "", False), ("", " onclick='return false'", False)])
def test_a_ticked_offer_in_the_privacy_window_is_cleared_first(page, tmp_path, must, sticks, done):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content((WINDOW % f"By clicking you consent to the Privacy Policy.</p><label><input type=checkbox id=o checked{must}{sticks.replace(chr(39), chr(34))}>I agree to receiving job recommendations by email</label><p>").replace("window.yes = 1", "window.yes = 1; window.offer = o.checked"))
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [r["filled"] for r in f.rows if r["kind"] == "file"] == [done] and bool(page.evaluate("window.yes")) == done and not page.evaluate("window.offer")
    f.close()


def test_a_file_whose_name_stands_in_a_line_of_its_own(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("<!doctype html><form><div><label>Resume *</label><div><input type=file id=f style='display:none'><input readonly id=n></div></div></form><script>f.onchange = () => { n.value = f.files[0].name; f.value = ''; };</script>")
    f = Form(page, lambda *a: "Test", upload=str(cv))
    f.page()
    assert [(r["kind"], r["filled"]) for r in f.rows] == [("file", True)]
    f.close()


@pytest.mark.parametrize("more,done", [("We look at what you send with a program. " * 90, True), ("The company will provide job recommendations to you, which will be displayed on the platform. " * 9, True), ("You also get marketing messages. " * 9, False)])
def test_a_long_privacy_window_and_one_that_is_not_agreed_to_goes_away(page, tmp_path, more, done):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content((WINDOW % ("<span style='display:block;height:200px;overflow:auto'>Please confirm you agree to the Privacy Policy. " + more + "</span>").replace("'", '"')).replace("d.lastChild.onclick", "d.children[1].onclick = () => d.remove(); d.lastChild.onclick"))
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [r["filled"] for r in f.rows if r["kind"] == "file"] == [done] and bool(page.evaluate("window.yes")) == done and not page.locator("[role=dialog]").count()
    f.close()


def test_a_calendar_whose_heading_stood_there_before_its_days(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label>Earliest start date? <input id=c></label></form><div id=p style='display:none;position:absolute;top:60px'><div><a id=b title=Prev>Prev</a> <a id=n title=Next>Next</a> <b id=h></b></div><div id=g></div></div><script>
let m = 11, y = 2026; const N = ['January','February','March','April','May','June','July','August','September','October','November','December'];
const draw = () => { h.textContent = N[m] + ' ' + y; const k = new Date(y, m + 1, 0).getDate(); let t = '<table><tr>'; for (let d = 1; d <= k; d++) t += `<td><a href="#" onclick="c.value='${m + 1}/${d}/${y}';p.style.display='none';return false">${d}</a></td>` + (d % 7 ? '' : '</tr><tr>'); g.innerHTML = t + '</tr></table>'; };
n.onclick = () => { m++; if (m > 11) { m = 0; y++; } draw(); }; b.onclick = () => { m--; if (m < 0) { m = 11; y--; } draw(); };
c.onfocus = c.onclick = () => { draw(); p.style.display = 'block'; }; c.onkeydown = e => { if (e.key === 'Tab') p.style.display = 'none'; else if (e.key !== 'Escape') e.preventDefault(); };</script>""")
    f = Form(page, lambda *a: "2027-02-15")
    f.p.boxes()
    page.evaluate("c.focus()")
    f.page()
    assert page.evaluate("c.value") == "2/15/2027" and f.rows[0]["filled"]
    f.close()


def test_no_answer_is_no_answer_and_a_captcha_is_no_question(page):
    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html><form><label>Can you work here? <select><option>-- No answer --<option>Yes<option>No</select></label><div>Human check<div style='width:300px;height:70px'><textarea name=g-recaptcha-response style='display:none'></textarea></div></div></form>")
    p = Page(page)
    assert [(b["question"], b["held"]) for b in p.boxes()] == [("Can you work here?", "")]
    p.close()


def test_a_tick_that_lies_unseen_on_its_label(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><div style='position:relative;width:500px;height:30px'><label for=c style='display:block;width:500px;height:30px'>Allow us to process your personal information</label><input type=checkbox id=c style='position:absolute;left:0;top:0;width:500px;height:30px;margin:0;opacity:0'></div></form>")
    f = Form(page, lambda *a: True)
    f.page()
    assert page.evaluate("c.checked") and f.rows[0]["filled"]
    f.close()


@pytest.mark.parametrize("head,second", [("My information", "Tiptur"), ("Emergency contact", ""), ("Previous employer", ""), ("Preferred name", "Tiptur")])
def test_the_same_question_twice_is_answered_twice_only_for_the_person(page, head, second):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><form><h2>Contact information</h2><label>City <input id=a></label><h2>{head}</h2><label>City <input id=b></label></form>")
    f = Form(page, lambda *a: "Tiptur")
    f.page()
    assert page.evaluate("b.value") == second and page.evaluate("a.value") == ("Tiptur" if second else "")
    f.close()


def test_an_announcement_while_one_types_is_no_list(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label>First name <input id=c></label></form><div id=a style='display:none;position:fixed;right:20px;bottom:20px;width:260px'><div style='cursor:pointer'>Just announced</div><div style='cursor:pointer'>Book an appointment</div><div style='cursor:pointer'>Better together</div></div><script>c.oninput = () => a.style.display = 'block';</script>""")
    f = Form(page, lambda *a: "Asha")
    f.page()
    assert page.evaluate("c.value") == "Asha" and f.rows[0]["filled"] and f.rows[0]["kind"] == "text"
    f.close()


@pytest.mark.parametrize("open_", [False, True])
def test_a_calendar_with_a_year_to_type(page, open_):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><form><label>Date of birth <input id=c readonly></label></form><div id=p style='display:none;position:absolute;top:60px'><select id=s></select><input id=u type=number><div id=g></div></div><script>
let m = 11, y = 2026; const N = ['January','February','March','April','May','June','July','August','September','October','November','December']; s.innerHTML = N.map(x => `<option>${x}</option>`).join('');
const draw = () => { s.selectedIndex = m; u.value = y; const k = new Date(y, m + 1, 0).getDate(); let t = '<table><tr>'; for (let d = 1; d <= k; d++) t += `<td role=button onclick="c.value='${m + 1}/${d}/${y}';p.style.display='none'">${d}</td>` + (d % 7 ? '' : '</tr><tr>'); g.innerHTML = t + '</tr></table>'; };
s.onchange = () => { m = s.selectedIndex; draw(); }; u.onkeyup = () => { if (u.value.length == 4) { y = +u.value; draw(); } }; c.onclick = () => { draw(); p.style.display = 'block'; };</script>""")
    if open_:
        page.evaluate("c.onfocus = c.onclick; c.focus()")
    f = Form(page, lambda *a: "2000-05-09" if "birth" in a[0] else None)
    f.page()
    assert page.evaluate("c.value") == "5/9/2000" and f.rows[0]["filled"]
    f.close()


def test_a_box_scrolled_away_inside_a_window_is_still_there(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><body style='margin:0'><div style='position:fixed;inset:0;overflow:auto'><form><label>First name <input id=a></label><div style='height:2500px'></div><label>City <input id=b></label></form></div>")
    f = Form(page, lambda *a: "Asha")
    f.page()
    page.evaluate("b.scrollIntoView()")
    f.settle(0)
    assert [(r["question"], r["filled"], r["why"]) for r in f.rows] == [("First name", True, ""), ("City", True, "")]
    f.close()


def test_a_file_named_only_once_it_has_arrived(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Test_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("<!doctype html><form><label>Resume <input type=file id=c></label><p id=o></p></form><script>c.onchange = () => { const n = c.files[0].name; c.value = ''; setTimeout(() => o.textContent = n, 7000); };</script>")
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert f.rows[0]["filled"] and page.evaluate("o.textContent") == cv.name
    f.close()


def test_ticks_in_a_dress_that_never_says_ticked(page):
    from src.atsapply.forms.fill import Form
    li = "".join(f"<li role=checkbox><label for=x{i}><input type=checkbox id=x{i} name=s value={v}><span>{v}</span></label></li>" for i, v in enumerate(("Mail", "Box", "Link")))
    page.set_content(f"<!doctype html><form><div><label><span>Required services</span></label><div><ul role=checkbox>{li}</ul></div></div></form>")
    f = Form(page, lambda *a: ["Box", "Link"])
    f.page()
    assert page.evaluate("[...document.querySelectorAll('input')].map(e => e.checked)") == [False, True, True] and [(r["question"], r["kind"], r["filled"]) for r in f.rows] == [("Required services", "checks", True)]
    f.close()


def test_a_hidden_file_box_the_page_takes_no_notice_of(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Test_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("<!doctype html><form><div><p>Resume</p><button type=button disabled>Upload file</button><input type=file aria-label=Resume style='opacity:0;position:absolute'></div></form>")
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [(r["filled"], r["why"]) for r in f.rows if r["kind"] == "file"] == [(False, "unknown")]
    f.close()


def test_a_form_that_is_greyed_out_is_waited_for(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><fieldset disabled id=s><label>First name <input id=a></label><label>City <input id=b></label></fieldset></form><script>setTimeout(() => s.disabled = false, 3000)</script>")
    f = Form(page, lambda *a: "Asha")
    f.page()
    assert [(r["question"], r["filled"]) for r in f.rows] == [("First name", True), ("City", True)]
    f.close()


def test_what_stands_there_is_short_for_one_option():
    from src.atsapply.forms.fill import Form
    o = ["+91 IN- India", "+1 AG- Antigua", "+1 AI- Anguilla", "Indiana"]
    assert Form.short_for("+91 IN", o) == o[0]
    assert Form.short_for("+1", o) is None and Form.short_for("India", o) is None and Form.short_for("", o) is None


def test_a_file_named_in_a_line_that_is_shut(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Test_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("<!doctype html><form><div><label>Upload Resume</label><input type=text disabled id=o placeholder='Please upload resume'><button type=button>Choose File <input type=file id=c style='display:none'></button></div><label>Name <input></label></form><script>c.onchange = () => o.value = c.files[0].name</script>")
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [r["filled"] for r in f.rows if r["kind"] == "file"] == [True]
    f.close()


DOOR = """<!doctype html><title>t</title><div id=o></div><script>
const doorOf = {known: {}, sent: [], other: 0};
const box = (l, t = 'text', x = '') => `<p><label>${l} <input type=${t} ${x}></label></p>`;
const show = h => o.innerHTML = h, val = i => o.querySelectorAll('input')[i].value;
const job = () => show('<h1>Your application</h1>' + box('First name') + box('City'));
const door = (say = '') => show(`<h2>Sign in</h2><p>${say}</p>` + box('Email', 'email') + box('Password', 'password') + '<button onclick="doorOf.other++">Sign in with Google</button><button onclick="enter()">Sign in</button><p>New here?</p><a href="#" onclick="make();return false">Create your profile</a>');
const enter = () => { doorOf.sent.push(val(1)); doorOf.known[val(0)] === val(1) ? job() : door('The password is incorrect'); };
const make = (say = '') => show(`<h2>Create your profile</h2><p>${say}</p>` + box('Email', 'email') + box('Choose a password', 'password') + box('Retype password', 'password') + box('First name *', 'text', 'required') + box('I agree to the privacy notice *', 'checkbox', 'required') + box('Send me offers', 'checkbox') + '<button onclick="made()">Create account</button><p>Already have an account? <a href="#" onclick="door();return false">Sign in</a></p>');
const made = () => { doorOf.sent.push(val(1)); doorOf.form = [val(1) === val(2), val(3), o.querySelectorAll('input')[4].checked, o.querySelectorAll('input')[5].checked]; HOW.startsWith('exists') ? make('This email is already registered') : HOW === 'code' ? show('<p>We sent a verification code to your email.</p>' + box('Verification code') + '<button>Resend code</button><button onclick="doorOf.code = val(0); job()">Verify</button>') : HOW === 'verify' ? show('<p>We sent you a confirmation link. Check your inbox.</p>') : job(); };
</script>"""


@pytest.mark.parametrize("how,known,want", [("new", False, "in"), ("exists", False, "refused"), ("exists-same", False, "in"), ("old-create", True, "in"), ("verify", False, "verify"), ("old", True, "in"), ("wrong", True, "refused")])
def test_signing_in_with_the_address_and_a_password(page, how, known, want):
    from src.atsapply.forms.fill import Form
    page.set_content(DOOR)
    page.evaluate("h => { window.HOW = h; if (/old|same/.test(h)) doorOf.known['a@b.test'] = 'Pw-1'; h === 'old-create' ? make() : door(); }", how)
    f = Form(page, lambda q, *a: "Asha" if "name" in q else True if "privacy" in q else None)
    assert f.sign_in("a@b.test", "Pw-1", known=known, may_create=True) == want
    d = page.evaluate("doorOf")
    assert d["sent"] == ["Pw-1"] * (2 if how.startswith("exists") else 1) and not d["other"] and (known or d["form"] == [True, "Asha", True, False]) and f.made == (how in ("new", "verify"))
    f.close()


@pytest.mark.parametrize("mail,want", [(("code", "4821"), "in"), (None, "verify")])
def test_the_code_a_site_emails_is_typed_where_it_asks(page, mail, want):
    from src.atsapply.forms.fill import Form
    page.route("https://jobs.acme.test/*", lambda r: r.fulfill(content_type="text/html", body=DOOR + "<script>window.HOW = 'code'; door();</script>"))
    page.goto("https://jobs.acme.test/apply")
    f = Form(page, lambda q, *a: "Asha" if "name" in q else True if "privacy" in q else None)
    seen = []
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True, post=lambda host, since: seen.append(host) or mail) == want
    assert seen == ["jobs.acme.test"] and f.made and page.evaluate("doorOf.code || null") == (mail and mail[1])
    f.close()


def test_the_link_a_site_emails_is_opened_then_signed_in(page):
    from src.atsapply.forms.fill import Form
    open_ = []

    def serve(r):
        if "activate" in r.request.url:
            open_.append(1)
            return r.fulfill(content_type="text/html", body="<p>Thank you, your address is confirmed.</p>")
        return r.fulfill(content_type="text/html", body=DOOR + f"<script>window.HOW = 'verify'; {'doorOf.known[`a@b.test`] = `Pw-1`;' if open_ else ''} door();</script>")
    page.route("https://jobs.acme.test/*", serve)
    page.goto("https://jobs.acme.test/apply")
    f = Form(page, lambda q, *a: "Asha" if "name" in q else True if "privacy" in q else None)
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True, post=lambda *a: ("link", "https://jobs.acme.test/activate")) == "in"
    assert open_ == [1] and page.url.endswith("/apply") and page.evaluate("doorOf.sent") == ["Pw-1"]
    f.close()


def test_the_resume_goes_in_once(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Test_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("""<!doctype html><form><label>Name <input></label><div id=z></div></form><script>window.n = 0;
const draw = q => { z.innerHTML = `<div><label>${q} <input type=file></label></div>`; z.querySelector('input').onchange = () => { n++; draw('Asha_Test_Re...pdf remove ' + 'x'.repeat(n)); z.append('Asha_Test_Resume.pdf'); }; }; draw('Total 0 file selected');</script>""")
    f = Form(page, lambda *a: "Asha", upload=str(cv))
    f.page()
    assert page.evaluate("n") == 1
    f.close()


MENU = """<!doctype html><style>.m{opacity:0;pointer-events:none;position:absolute;width:100%;left:0}.w{position:relative;width:300px}[role=listbox]{border:1px solid}</style>
<a href="#x">Skip to main content</a><header><button aria-haspopup=listbox onclick="n++">English</button><button aria-haspopup=listbox onclick="n++">a@b.test</button></header>
<main id=x><div><label for=s>State<abbr aria-hidden=true>*</abbr></label><div><div class=w><button id=s type=button aria-haspopup=listbox aria-label="State Select One Required" value="">Select One</button><input class=m type=text value=""></div></div></div></main>
<script>window.n = 0; const all = ['Andaman and Nicobar Islands', 'Karnataka', 'Kerala'], mem = document.querySelector('.m');
mem.onfocus = () => s.focus(); mem.oninput = () => take(0);
const take = i => { s.textContent = all[i]; s.value = mem.value = 'c4f78be1a8f14da0ab49ce116234' + i; s.setAttribute('aria-label', 'State ' + all[i] + ' Required'); document.querySelector('ul')?.remove(); s.focus(); };
s.onclick = () => { if (document.querySelector('ul')) return; const u = document.createElement('ul'); u.setAttribute('role', 'listbox'); all.forEach((t, i) => { const l = document.createElement('li'); l.setAttribute('role', 'option'); l.textContent = t; l.onclick = () => take(i); u.append(l); }); document.body.append(u); };
s.onkeydown = e => { if (e.key.length === 1) take(all.findIndex(t => t[0].toLowerCase() === e.key.toLowerCase()) + 0 || 0); if (e.key === 'Escape') document.querySelector('ul')?.remove(); };</script>"""


def test_a_button_with_an_unseen_box_behind_it_is_one_list(page):
    from src.atsapply.forms.fill import Form
    page.set_content(MENU)
    f = Form(page, lambda *a: "Karnataka")
    f.page()
    assert page.evaluate("s.textContent") == "Karnataka" and page.evaluate("n") == 0
    assert [r["question"] for r in f.rows] == ["State"] and f.rows[0]["filled"]
    f.close()


def test_a_profile_that_starts_with_the_resume(page, tmp_path):
    """The door, "Create profile", then a first step that takes the resume: a step of the form, no form for an account."""
    from src.atsapply.forms.fill import Form
    from src.atsapply.forms.reach import reach
    cv = tmp_path / "Asha_Test_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("""<!doctype html><title>t</title><style>.off{display:none}</style><div id=o><h2>Login</h2><label>Email <input type=email></label><label>Password <input type=password></label><button>Login</button><a href="#" onclick="go();return false">Create profile!</a></div>
<div id=m class=off><h2>Choose any option to start the application process for<br>Data Engineer</h2><ul><li><a role=button tabindex=0>Copy &amp; Paste</a></li><li><a role=button tabindex=0 onclick="p.className=''">From Device</a></li></ul>
<form onsubmit="return false"><fieldset class=off><label>Copy and paste resume * <textarea required></textarea></label><button>Continue</button></fieldset><fieldset id=p class=off><label for=c>From Device *</label><div><input id=c type=file required style="opacity:0;position:absolute"><span id=n>No file selected</span></div><button>Continue</button></fieldset></form></div>
<script>const go = () => { o.remove(); m.className = ''; }; c.onchange = () => n.textContent = c.files[0].name;</script>""")
    enter = lambda pg: Form(pg, lambda *a: None).sign_in("a@b.test", "Pw-1", known=False, may_create=True)
    assert reach(page, enter=enter)[1] == "form"
    f = Form(page, lambda *a: None, upload=str(cv))
    f.page()
    assert [(r["kind"], r["filled"]) for r in f.rows] == [("file", True)]
    f.close()


@pytest.mark.parametrize("words,yes", [("Read and accept the Privacy Notice and consent to the processing of my personal data for recruitment purposes.", "Accept"), ("Read and acknowledge the data privacy statement by clicking here.", "Acknowledge/Consent")])
def test_terms_behind_a_link_are_accepted_in_their_window(page, words, yes):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><h2>Create your profile</h2><p>Email <input type=email aria-label=Email></p><p><label>Choose Password <input type=password></label></p><p><label>Retype Password <input type=password></label></p>
<p>Terms of Use:* <a href="javascript:void(0)" onclick="setTimeout(() => { w.style.display = 'block'; }, 300)">Read and accept the Privacy Notice and consent to the processing of my personal data for recruitment purposes.</a></p><button type=button onclick="window.done = window.ok ? 1 : 0; if (window.ok) document.body.innerHTML = '<h1>Welcome</h1>'">Create Account</button>
<style>.lid{position:absolute;left:0;width:900px;height:30px;margin-top:-34px}</style><div class=lid></div><div id=w role=dialog style="display:none;position:fixed;top:40px;left:40px;width:400px;height:200px;background:#fff;border:1px solid"><p>Privacy</p><button type=button onclick="window.ok = 1; w.remove()">Accept</button><button type=button onclick="w.remove()">Close</button></div>""".replace("Read and accept the Privacy Notice and consent to the processing of my personal data for recruitment purposes.", words).replace(">Accept<", f">{yes}<").replace(">Close<", ">Decline<"))
    f = Form(page, lambda *a: None)
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True) == "in" and page.evaluate("window.ok") == 1 and f.made
    f.close()


TAGS = """<!doctype html><style>.c{position:relative;width:320px;height:38px;border:1px solid}.c input{width:300px;height:34px}.c ul{position:absolute;inset:0;margin:0;background:#fff;list-style:none}.c.on ul{left:150px}#pop{position:absolute;border:1px solid;background:#fff;width:300px;max-height:160px;overflow:auto}</style>
<div><label for=src>How Did You Hear About Us?<abbr>*</abbr></label><div class=c id=a><input id=src placeholder=Search autocomplete=off aria-required=true></div></div><p>.</p>
<div><label for=code>Country Phone Code<abbr>*</abbr></label><div class=c id=b><input id=code placeholder=Search autocomplete=off aria-required=true></div></div><p>.</p><div><label>Phone Number <input type=tel></label></div>
<script>
const lists = {src: {'Agencies': ['Agency A', 'Referral'], 'Corporate Career Site': ['Corporate Career Site'], 'Job Board': ['Indeed', 'LinkedIn', 'Naukri'], 'Other': 0}, code: Object.fromEntries(['Afghanistan (+93)', 'Albania (+355)', 'India (+91)', 'Nepal (+977)'].map(k => [k, 0]))}, held = {src: '', code: CODE}; let marked = null;
const paint = () => { for (const k in held) { const c = window[k].parentElement; c.querySelector('ul')?.remove(); if (held[k]) c.insertAdjacentHTML('beforeend', `<ul role=listbox aria-label="items selected"><li role=presentation><div role=option aria-label="${held[k]}, press delete to clear value."><p style="margin:8px">${held[k]}</p></div></li></ul>`); } };
const shut = () => { window.pop?.remove(); marked = null; };
const open_ = (k, items) => { shut(); const p = document.createElement('div'); p.id = 'pop'; p.setAttribute('role', 'listbox'); items.forEach((t, i) => { const d = document.createElement('div'); d.setAttribute('role', 'option'); const deep = !lists[k][t] || !Object.keys(lists[k]).includes(t) || items.length === 1; d.setAttribute('aria-selected', String(deep && !i)); d.textContent = t; if (deep) d.insertAdjacentHTML('afterbegin', '<input type=radio tabindex=-1>'); d.onmousedown = e => e.preventDefault(); d.onclick = () => { const sub = lists[k][t]; if (sub && items !== sub) { shut(); return setTimeout(() => open_(k, sub), 500); } held[k] = t; paint(); shut(); }; p.append(d); }); window[k].parentElement.parentElement.append(p); marked = [k, items[0]]; };
for (const k in lists) { const i = window[k]; i.onclick = () => open_(k, Object.keys(lists[k])); i.onfocus = () => i.parentElement.classList.add('on'); i.onblur = () => { i.parentElement.classList.remove('on'); if (i.value && marked) { held[k] = marked[1]; i.value = ''; paint(); } shut(); }; i.onkeydown = e => { if (e.key === 'Escape') shut(); }; } paint();
</script>"""


@pytest.mark.parametrize("stands,source,want", [("India (+91)", "Corporate Career Site", "Corporate Career Site"), ("Afghanistan (+93)", "Job Board", "LinkedIn"), ("", "Other", "Other"), ("", "Agencies", "LinkedIn")])
def test_a_search_line_that_keeps_its_pick_as_a_tag(page, stands, source, want):
    from src.atsapply.forms.fill import Form
    page.set_content(TAGS.replace("CODE}", f"'{stands}'}}"))

    def answer(q, kind, options, *a):
        if "Hear" in q:
            return source if source in options else "LinkedIn" if "LinkedIn" in options else None
        return next((o for o in options if "+91" in o), "+91") if "ode" in q else "9999999999"
    f = Form(page, answer)
    f.page()
    assert page.evaluate("held") == {"src": want, "code": "India (+91)"} and all(r["filled"] for r in f.rows), f.rows
    f.close()


def test_a_pick_from_before_that_stands_in_a_group_is_replaced(page):
    """The draft still holds an option of the group that is opened: it is marked there, though nothing was picked now."""
    from src.atsapply.forms.fill import Form
    page.set_content(TAGS.replace("held = {src: ''", "held = {src: 'Referral'").replace("String(deep && !i)", "String(held[k] === t)").replace("CODE}", "'India (+91)'}"))

    def answer(q, kind, options, *a):
        if "Hear" in q:
            return "LinkedIn" if "LinkedIn" in options else "Agencies"
        return next((o for o in options if "+91" in o), "+91") if "ode" in q else "9999999999"
    f = Form(page, answer)
    f.page()
    assert page.evaluate("held.src") == "LinkedIn" and f.rows[0]["filled"], f.rows
    f.close()


def test_back_to_the_job_after_signing_in(page):
    """The door leaves a new member on the page of the account: the job is opened again, its Apply leads to the form now."""
    from src.atsapply.forms.fill import Form
    from src.atsapply.forms.reach import reach
    inside = []

    def serve(r):
        u = r.request.url
        if u.endswith("/in"):
            inside.append(1)
        body = "<h1>Data Engineer</h1><p>A job.</p><a href='/apply'>Apply now</a>" if "/jobs/" in u else "<h1>Welcome</h1><p>Your profile</p><a href='/jobs/'>Search</a>" if u.endswith("/in") else \
            "<form><label>First name <input></label><label>E-mail <input type=email></label><label>Phone <input type=tel></label><label>Resume <input type=file></label><button>Submit</button></form>" if inside else \
            "<h2>Sign in</h2><form action='/in' method=post><label>Email <input type=email></label><label>Password <input type=password></label><button>Sign in</button></form>"
        r.fulfill(content_type="text/html", body="<!doctype html><title>t</title>" + body)
    page.route("https://jobs.acme.test/**", serve)
    job = "https://jobs.acme.test/jobs/data-engineer-123"
    page.goto(job)
    assert reach(page, enter=lambda pg: Form(pg, lambda *a: None).sign_in("a@b.test", "Pw-1"), link=job)[1] == "form"


def test_the_question_is_in_the_legend_not_in_the_label_of_the_pick(page):
    from src.atsapply.forms.fill import Form
    ask = lambda n, q, v: f"<fieldset><legend><div><p><b>{q}</b><abbr title=required>*</abbr></p></div></legend><div><div><button type=button id=b{n} aria-haspopup=listbox aria-label=' {v} Required' onclick='show(this)'>{v}</button></div></div></fieldset>"
    page.set_content("<!doctype html><h3>Application Questions</h3>" + ask(1, "Are you legally authorized to work in India?", "Yes") + ask(2, "Do you hold a passport?", "Select One") + """<script>const show = b => { document.querySelector('ul')?.remove(); const u = document.createElement('ul'); u.setAttribute('role', 'listbox'); for (const t of ['Select One', 'Yes', 'No']) { const l = document.createElement('li'); l.setAttribute('role', 'option'); l.textContent = t; l.onclick = () => { b.textContent = t; b.setAttribute('aria-label', ' ' + t + ' Required'); u.remove(); }; u.append(l); } b.after(u); }; onkeydown = e => { if (e.key === 'Escape') document.querySelector('ul')?.remove(); };</script>""")
    f = Form(page, lambda q, *a: "Yes" if "authorized" in q else "No" if "passport" in q else None)
    f.page()
    assert [(r["question"], r["required"], r["filled"]) for r in f.rows] == [("Are you legally authorized to work in India?", True, True), ("Do you hold a passport?", True, True)]
    assert page.evaluate("[b1.textContent, b2.textContent]") == ["Yes", "No"]
    f.close()


def test_a_line_that_looks_up_on_enter(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><div style="height:60px"><label for=s>Skills *</label><div id=w><input id=s placeholder=Search enterkeyhint=search autocomplete=off></div></div><script>
s.onkeydown = e => { if (e.key !== 'Enter') return; document.querySelector('#p')?.remove(); const hit = ['Python', 'Python Flask'].filter(t => t.includes(s.value)); const p = document.createElement('div'); p.id = 'p'; p.setAttribute('role', 'listbox'); for (const t of hit) { const o = document.createElement('div'); o.setAttribute('role', 'option'); o.textContent = t; o.onclick = () => { s.value = ''; p.remove(); w.insertAdjacentHTML('beforeend', `<ul role=listbox aria-label="items selected"><li>${t}</li></ul>`); }; p.append(o); } w.append(p); };</script>""")
    f = Form(page, lambda *a: "Python")
    f.page()
    assert page.evaluate("document.querySelector('ul')?.innerText.trim()") == "Python" and f.rows[0]["filled"], f.rows
    f.close()


def test_a_long_group_that_is_drawn_anew_as_it_scrolls(page):
    """The group's own list has 90 options, twelve drawn at a time, each put in place again a moment after a scroll."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><style>#p{position:absolute;height:180px;width:260px;overflow:auto;border:1px solid;background:#fff}#p div{height:30px}</style><div><label for=s>How did you hear about us? *</label><div id=w style="height:40px"><input id=s placeholder=Search autocomplete=off></div></div><script>
const sites = [...Array(90)].map((_, i) => 'Job Site - ' + String(i).padStart(2, '0')); let late;
const pick = t => { p.remove(); w.querySelector('ul')?.remove(); w.insertAdjacentHTML('beforeend', `<ul role=listbox aria-label="items selected"><li>${t}</li></ul>`); };
const pane = () => { document.querySelector('#p')?.remove(); const d = document.createElement('div'); d.id = 'p'; d.setAttribute('role', 'listbox'); w.append(d); return d; };
const row = (t, go) => { const o = document.createElement('div'); o.setAttribute('role', 'option'); o.textContent = t; o.onclick = () => go(t); return o; };
const deep = () => { const d = pane(), draw = () => { const a = Math.max(0, Math.floor(d.scrollTop / 30) - 2), top = document.createElement('div'), end = document.createElement('div'); top.style.height = a * 30 + 'px'; end.style.height = Math.max(0, 90 - a - 12) * 30 + 'px'; d.replaceChildren(top, ...sites.slice(a, a + 12).map(t => row(t, pick)), end); }; draw(); d.onscroll = () => { clearTimeout(late); late = setTimeout(draw, 120); }; };
s.onclick = () => { const d = pane(); d.append(row('Referral', pick), row('Job Sites', deep), row('Other', pick)); }; onkeydown = e => { if (e.key === 'Escape') document.querySelector('#p')?.remove(); };</script>""")
    f = Form(page, lambda q, k, o, *a: "Job Site - 57" if "Job Site - 57" in o else "Job Sites")
    f.page()
    assert page.evaluate("document.querySelector('ul')?.innerText.trim()") == "Job Site - 57" and f.rows[0]["filled"], f.rows
    f.close()


def test_a_country_code_that_is_only_told_by_its_options(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><p><label>Country/Region Code:* <select id=s required><option value=''>- Select -</option><option>NEPAL (+977)</option><option>INDIA (+91)</option></select></label></p><p><label>Phone Number:* <input required></label></p>")
    f = Form(page, lambda q, k, o, *a: next((x for x in o if "+91" in x), None) if "code" in q.lower() else "9999999999")
    f.page()
    assert page.evaluate("s.value") == "INDIA (+91)" and all(r["filled"] for r in f.rows), f.rows
    f.close()


def test_a_year_alone_is_named_by_its_group(page):
    page.set_content("<!doctype html><fieldset><legend><label>From<abbr>*</abbr></label></legend><div id=h aria-hidden=true>current value is YYYY</div><div role=group aria-labelledby=h><div>YYYY</div><input role=spinbutton aria-label=Year aria-valuetext=YYYY aria-required=true></div></fieldset><fieldset><legend>To (Actual or Expected)*</legend><div role=group><input role=spinbutton aria-label=Year></div></fieldset>")
    from src.atsapply.forms.page import Page
    p = Page(page)
    assert [b["question"] for b in p.boxes()] == ["From (year)", "To (Actual or Expected) (year)"]
    p.close()


def test_a_page_that_is_still_loading_is_waited_for(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><div id=o><label>First name * <input required></label></div><button type=button id=n onclick="if (!window.k) { k = 1; o.innerHTML = '<h2>Terms</h2>Loading'; setTimeout(() => o.innerHTML = '<label>I agree to the terms * <input type=checkbox id=t required></label>', 5000); } else if (window.t?.checked) { o.innerHTML = 'Review'; n.textContent = 'Submit'; }">Save and Continue</button>""")
    f = Form(page, lambda q, *a: True if "agree" in q else "Asha")
    got = f.run()
    assert [r["question"] for r in f.rows if r["filled"]] == ["First name", "I agree to the terms"] and not got["why"] and page.evaluate("n.textContent") == "Submit"
    f.close()


@pytest.mark.parametrize("last,cv", [("Apply", False), ("Submit", True), ("Submit application", False)])
def test_a_sign_up_that_is_the_application_itself_is_never_sent_by_the_sign_in(page, last, cv):
    """One page asks for a password and for the application: its last button sends the application."""
    from src.atsapply.forms.fill import Form
    from src.atsapply.forms.reach import reach
    page.set_content(f"""<!doctype html><h2>Career Opportunities: Sales Engineer</h2><p><label>Email Address * <input type=email id=e required></label></p><p><label>Choose Password * <input type=password id=a required></label></p><p><label>Retype Password * <input type=password id=b required></label></p>
<p><label>City * <input id=c required></label></p>{'<p><label>Resume <input type=file></label></p>' if cv else ''}<button type=button onclick="window.sent = 1">{last}</button>""")
    f = Form(page, lambda q, *a: "Kochi" if "City" in q else None)
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True) == "joined"
    assert page.evaluate("[window.sent || 0, e.value, a.value, b.value, c.value]") == [0, "a@b.test", "Pw-1", "Pw-1", "Kochi"]
    f.close()
    if not cv:
        assert reach(page, enter=lambda p: "joined")[1] == "form"
        f = Form(page, lambda q, *a: "Kochi" if "City" in q else None)
        f.run()
        assert page.evaluate("[window.sent || 0, a.value]") == [0, "Pw-1"]
        f.close()


def test_a_plain_sign_up_with_submit_is_still_pressed(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><h2>Create your account</h2><p><label>Email * <input type=email required></label></p><p><label>Choose Password * <input type=password required></label></p><p><label>Retype Password * <input type=password required></label></p><button type=button onclick="window.sent = 1; document.body.innerHTML = '<h1>Welcome</h1>'">Submit</button>""")
    f = Form(page, lambda *a: None)
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True) == "in" and page.evaluate("window.sent") == 1
    f.close()


FORM3 = "<p><label>First name * <input id=n1 required></label></p><p><label>City * <input required></label></p><p><label>State * <input required></label></p>"


@pytest.mark.parametrize("way", ["chooser", "box", "device"])
def test_a_drawn_upload_button_is_a_file_box(page, tmp_path, way):
    """No file box is on the page: pressing the button brings the browser's window, a file box, or a choice of places."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("<!doctype html>" + FORM3 + """<div class=field><label id=l><span>*</span>&nbsp;Resume</label><div><div><span id=t hidden>Upload a CV Required</span><div><span id=name>Upload a CV</span></div><span id=u role=button tabindex=0 aria-labelledby="l t" onclick="go()">+</span></div></div></div><div id=w></div><button type=button onclick="window.sent=1">Apply</button><script>
const got = i => { window.file = i.files[0].name; name.textContent = file; document.getElementById('name').textContent = file; w.innerHTML = ''; };
const box = () => { w.innerHTML = '<div role=dialog><input type=file onchange="got(this)"></div>'; };
const go = () => { if (WAY === 'chooser') { const i = document.createElement('input'); i.type = 'file'; i.onchange = () => got(i); i.click(); } else if (WAY === 'box') setTimeout(box, 400); else w.innerHTML = '<div role=dialog>Select a source<button type=button>Dropbox</button><button type=button onclick="box()">Upload from Device</button></div>'; };</script>""".replace("WAY", repr(way)))
    f = Form(page, lambda *a: "Kochi", upload=str(cv))
    got = f.run()
    row = next(r for r in f.rows if r["kind"] == "file")
    assert row["question"] == "Resume" and row["required"] and row["filled"] and page.evaluate("window.file") == cv.name, (row, got)
    assert not page.evaluate("window.sent || 0")
    f.close()


def test_a_drawn_upload_button_that_does_nothing_stops_the_form(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("<!doctype html>" + FORM3 + "<div><label>* Resume</label><div><button type=button>Upload a CV</button></div></div><button type=button>Apply</button>")
    f = Form(page, lambda *a: "Kochi", upload=str(cv))
    assert f.run()["why"]
    f.close()


def test_a_number_the_site_writes_out_is_the_same_number(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><label>Current CTC * <input id=c required onblur=\"this.value = Number(this.value.replaceAll(',', '')).toLocaleString('en-US', {minimumFractionDigits: 2})\"></label>")
    f = Form(page, lambda *a: "360000")
    f.page()
    assert page.evaluate("c.value") == "360,000.00" and f.rows[0]["filled"], f.rows
    f.close()


def test_a_new_account_that_has_to_sign_in_at_the_job_once_more(page):
    from src.atsapply.forms.reach import reach
    pages = {"job": "<h1>Engineer</h1><a href='https://jobs.test/door'>Apply now</a>",
             "door": "<h1>Sign in</h1><label>Email <input type=email></label><label>Password <input type=password></label><button>Sign in</button>",
             "home": "<h1>Welcome</h1><p>Your account</p>",
             "form": "<h1>Application</h1><label>Email <input type=email></label><label>First name <input></label><label>Phone <input></label><button type=button>Submit</button>"}
    page.route("https://jobs.test/**", lambda r: r.fulfill(content_type="text/html", body="<!doctype html>" + pages[r.request.url.split("/")[-1]]))
    page.goto("https://jobs.test/job")
    asked = []
    def enter(p):
        asked.append(1)
        p.goto("https://jobs.test/" + ("home" if len(asked) == 1 else "form"))
        return "in"
    assert reach(page, enter=enter, link="https://jobs.test/job")[1] == "form" and len(asked) == 2
    asked.clear()
    page.goto("https://jobs.test/job")
    def never(p):
        asked.append(1)
        p.goto("https://jobs.test/home")
        return "in"
    assert reach(page, enter=never, link="https://jobs.test/job")[1] != "form" and len(asked) <= 2


def test_a_needed_question_without_a_box_we_know_is_told(page):
    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html><p><label>First name * <input required></label></p><div><label><span>*</span>&nbsp;Signature</label><canvas width=200 height=60></canvas></div>")
    p = Page(page)
    assert any("Signature" in str(x) for x in p.gather("orphans"))
    p.close()


def test_a_door_with_a_way_to_fill_it_in_oneself(page):
    from src.atsapply.forms.reach import reach
    page.set_content("""<!doctype html><h2>Already registered?</h2><label>Email <input type=email></label><label>Password <input type=password></label><button type=button>Log in</button><h2>Create an account using any of the following options:</h2><button type=button>Upload file</button><button type=button onclick="document.body.innerHTML = '<label>First name <input></label><label>Email <input></label><label>Phone <input></label><button type=button>Continue</button>'">Self-complete</button>""")
    got = reach(page, enter=lambda p: "sign-in")[1]
    assert got == "form", page.content()


def test_a_door_that_emails_a_way_in_instead_of_asking_a_password(page):
    from src.atsapply.forms.fill import Form
    page.route("https://jobs.test/**", lambda r: r.fulfill(content_type="text/html", body="<!doctype html><h1>Welcome</h1><p>Your application</p>" if "token" in r.request.url else """<!doctype html><h1>Sign in to discover your future</h1><label>Email Address* <input type=email id=e></label><button type=button onclick="document.title = e.value; document.body.innerHTML = '<p>We sent you a link</p>'">Send me a sign-in link</button><button type=button>Sign in with Google</button>"""))
    page.goto("https://jobs.test/login")
    f, asked = Form(page, lambda *a: None), []
    def post(host, since):
        asked.append((host, page.title()))
        return "link", "https://jobs.test/in?token=1"
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True, post=post) == "in" and asked == [("jobs.test", "a@b.test")] and f.made
    page.goto("https://jobs.test/login")
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True, post=lambda h, s: None) == "verify"
    f.close()


def test_a_page_that_only_tells_to_register_leads_to_the_door(page):
    from src.atsapply.forms.reach import reach
    page.route("https://jobs.test/**", lambda r: r.fulfill(content_type="text/html", body="<!doctype html><h1>Login</h1><label>Email <input type=email></label><label>Password <input type=password></label><button>Log in</button>" if r.request.url.endswith("door") else "<!doctype html><p>To apply for a position, you must first register. If you have already registered, please <a href='/door'>log in</a>. If not, please <a href='/new'>create a new account</a>.</p>"))
    page.goto("https://jobs.test/job")
    asked = []
    assert reach(page, enter=lambda p: asked.append(p.url) or "refused")[1] == "sign-in" and asked == ["https://jobs.test/door"]


def test_a_box_folded_away_with_its_question_is_not_there(page):
    """Two ways to give the resume, pasted or as a file: only the part that is open asks."""
    from src.atsapply.forms.page import Page
    from src.atsapply.forms.reach import resume_first
    page.set_content("""<!doctype html><h2>Choose any option to start</h2><form><fieldset style="display:none"><label for=t>Copy and paste resume *</label><div><textarea id=t aria-required=true></textarea></div><button>Continue</button></fieldset><fieldset><label for=f>From Device *</label><div><input id=f type=file required></div><button type=button>Continue</button></fieldset></form>""")
    p = Page(page)
    assert [b["kind"] for b in p.boxes()] == ["file"] and resume_first(p.boxes(), p.gather("buttons"))
    p.close()


WD_DATE = """<div><fieldset><legend><label><span>{q}<abbr aria-hidden=true>*</abbr></span></label></legend><div><div aria-hidden=true id=h{n} hidden>current value is MM/YYYY</div><div id=g{n} aria-labelledby="h{n} ERROR" role=group><input role=spinbutton aria-label=Month aria-valuetext=MM aria-required=true id=m{n} size=2 oninput="say({n})">/<input role=spinbutton aria-label=Year aria-valuetext=YYYY aria-required=true id=y{n} size=4 oninput="say({n})"></div></div></fieldset></div>"""


def test_a_date_is_named_by_its_question_not_by_what_it_holds(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><div><h3>Work Experience</h3><h4>Work Experience 1</h4><p><label>Job Title * <input required></label></p><p><label><input type=checkbox onchange='to.hidden = this.checked'> I currently work here</label></p>" + WD_DATE.format(q="From", n=1) + "<div id=to>" + WD_DATE.format(q="To", n=2) + "</div><button type=button>Add Another</button></div><script>const say = n => { for (const k of ['m', 'y']) { const e = document.getElementById(k + n); e.setAttribute('aria-valuetext', e.value); } document.getElementById('h' + n).textContent = 'current value is ' + document.getElementById('m' + n).value + '/' + document.getElementById('y' + n).value; };</script>")
    asked = []

    def answer(q, *a):
        asked.append(q)
        return {"Job Title": "Engineer", "I currently work here": True, "From": "03/2024"}.get(q)
    f = Form(page, answer, jobs={"work": 1})
    f.page()
    assert asked == ["Job Title", "I currently work here", "From"] and all(r["filled"] for r in f.rows), f.rows
    assert page.evaluate("[m1.value, y1.value]") == ["03", "2024"]
    f.close()


TWO_FILES = "<!doctype html>" + FORM3 + """<div id=one></div><p>.</p><div id=two></div><script>
const held = {one: '', two: ''}, ask = {one: '*&nbsp;Resume', two: 'Cover Letter'};
const paint = k => { document.getElementById(k).innerHTML = `<label>${ask[k]}</label><div><span>${held[k] || 'Upload a file'}</span><button type=button aria-label="${held[k] ? 'Edit document ' + held[k] : 'Upload a file'}" onclick="go('${k}')">+</button></div>`; };
const go = k => { window.presses = (window.presses || 0) + 1; const i = document.createElement('input'); i.type = 'file'; i.onchange = () => { const to = WRONG ? 'two' : k; held[to] = i.files[0].name; paint(to); }; i.click(); };
paint('one'); paint('two');</script>"""


@pytest.mark.parametrize("wrong", [False, True])
def test_a_file_lands_once_and_only_in_its_own_place(page, tmp_path, wrong):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content(TWO_FILES.replace("WRONG", str(wrong).lower()))
    for go in range(2):  # the second look at a page that is filled already changes nothing
        f = Form(page, lambda *a: "Kochi", upload=str(cv))
        got = f.run()
        f.close()
        if wrong:
            assert got["why"]
            return
        assert not got["why"] and page.evaluate("[held.one, held.two, window.presses]") == [cv.name, "", 1], (go, got)


def test_already_have_an_account_with_a_question_mark_says_nothing(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><h2>Already have an account?</h2><p id=e></p><label>Email <input type=email></label><label>Password <input type=password></label><button type=button onclick="window.n = (window.n || 0) + 1; e.textContent = 'Invalid email address or password.'">Sign In</button><p>Already registered? Sign in above.</p>""")
    f = Form(page, lambda *a: None)
    assert f.sign_in("a@b.test", "Pw-1", known=True) == "refused" and page.evaluate("window.n") == 1
    f.close()


def test_a_box_the_site_empties_while_it_reads_the_resume_is_given_again(page):
    """The page fills itself in from the resume a moment after the upload, and wipes what was typed meanwhile."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><p><label>Email * <input type=email id=a required></label></p><p><label>Retype Email * <input type=email id=b required></label></p><p><label>Choose Password * <input type=password id=c required></label></p><p><label>Retype Password * <input type=password id=d required></label></p><button type=button onclick="window.sent = [a.value, b.value, c.value, d.value]; document.body.innerHTML = '<h1>Welcome</h1>'">Create Account</button><script>let n = 0; a.onchange = () => { if (!n++) setTimeout(() => { a.value = b.value = ''; }, 900); };</script>""")
    f = Form(page, lambda *a: None)
    assert f.sign_in("x@y.test", "Pw-1", known=False, may_create=True) == "in"
    assert page.evaluate("window.sent") == ["x@y.test", "x@y.test", "Pw-1", "Pw-1"]
    f.close()


def test_a_password_asked_in_the_middle_of_an_application(page):
    from src.atsapply.forms.fill import Form
    html = "<!doctype html>" + FORM3 + "<p><label>Password * <input type=password id=a required></label></p><p><label>Confirm password * <input type=password id=b required></label></p><button type=button onclick='window.sent = 1'>Submit</button>"
    page.set_content(html)
    f = Form(page, lambda *a: "Kochi", password="Pw-123")
    got = f.run()
    assert not got["why"] and page.evaluate("[a.value, b.value, window.sent || 0]") == ["Pw-123", "Pw-123", 0] and "Pw-123" not in str(f.rows) + str(got)
    f.close()
    page.set_content(html)
    f = Form(page, lambda *a: "Kochi")
    assert f.run()["why"] == "no-answer"
    f.close()


def test_the_terms_that_come_before_the_form_for_a_new_account(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><div id=o><h1>Login</h1><label>Email <input type=email></label><label>Password <input type=password></label><button type=button>Login</button><a href="#" onclick="one()">register now!</a></div><script>
const one = () => { o.innerHTML = '<h1>Terms and Conditions</h1><p>You certify that all data is true.</p><label><input type=checkbox id=t> I accept the above conditions</label><button type=button onclick="if (t.checked) two()">Continue</button>'; };
const two = () => { o.innerHTML = '<h1>New user</h1><label>Email * <input type=email></label><label>Password * <input type=password></label><label>Confirm password * <input type=password></label><button type=button onclick="window.done = 1; o.innerHTML = `<h1>Welcome</h1><label>City <input></label>`">Create account</button>'; };</script>""")
    f = Form(page, lambda *a: None)
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True) == "in" and f.made and page.evaluate("window.done") == 1
    f.close()


def test_a_list_that_notes_its_pick_in_its_own_label(page):
    """The label carries a note nobody sees of what is picked, and the pick stands beside a little cross."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><style>.sr{position:absolute;width:1px;height:1px;overflow:hidden}</style><div><label id=l>Country of citizenship<span aria-hidden=true>*</span><span id=v class=sr aria-hidden=true>Select an option</span></label><div><span role=combobox aria-haspopup=listbox aria-expanded=false tabindex=0 id=c aria-labelledby=l style="display:inline-block;width:200px" onclick="go()">Select an option</span></div></div><script>
window.picks = 0; const go = () => { document.querySelector('ul')?.remove(); const u = document.createElement('ul'); u.setAttribute('role', 'listbox'); for (const t of ['Iceland', 'India', 'Indonesia']) { const x = document.createElement('li'); x.setAttribute('role', 'option'); x.textContent = t; x.onclick = () => { picks++; v.textContent = t; c.innerHTML = `<span>${t}</span> <span>×</span> <span>Clear</span>`; u.remove(); }; u.append(x); } document.body.append(u); }; onkeydown = e => { if (e.key === 'Escape') document.querySelector('ul')?.remove(); };</script>""")
    for go in range(2):
        f = Form(page, lambda *a: "India")
        f.page()
        assert [(r["question"], r["filled"]) for r in f.rows] == [("Country of citizenship", True)] and page.evaluate("picks") == 1, f.rows
        f.close()


def test_a_date_whose_boxes_have_no_size(page):
    """The month and the year are lines of no size at all; what a person sees are the letters drawn for them."""
    from src.atsapply.forms.fill import Form
    piece = lambda k, n, w: f"""<div style="display:inline-block;width:{w}px" onclick="{k}.focus()"><div aria-hidden=true id={k}s>{n}</div><input role=spinbutton aria-label={'Month' if k == 'm' else 'Year'} aria-valuetext={n} aria-required=true id={k} tabindex={0 if k == 'm' else -1} style="position:absolute;width:0;height:0;border:0;padding:0" oninput="{k}s.textContent = value"></div>"""
    page.set_content("<!doctype html><p><label>Job Title * <input required></label></p><fieldset><legend>From*</legend><div role=group style='width:110px'>" + piece("m", "MM", 24) + "/" + piece("y", "YYYY", 38) + "</div></fieldset><p><label>Role <input></label></p>")
    f = Form(page, lambda q, *a: "2026-06" if q == "From" else "Engineer")
    f.page()
    assert [(r["question"], r["kind"], r["required"], r["filled"]) for r in f.rows][1] == ("From", "date", True, True) and page.evaluate("[m.value, y.value]") == ["06", "2026"], f.rows
    f.close()


def test_the_button_that_deletes_a_file_is_no_box(page):
    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html>" + FORM3 + "<div><h4>Resume/CV</h4><div><button type=button>Select files</button><input type=file style='display:none'></div><div><span>Asha_Resume.pdf</span><button type=button aria-label='Delete Asha_Resume.pdf'>x</button></div></div>")
    p = Page(page)
    assert len([b for b in p.boxes() if b["kind"] == "file"]) == 1, p.boxes()
    p.close()


def test_a_pick_in_a_group_that_shows_after_the_list_has_shut(page):
    """The list goes away with the click; the pick stands beside the line only a second later."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><div id=w><label for=q>How did you hear about us? *</label><div><input id=q role=combobox aria-haspopup=listbox aria-expanded=false required placeholder=Search autocomplete=off style="width:240px"><ul id=got role=listbox aria-label="items selected"></ul></div></div><p><label>Name <input></label></p><script>
window.picks = 0; const G = {'Job Board': ['Indeed', 'Naukri'], 'Company Site': ['Corporate Website']};
const shut = () => { document.getElementById('pop')?.remove(); q.setAttribute('aria-expanded', 'false'); };
const list = names => { shut(); q.setAttribute('aria-expanded', 'true'); const u = document.createElement('ul'); u.id = 'pop'; u.setAttribute('role', 'listbox'); u.style.cssText = 'position:absolute;top:70px;left:8px;width:240px;background:#fff;margin:0'; for (const n of names) { const x = document.createElement('li'); x.setAttribute('role', 'option'); x.textContent = n; x.onclick = () => { if (G[n]) return setTimeout(() => list(G[n]), 80); shut(); setTimeout(() => { picks++; got.innerHTML = `<li role=option aria-selected=true>${n}</li>`; }, 1000); }; u.append(x); } document.body.append(u); };
q.onclick = () => list(Object.keys(G)); q.onkeydown = e => { if (e.key === 'Escape') shut(); };</script>""")
    f = Form(page, lambda q, t, o, *a: None if "hear" not in q else "Corporate Website" if "Corporate Website" in o else "Company Site")
    f.page()
    page.wait_for_timeout(1200)
    row = f.rows[0]
    assert (row["filled"], page.evaluate("got.innerText"), page.evaluate("picks")) == (True, "Corporate Website", 1), row
    f.close()


SKILL_LIST = """<!doctype html><label for=q>Type to Add Skills *</label><div><input id=q role=combobox aria-haspopup=listbox enterkeyhint=search required placeholder=Search autocomplete=off style="width:240px"><div id=got></div></div><p><label>Name <input></label></p><script>
const K = ['Python (Programming Language)', 'PyTorch', 'Apache Spark', 'Java', 'JavaScript'], mine = [];
const shut = () => document.getElementById('pop')?.remove();
const list = names => { shut(); const u = document.createElement('div'); u.id = 'pop'; u.setAttribute('role', 'listbox'); u.style.cssText = 'position:absolute;top:120px;left:8px;width:240px;background:#fff'; if (!names.length) u.innerHTML = '<div role=option>No Items.</div>'; for (const n of names) { const x = document.createElement('div'); x.setAttribute('role', 'option'); x.textContent = n; x.onclick = () => { mine.push(n); q.value = ''; got.innerHTML = '<ul role=listbox aria-label="items selected">' + mine.map(m => `<li role=option>${m}</li>`).join('') + '</ul>'; }; u.append(x); } document.body.append(u); };
q.onclick = () => list([]); q.onkeydown = e => { if (e.key === 'Escape') shut(); if (e.key === 'Enter') { const w = q.value.toLowerCase(); setTimeout(() => list(w ? K.filter(k => k.toLowerCase().includes(w)) : []), 300); } };</script>"""


@pytest.mark.parametrize("needed", [True, False])
def test_a_list_of_skills_gets_each_skill_it_knows(page, needed):
    """Workday never marks it; its skills stayed empty on every form of 2027-01-01."""
    from src.atsapply.forms.fill import Form
    page.set_content(SKILL_LIST if needed else SKILL_LIST.replace("Skills *", "Skills").replace(" required ", " "))
    f = Form(page, lambda q, *a: "Big Data" if "Skills" in q else None, skills=["Big Data", "Python", "Spark", "Script", "Java"])
    f.page()
    assert page.evaluate("mine") == ["Python (Programming Language)", "Apache Spark", "Java"] and f.rows[0]["filled"] and page.evaluate("q.value") == "", f.rows[0]
    f.close()


def test_a_note_for_a_screen_reader_is_no_skill(page):
    """The box says "Expanded" about itself while its list is open, in words its description points to."""
    from src.atsapply.forms.fill import Form
    page.set_content(SKILL_LIST.replace("autocomplete=off", "autocomplete=off aria-describedby=say").replace("<div id=got></div>", "<div id=say aria-hidden=true style=\"position:absolute;left:300px;top:28px\">0 items selected</div><div id=got></div>").replace("const list = names => { shut();", "const list = names => { shut(); say.textContent = 'Expanded';").replace("const shut = () => document.getElementById('pop')?.remove();", "const shut = () => { document.getElementById('pop')?.remove(); say.textContent = mine.length + ' items selected'; };"))
    f = Form(page, lambda q, *a: "Big Data" if "Skills" in q else None, skills=["Big Data", "Python", "Java"])
    f.page()
    assert page.evaluate("mine") == ["Python (Programming Language)", "Java"] and f.rows[0]["filled"], f.rows[0]
    f.close()


def test_an_answer_the_site_puts_in_itself_a_while_later(page):
    from src.atsapply.forms.page import Page
    from src.atsapply.forms.act import Hand
    page.set_content("<!doctype html><label id=l>Country *</label><button id=c aria-haspopup=listbox aria-labelledby=l>Select One</button><p><label>Name <input></label></p>")
    p = Page(page)
    b = next(x for x in p.boxes() if x["question"] == "Country")
    page.evaluate("c.textContent = 'India'")
    assert b["held"] == "" and Hand(p, ()).put(b, "India") == "" and Hand(p, ()).put(b, "Iceland") != ""
    p.close()


def test_the_list_of_what_is_picked_is_no_question_of_its_own(page):
    """It comes up with the pick, beside the line: that box's answer, whether or not the options say they are chosen."""
    from src.atsapply.forms.page import Page
    from src.atsapply.forms.act import Hand
    page.set_content("""<!doctype html><div><label for=q>How did you hear about us? *</label><div><input id=q role=combobox aria-haspopup=listbox required placeholder=Search style="width:240px"><div><ul role=listbox tabindex=0 aria-label="items selected"><li role=presentation><div role=option aria-label="Job Board, press delete to clear value.">Job Board</div></li></ul></div></div></div><p><label>Name <input></label></p>""")
    p = Page(page)
    got = p.boxes()
    assert [(b["question"], b["held"]) for b in got] == [("How did you hear about us?", "Job Board"), ("Name", "")]
    assert Hand(p, ()).facts(got[0])["kept"] == ["Job Board"]
    p.close()


def test_a_list_whose_options_are_letters_is_no_date(page):
    """The box holds "M" and its title says it again: no day and month of a date."""
    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html><p><input aria-label=Gender type=text placeholder='No Selection' title=M role=combobox aria-required=true aria-controls=u value=M></p><p><label>Start <input placeholder='MM/YYYY'></label></p>")
    p = Page(page)
    assert [(b["question"], b["kind"]) for b in p.boxes()] == [("Gender", "list"), ("Start", "date")]
    p.close()


def test_the_window_that_offers_the_ways_to_apply_is_not_closed(page):
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><h1>Data Engineer</h1><button>Apply</button><div role=dialog aria-label="Start Your Application" style="position:fixed;top:50px;left:50px;width:300px;height:200px;background:#fff"><button aria-label=Close>x</button><h2>Start Your Application</h2><a role=button href="#a">Autofill with Resume</a><a role=button href="#b">Apply Manually</a></div>""")
    p = Page(page)
    assert p.gather("cover") == []
    page.evaluate("document.querySelectorAll('[role=dialog] a').forEach(x => x.remove())")
    assert len(p.gather("cover")) == 1  # with nothing to choose it is only in the way
    p.close()


def test_a_page_that_takes_its_time_to_go_on_has_not_refused(page):
    """Nothing is marked wrong and the next step comes after six seconds: pressed once, and waited for."""
    from src.atsapply.forms.fill import Form, role
    page.set_content("""<!doctype html><div id=o><label><input type=checkbox required> I give consent *</label></div><button id=n onclick="window.n_ = (window.n_ || 0) + 1; setTimeout(() => { o.innerHTML = '<h2>Review</h2><p>All you said.</p>'; n.textContent = 'Submit'; }, 6000)">Next</button>""")
    f = Form(page, lambda *a: True)
    f.page()
    assert f.onward(next(b for b in f.p.gather("buttons") if role(b) == "next")) == "" and page.evaluate("window.n_") == 1, (f.said(), f.rows, page.evaluate("window.n_"))
    f.close()


def test_what_a_page_says_while_it_saves_is_no_complaint():
    from src.atsapply.forms.fill import Form
    assert not Form.complains("Name\nRequired *", "Name\nRequired *\nSaving...")
    assert Form.complains("Name", "Name\nThe field From is required and must have a value.")


def test_a_pick_inside_a_wrapper_that_draws_no_box(page):
    from src.atsapply.forms.page import Page
    from src.atsapply.forms.act import Hand
    page.set_content("""<!doctype html><section><div style="display:contents"><div><label for=q>How did you hear about us? *</label><div><input id=q role=combobox aria-haspopup=listbox required placeholder=Search style="width:240px"><ul role=listbox aria-label="items selected"><li role=presentation><div role=option><p>Job Board</p></div></li></ul></div></div></div></section><section><p><label>Name <input></label></p></section>""")
    p = Page(page)
    b = p.boxes()[0]
    assert b["held"] == "Job Board" and Hand(p, ()).facts(b)["kept"] == ["Job Board"]
    p.close()


def test_a_resume_that_is_in_already_is_not_sent_again(page, tmp_path):
    """A draft that is opened again lists the file with its delete button; the box beside it is empty and would take a second."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Test_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    row = lambda n: f"<div class=i><div><span>{n}</span><p>70 KB</p></div><div><button type=button aria-label='Delete {n}'>x</button></div></div>"
    for there, want in ((row("Asha_Test_Resume.pdf"), 1), ("", 1), (row("Other.pdf"), 2)):
        page.set_content(f"<!doctype html><p><label>Job Title <input></label> <button type=button>Delete</button></p><div><h4>Resume/CV</h4><div><div><button type=button>Select files</button><input type=file id=c style='display:none'></div><div id=l>{there}</div></div></div><script>c.onchange = () => setTimeout(() => {{ l.insertAdjacentHTML('beforeend', `<div class=i><div><span>${{c.files[0].name}}</span></div><button type=button aria-label='Delete ${{c.files[0].name}}'>x</button></div>`); c.value = ''; }}, 400);</script>")
        f = Form(page, lambda *a: None, upload=str(cv))
        f.page()
        assert page.evaluate("document.querySelectorAll('.i').length") == want and [r["filled"] for r in f.rows if r["kind"] == "file"] == [True], (there, f.rows)
        f.close()


def test_a_count_of_picks_is_no_pick(page):
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><div><label for=q>Type to Add Skills *</label><div><input id=q role=combobox aria-haspopup=listbox required placeholder=Search><div>0 items selected</div></div></div><p><label>Name <input></label></p>""")
    p = Page(page)
    assert p.boxes()[0]["held"] == ""
    p.close()


def test_a_group_whose_option_is_in_the_box_already(page):
    """A draft: the box holds an option of a group, and says so a second time in a count. While the list is open the picks are folded away."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><section><div style="display:contents"><div><label for=q>How did you hear about us? *</label><div><input id=q role=combobox aria-haspopup=listbox aria-expanded=false required placeholder=Search aria-describedby=n style="width:240px"><div id=n aria-hidden=true style="position:absolute;left:260px;top:28px">1 item selected, Site - Indeed</div><ul id=got role=listbox aria-label="items selected"><li role=presentation><div role=option><p id=t>Site - Indeed</p></div></li></ul></div></div></div></section><section><p style="margin-top:300px"><label>Name <input></label></p></section><script>
window.picks = 0; const G = {'Job Sites': ['Site - Indeed', 'Site - Naukri'], 'Career Websites': ['Corporate Website']};
const shut = () => { document.getElementById('pop')?.remove(); got.style.display = ''; n.textContent = '1 item selected, ' + t.textContent; };
const list = (names, deep) => { shut(); got.style.display = 'none'; n.textContent = 'Expanded'; const u = document.createElement('div'); u.id = 'pop'; u.setAttribute('role', 'listbox'); u.style.cssText = 'position:absolute;top:90px;left:8px;width:240px;background:#fff'; for (const k of names) { const x = document.createElement('div'); x.setAttribute('role', 'option'); x.setAttribute('aria-selected', String(deep && k === t.textContent)); x.textContent = k; if (!deep) x.append(document.createElement('svg')); x.onclick = () => { if (!deep) return setTimeout(() => list(G[k], true), 60); picks++; t.textContent = k; n.textContent = '1 item selected, ' + k; shut(); }; u.append(x); } document.body.append(u); };
q.onclick = () => list(Object.keys(G)); q.onkeydown = e => { if (e.key === 'Escape') shut(); }; document.addEventListener('mousedown', e => { if (e.target !== q && !e.target.closest('#pop')) shut(); });</script>""")
    for want in ("Site - Indeed", "Site - Naukri"):
        f = Form(page, lambda q, k, o, *a: None if "hear" not in q else want if want in o else "Job Sites")
        assert f.p.boxes()[0]["held"] == "Site - Indeed"
        f.page()
        assert f.rows[0]["filled"] and page.evaluate("t.textContent") == want, f.rows[0]
        f.close()


def test_a_new_account_that_has_to_be_confirmed_first(page):
    """The note about the email comes up a moment after the page; at the door later the site only offers to send it again."""
    from src.atsapply.forms.fill import Form
    new = """<!doctype html><div id=o><h1>Register</h1><label>Email * <input type=email></label><label>Password * <input type=password></label><label>Confirm password * <input type=password></label><button type=button onclick="o.innerHTML = '<h1>Find a job</h1><label>City <input></label>'; setTimeout(() => o.insertAdjacentHTML('beforeend', '<p>Your account has been created. Please verify your email address using the link in the validation email we just sent.</p>'), 900)">Create account</button></div>"""
    page.set_content(new)
    f = Form(page, lambda *a: None)
    assert f.sign_in("a@b.test", "Pw-1", known=False, may_create=True) == "verify" and f.made
    f.close()
    door = """<!doctype html><div id=o><h1>Login</h1><label>Email <input type=email></label><label>Password <input type=password></label><button type=button onclick="o.innerHTML = '<h2>Please validate your account</h2><button type=button onclick=&quot;window.again = (window.again || 0) + 1&quot;>Re-send validation email</button>'">Log in</button></div>"""
    page.set_content(door)
    f, asked = Form(page, lambda *a: None), []
    assert f.sign_in("a@b.test", "Pw-1", known=True, post=lambda *a: asked.append(a)) == "verify" and page.evaluate("window.again") == 1 and len(asked) == 1
    f.close()


def test_a_code_in_a_picture_is_for_a_person(page):
    from src.atsapply.forms.page import Page
    page.set_content("<!doctype html><p>User name: <input name=username></p><p>Please enter the security code from the picture above: <input name=captchaUserInput></p><textarea name=g-recaptcha-response style='display:none'></textarea>")
    p = Page(page)
    assert p.captcha()
    page.evaluate("document.querySelector('[name=captchaUserInput]').remove()")
    assert not p.captcha()
    p.close()


def test_a_very_long_list_is_read_through_once(page):
    from src.atsapply.forms.act import Hand
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><label id=l>Skills</label><button id=c aria-haspopup=listbox aria-labelledby=l>Select One</button><script>window.draws = 0; window.kind = 'Skill';
const shut = () => document.getElementById('u')?.remove(); c.onclick = () => { if (document.getElementById('u')) return shut(); const u = document.createElement('ul'); u.id = 'u'; u.setAttribute('role', 'listbox'); u.style.cssText = 'height:200px;overflow:auto;position:absolute;background:#fff;margin:0;width:200px'; let n = 0; const more = () => { draws++; for (let k = 0; k < 50 && n < 300; k++, n++) { const x = document.createElement('li'); x.setAttribute('role', 'option'); x.textContent = kind + ' ' + n; u.append(x); } }; more(); u.onscroll = () => { if (u.scrollTop + 260 > u.scrollHeight) more(); }; document.body.append(u); };
document.onkeydown = e => { if (e.key === 'Escape') shut(); };</script>""")
    counts = []
    for kind in ("Skill", "Skill", "Tool"):
        page.evaluate("k => { kind = k; draws = 0; }", kind)
        p = Page(page)
        got = Hand(p, ()).options(p.boxes()[0])
        assert len(got) == 300 and got[299] == f"{kind} 299"
        counts.append(page.evaluate("draws"))
        p.close()
    assert counts[0] >= 6 and counts[1] == 1 and counts[2] >= 6  # another list is read for itself


def test_a_draft_that_goes_on_at_a_later_step(page):
    """Back at the job, "Complete application" opens the questions of step two: no name and no e-mail there, and still the form."""
    from src.atsapply.forms.reach import is_form, reach
    page.set_content("""<!doctype html><title>t</title><div id=o><h1>Data Engineer</h1><p>Your draft is saved.</p><button type=button onclick="go()">Complete application</button></div><script>window.onward_ = 0;
const go = () => { o.innerHTML = `<h1>Data Engineer</h1><label><input type=checkbox required> I hereby declare that all the information is true. *</label><p>Do you work for our auditor?</p><label><input type=checkbox> Yes</label><p><label>Are you legally eligible to work in the country in which this job is located? * <select required><option value="">Select an option<option>Yes<option>No</select></label></p><p><label>Expected minimum annual salary * <input required></label></p><button type=button onclick="onward_++">Continue</button>`; };</script>""")
    assert reach(page)[1] == "form" and page.evaluate("onward_") == 0
    box = lambda q, k="list": {"question": q, "kind": k, "input": "", "must": False}
    assert not is_form([box("Salary range"), box("Department"), box("Country"), box("Work type")])  # what a page of jobs is narrowed by


def test_the_only_option_of_a_group_that_is_in_the_box_already(page):
    from src.atsapply.forms.fill import Form
    s = Path(__file__).read_text()
    s = s[s.index("def test_a_group_whose_option_is_in_the_box_already"):]
    html = s[s.index('"""<!doctype') + 3:s.index('</script>"""')] + "</script>"
    page.set_content(html.replace("Site - Indeed", "Careers Site").replace("'Job Sites': ['Careers Site', 'Site - Naukri']", "'Job Sites': ['Careers Site']"))
    f = Form(page, lambda q, k, o, *a: None if "hear" not in q else "Job Sites" if "Job Sites" in o else "Careers Site")
    f.page()
    assert f.rows[0]["filled"] and page.evaluate("[t.textContent, picks]") == ["Careers Site", 0], f.rows[0]
    f.close()


def test_each_box_tells_its_own_name(page):
    """For a box whose label is wrong; it is no part of what a box is known by, which an id drawn anew would change."""
    page.set_content("<!doctype html><p><label for=lastNameLocal>Local Given Name(s)</label><input name=x id=lastNameLocal></p>")
    p = Page(page)
    b = p.boxes()[0]
    assert b["ident"] == "x lastNameLocal" and "lastNameLocal" not in str(b["key"])
    p.close()


def test_lists_whose_options_are_whole_sentences(page):
    """What was picked is 220 characters long and makes the button high: still that list, and nothing of it in the next one."""
    from src.atsapply.forms.fill import Form
    say = lambda k: f"By checking this box, I consent to the use of tools in the recruitment process and to the processing of my personal information in accordance with the Notice in evaluating my application, part {k}, and I can take this back at any time."
    one = lambda k: f"""<div><fieldset><legend>Question {k} about consent<abbr>*</abbr></legend><div style="width:344px"><button type=button aria-haspopup=listbox aria-label=" Select One Required" id=b{k} style="width:300px" onclick="go({k})">Select One</button><input type=text id=i{k} tabindex=-1 style="position:absolute;opacity:0;width:1px"></div></fieldset></div>"""
    page.set_content("<!doctype html>" + "".join(one(k) for k in (1, 2, 3)) + """<script>const S = %s;
const shut = () => document.getElementById('u')?.remove(); const go = k => { if (document.getElementById('u')) return shut(); const u = document.createElement('ul'); u.id = 'u'; u.setAttribute('role', 'listbox'); u.style.cssText = 'position:absolute;background:#fff;width:340px;left:360px;margin:0;top:' + document.getElementById('b' + k).getBoundingClientRect().top + 'px'; for (const t of ['Select One', S[k - 1], 'I do not consent.']) { const x = document.createElement('li'); x.setAttribute('role', 'option'); x.textContent = t; x.onclick = () => { const o = document.getElementById('b' + k), n = o.cloneNode(); n.textContent = t; n.setAttribute('aria-label', ' ' + t + ' Required'); n.setAttribute('onclick', `go(${k})`); o.replaceWith(n); document.getElementById('i' + k).value = t; shut(); }; u.append(x); } document.body.append(u); };
document.onkeydown = e => { if (e.key === 'Escape') shut(); };</script>""" % [say(k) for k in (1, 2, 3)])
    f = Form(page, lambda q, *a: None if "3" in q else say(1 if "1" in q else 2))
    f.page()
    assert [(r["filled"], r["why"]) for r in f.rows] == [(True, ""), (True, ""), (False, "no-answer")], f.rows
    assert [(b["question"], b["held"]) for b in f.p.boxes()] == [("Question 1 about consent", say(1)), ("Question 2 about consent", say(2)), ("Question 3 about consent", "")]
    f.close()


def test_a_number_the_site_writes_out(page):
    """0 becomes 0.00 when the box is left: the same number. 15 that became 1,5 or 1.50 is not."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><p><label>Variable pay <input onblur="if (this.value) this.value = Number(this.value).toFixed(2)"></label></p><p><label>Bonus <input onblur="if (this.value) this.value = Number(this.value).toLocaleString('en-US', {minimumFractionDigits: 2})"></label></p>
<p><label>Share <input onblur="if (this.value) this.value = '1,5'"></label></p><p><label>Rate <input onblur="if (this.value) this.value = '1.50'"></label></p>""")
    f = Form(page, lambda q, *a: {"Variable pay": "0", "Bonus": "2500", "Share": "15", "Rate": "15"}[q])
    f.page()
    assert [(r["filled"], r["why"]) for r in f.rows] == [(True, ""), (True, ""), (False, "unknown"), (False, "unknown")], f.rows
    f.close()


FRAME = """<!doctype html><label for=c>Annual pay *</label><div style="position:relative;width:300px"><input id=c role=combobox aria-expanded=false %s readonly required style="width:280px"><div id=l %s style="position:absolute;top:30px;width:280px;min-height:6px;background:#fff"></div></div><p style="margin-top:300px"><button type=button>Next</button></p>
<script>const O = ['0 to 200000 INR', '2,00,000 to 5,00,000 INR', '5,00,000 to 8,00,000 INR', '8,00,000 to 11,00,000 INR'];
const shut = () => { l.replaceChildren(); c.setAttribute('aria-expanded', 'false'); }; c.onclick = () => { if (l.children.length) return shut(); c.setAttribute('aria-expanded', 'true'); for (const t of O) { const w = document.createElement('div'); w.innerHTML = %s; w.firstChild.append(t); w.onclick = () => { c.value = t; shut(); }; l.append(%s); } };
c.onkeydown = e => { if (e.key === 'Escape') shut(); };</script>"""


@pytest.mark.parametrize("ties, frame, row, put", [
    ("", "", "'<div role=option></div>'", "w.firstChild"), ("", "", "'<div role=option></div>'", "w"),
    ("aria-controls=l", "role=listbox", "'<div role=option></div>'", "w.firstChild"), ("", "", "'<li></li>'", "w.firstChild"), ("", "", "'<div class=row></div>'", "w.firstChild")])
def test_a_list_whose_frame_is_always_there(page, ties, frame, row, put):
    """Only the options come and go: together they are one list, not each a list of its own."""
    from src.atsapply.forms.fill import Form
    html = FRAME % (ties, frame, row, put)
    page.set_content(html.replace("w.onclick =", "w.firstChild.onclick ="))
    seen = []
    f = Form(page, lambda q, k, o, *a: (seen.append(o), "5,00,000 to 8,00,000 INR")[1])
    f.page()
    assert len(seen[0]) == 4, seen
    assert f.rows[0]["filled"] and page.evaluate("c.value") == "5,00,000 to 8,00,000 INR", f.rows
    f.close()


@pytest.mark.parametrize("shape", ["label", "flat"])
def test_an_add_button_whose_section_has_no_heading_of_its_own(page, shape):
    """The boxes above it are the form's, no part of the job: they are still filled."""
    from src.atsapply.forms.fill import Form
    job = "<div class=e><p><label>Company name <input class=c></label></p><p><label>Job title <input class=t></label></p></div>"
    part = {"label": lambda k, w: f"<div><label><b>{k} Details</b></label><div id={w}>{job if w == 'x' else ''}</div><div><a style='cursor:pointer' onclick='add({w})'>+ Add {k} Details</a></div></div>",
            "flat": lambda k, w: f"<h3>{k} Details</h3><div id={w}>{job if w == 'x' else ''}</div><a style='cursor:pointer' onclick='add({w})'>+ Add {k} Details</a>"}[shape]
    page.set_content("<!doctype html><h2>Apply for this job</h2><form onsubmit='return false'><p><label>First name * <input required id=n></label></p><p><label>Available to join (in days) <input id=d></label></p>"
                     + part("Experience", "x") + part("Education", "y") + "<p><label>Anything else <input id=z></label></p></form><script>window.added = 0; const add = w => { added++; w.insertAdjacentHTML('beforeend', `" + job + "`); };</script>")
    said = {"First name": "Asha", "Available to join (in days)": "15", "Company name": "Acme", "Job title": "Engineer", "Anything else": "No"}
    f = Form(page, lambda q, *a: said.get(q), jobs={"work": 1})
    f.page()
    assert page.evaluate("[n.value, d.value, x.querySelector('.c').value, x.querySelector('.t').value, z.value, added]") == ["Asha", "15", "Acme", "Engineer", "No", 0], f.rows
    assert [r["section"] for r in f.rows if r["question"] == "Company name"] == ["Work Experience 1"]
    f.close()


def test_a_file_whose_name_the_page_writes_into_a_box(page, tmp_path):
    """The upload has gone through: its name stands in a line that nobody types in. It is not sent a second time."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content("""<!doctype html><form><div id=u><label for=f>Upload resume</label><input type=file id=f onchange="sent++; setTimeout(() => { u.style.display = 'none'; r.hidden = false; r.firstChild.value = f.files[0].name; }, 600)"></div><div id=r hidden><input name=fileName></div>
<p><label>First name * <input required></label></p></form><script>window.sent = 0;</script>""")
    f = Form(page, lambda q, *a: "Asha" if "First" in q else None, str(cv))
    f.page()
    assert [(r["kind"], r["filled"]) for r in f.rows if r["answer"]] == [("file", True), ("text", True)] and page.evaluate("sent") == 1, f.rows
    f.close()


def test_an_emailed_link_is_given_the_time_it_needs(page):
    """The page it opens signs in by itself, some seconds later, and only then drops the key from its address."""
    from src.atsapply.forms.fill import Form
    door = "<!doctype html><h1>Sign in</h1><label>Email Address * <input type=email></label><button type=button>Send me a sign-in link</button>"
    land = "<!doctype html><p>Career Portal</p><script>if (location.search) setTimeout(() => { localStorage.inside = 1; history.replaceState(0, '', '/home'); document.body.insertAdjacentHTML('beforeend', '<h1>Welcome</h1>'); }, 5000);</script>"
    page.route("https://jobs.test/**", lambda r: r.fulfill(content_type="text/html", body=land if "oobCode" in r.request.url else door))
    page.goto("https://jobs.test/login")
    f = Form(page, lambda *a: None)
    assert f.sign_in("a@b.test", "Pw-1", known=True, post=lambda *a: ("link", "https://jobs.test/?mode=signIn&oobCode=Ab12Cd34Ef56Gh78")) == "in"
    assert page.evaluate("localStorage.inside") == "1" and page.url == "https://jobs.test/home"
    f.close()


@pytest.mark.parametrize("taken", [True, False])
def test_the_old_note_to_verify_stands_over_the_sign_in_once_the_link_was_opened(page, monkeypatch, taken):
    """The account is confirmed, and its sign-in page still says to: signed in, once. Still said after that: it is so."""
    from src.atsapply import apply as ap
    from src.autofill import facts
    note = "<div role=alert data-automation-id=errorMessage>An email has been sent to you. Please verify your account.</div>"
    door = note + "<input data-automation-id=email><input type=password data-automation-id=password><button data-automation-id=signInSubmitButton onclick='go()'>Sign In</button>"
    inside = "<button data-automation-id=pageFooterNextButton>Next</button>" if taken else door
    page.route("https://acme.wd3.myworkdayjobs.com/**", lambda r: r.fulfill(content_type="text/html", body="<!doctype html><body>" + door + "<script>window.sent = 0; const go = () => { sent++; setTimeout(() => { document.body.innerHTML = " + repr(inside) + "; }, 900); };</script>"))
    page.goto("https://acme.wd3.myworkdayjobs.com/en-US/Jobs/login")
    for name, what in {"_wd_known": lambda *a: None, "_wd_remember": lambda *a: None, "_wd_is_refused": lambda *a: False, "_wd_clear_refused": lambda *a: None,
                       "_wd_note_refused": lambda *a: pytest.fail("no refusal"), "_wd_confirm": lambda *a, **k: True, "wd_password": lambda: "Pw-1"}.items():
        monkeypatch.setattr(ap, name, what)
    monkeypatch.setattr(facts, "load_facts", lambda *a: type("F", (), {"values": {"email": "a@b.test"}})())
    assert ap.wd_sign_in(page, page.url) == ("form" if taken else "verify") and page.evaluate("sent") == 1


def test_a_date_in_parts_does_not_go_by_the_name_of_its_first_part(page):
    """Asked as a whole date: under the name of its month box it would be taken for a month."""
    page.set_content("""<!doctype html><fieldset><legend>From *</legend><div role=group><input role=spinbutton aria-label=Month placeholder=MM id=job-7--startDate-dateSectionMonth-input style="width:40px">/<input role=spinbutton aria-label=Year placeholder=YYYY id=job-7--startDate-dateSectionYear-input style="width:60px"></div></fieldset><p><label>City <input id=city></label></p>""")
    p = Page(page)
    b = {x["question"]: x for x in p.boxes()}
    assert next(x for q, x in b.items() if q.startswith("From"))["kind"] == "date" and [x["ident"].strip() for x in b.values()] == ["", "city"], b
    p.close()


@pytest.mark.parametrize("q,options,took", [
    ("Current City", ["Kochi, Kochi-Ken, Japan"], ""),
    ("Location (City)", ["Kochi, Japan"], ""),
    ("Current City", ["Kochi, Ernakulam, Keralam, IND"], "Kochi, Ernakulam, Keralam, IND"),
    ("Current City", ["Kochi"], "Kochi"),
    ("Preferred work location", ["London, United Kingdom"], "London, United Kingdom"),
])
def test_a_town_of_the_same_name_in_another_country_is_never_the_applicants(page, q, options, took):
    """The answers were given one option, and gave it back: the form stops there, and nothing is picked."""
    from src.atsapply.forms.fill import Form
    page.set_content(f"""<!doctype html><form><p><label for=a>{q} *</label><button type=button id=a aria-haspopup=listbox onclick="l.hidden = !l.hidden">Select</button></p>
<ul id=l role=listbox hidden>{"".join(f'<li role=option onclick="a.textContent = this.textContent; l.hidden = true">{o}</li>' for o in options)}</ul></form><script>onkeydown = e => {{ if (e.key === "Escape") l.hidden = true; }}; onmousedown = e => {{ if (!l.contains(e.target) && e.target !== a) l.hidden = true; }};</script>""")
    f = Form(page, lambda q, k, o, b: o[0] if o else None, home=("Ernakulam", "Kerala", "Keralam", "India", "IND", "IN"))
    row = f.page()[0]
    assert (page.inner_text("#a"), row["filled"], row["why"]) == (took or "Select", bool(took), "" if took else "no-option"), row
    f.close()


def test_a_door_that_shows_no_box_until_an_account_is_asked_for(page):
    """Only other companies' accounts, which are not used, and a button to make one's own: that one, never the others."""
    from src.atsapply.forms.reach import reach
    door = "<h2>Sign in</h2><p>Employees: <a href=/in target=_blank>Sign in here</a></p>" + "".join(f"<button type=button onclick='bad++'>Sign in using {x}</button>" for x in ("Microsoft", "Google")) + "<p>First time here? <button type=button onclick=\"d.innerHTML=m.innerHTML\">Create an account</button></p>"
    make = "<h2>Create an account</h2><label>Email <input type=email></label><label>Password <input type=password></label><label>Confirm password <input type=password></label><button type=button>Create account</button>"
    page.route("https://jobs.test/**", lambda r: r.fulfill(content_type="text/html", body="<!doctype html><script>window.bad = 0;</script>" + (f"<div id=d>{door}</div><template id=m>{make}</template>" if "/g" in r.request.url else "<h1>Data Engineer</h1><p>Build pipelines.</p><a href=/g>Apply now</a>")))
    page.goto("https://jobs.test/")
    seen = []
    assert reach(page, enter=lambda p: seen.append(p.locator("input[type=password]").count()) or "no account")[1] == "sign-in" and seen == [2] and page.evaluate("bad") == 0


def test_oracle_says_something_before_its_form_opens(page, monkeypatch):
    from src.atsapply import oracle
    page.route("https://jobs.test/**", lambda r: r.fulfill(content_type="text/html", body="""<!doctype html><button onclick="setTimeout(() => w.show(), 700)">Apply Now</button><dialog id=w><h2>Before you apply</h2><button aria-label=Close onclick="w.close()">×</button><button onclick="w.close(); document.title = 'form'">OK</button></dialog>"""))
    monkeypatch.setattr(oracle, "state", lambda p: "form" if p.title() == "form" else "")
    monkeypatch.setattr(oracle, "_until", lambda p, *a: oracle.state(p) or "none")
    oracle.enter(page, "https://jobs.test/job/1", "Acme", "a@b.test", __import__("re").compile("no longer"))
    assert page.title() == "form"


def test_the_resume_goes_in_before_the_jobs_it_would_draw_anew(page, tmp_path):
    """The site reads the resume and makes the entries itself: filled before that, they would be lost and asked again as loose boxes."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "Asha_Rao_Resume.pdf"
    cv.write_bytes(b"%PDF-1.4")
    job = lambda c, t: f"<div><p><label>Company name <input class=c value='{c}'></label></p><p><label>Job title <input class=t value='{t}'></label></p></div>"
    page.set_content(f"""<!doctype html><form onsubmit="return false"><div id=u><label for=f>Upload resume</label><input type=file id=f></div><p id=nm></p><p><label>First name * <input required id=n></label></p>
<div><h3>Experience details</h3><div id=x>{job("", "")}</div><button type=button onclick="x.insertAdjacentHTML('beforeend', `{job("", "")}`)">+ Add experience</button></div></form>
<script>f.onchange = () => setTimeout(() => {{ nm.textContent = f.files[0].name; x.innerHTML = `{job("Acme Limited", "Dev")}{job("Beta Limited", "Trainee")}`; }}, 500);</script>""")
    said = {"First name": "Asha", "Company name": "Acme", "Job title": "Engineer"}
    f = Form(page, lambda q, *a: said.get(q), str(cv), jobs={"work": 1})
    f.page()
    assert page.evaluate("[n.value, [...document.querySelectorAll('.c')].map(e => e.value), document.querySelector('.t').value]") == ["Asha", ["Acme", "Beta Limited"], "Engineer"], f.rows
    assert [r["section"] for r in f.rows if r["question"] == "Company name"] == ["Work Experience 1"], f.rows
    f.close()


SEALED = """<!doctype html><style>x-option{display:block}</style><h2>Preliminary questions</h2><form-part></form-part><p><label>Notice <input id=z></label></p><script>
const el = (n, html, after) => customElements.define(n, class extends HTMLElement { connectedCallback() { if (this.shadowRoot) return; this.attachShadow({mode: 'open'}).innerHTML = html; if (after) after(this, this.shadowRoot); } });
el('x-tip', `<style>:host{display:block}.w{display:none;opacity:0;position:absolute}</style><span class=c-tip><span class=c-tip-slot><slot></slot></span><div role=tooltip class=w><div><x-text></x-text></div></div></span>`, (h, r) => { r.querySelector('x-text').textContent = h.textContent; });
el('x-text', `<p style="margin:0"><slot></slot></p>`);
el('x-cut', `<style>:host{display:block}</style><x-tip><div class=cut><slot></slot></div></x-tip>`);
el('x-item', `<style>:host{display:block}div{display:flex;padding:8px 16px}div.active{background:#eef3ee}</style><div role=option class="item"><slot name=pre></slot><x-text class=content><slot name=text></slot></x-text></div><span style="visibility:hidden;position:absolute;width:0;height:0;overflow:hidden"><slot></slot></span>`);
el('x-option', `<x-item><x-cut class=copy></x-cut><div slot=text class=default><div class=oc><x-text><x-cut class=t></x-cut></x-text></div></div></x-item>`, (h, r) => { for (const x of r.querySelectorAll('x-cut')) x.textContent = h.getAttribute('label'); });
el('form-part', `<style>.grid{position:relative}.menu{POSITION;left:0;right:0;top:60px;max-height:280px;overflow:auto;background:#fff}</style><div class=grid><label for=q>Please enter your Annual Current CTC in INR *</label><div><input id=q role=combobox aria-expanded=false autocomplete=off style="width:600px"></div><div id=menu role=listbox class=menu></div></div>`, (h, r) => {
  const q = r.getElementById('q'), m = r.getElementById('menu'), all = BANDS;
  const show = w => { m.innerHTML = ''; for (const o of all.filter(o => o.toLowerCase().includes(w.toLowerCase()))) { const x = document.createElement('x-option'); x.setAttribute('label', o); x.onclick = () => { q.value = o; m.innerHTML = ''; q.setAttribute('aria-expanded', false); }; m.append(x); } const f = m.firstChild; if (f) f.shadowRoot.querySelector('x-item').shadowRoot.querySelector('div').classList.add('active'); q.setAttribute('aria-expanded', true); };
  q.onfocus = q.onclick = () => m.firstChild || show(''); q.oninput = () => show(q.value); q.onblur = () => setTimeout(() => { m.innerHTML = ''; if (!all.includes(q.value)) q.value = ''; }, 150); q.onkeydown = e => { if (e.key === 'Escape') m.innerHTML = ''; }; });
</script>"""


@pytest.mark.parametrize("where", ["position:absolute", "position:relative"])
def test_a_list_whose_options_are_each_sealed_in_a_part_of_their_own(page, where):
    """A box is only as good as the options seen: the first band alone was taken for the whole list, and picked (NielsenIQ, 2026-12-28)."""
    import json
    from src.atsapply.forms.fill import Form
    bands = ["0 to 200000 INR", "2,00,000 to 5,00,000 INR", "5,00,000 to 8,00,000 INR"] + [f"{k},00,000 to {k + 5},00,000 INR" for k in range(8, 60, 5)]
    page.set_content(SEALED.replace("BANDS", json.dumps(bands)).replace("POSITION", where))
    seen = []
    f = Form(page, lambda q, k, o, b: seen.append(o) or ("2,00,000 to 5,00,000 INR" if "CTC" in q else None))
    f.page()
    assert seen[0] == bands and page.evaluate("document.querySelector('form-part').shadowRoot.getElementById('q').value") == "2,00,000 to 5,00,000 INR", (seen[0], f.rows[0])
    f.close()
