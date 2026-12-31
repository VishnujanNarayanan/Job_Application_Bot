"""The form zoo: every form design met on live sites, rebuilt with made-up data and
filled by the real userscript in Chromium. Runs in CI before every merge (job
``form-zoo``); skipped where Playwright isn't installed.

    pip install -r requirements-e2e.txt && python -m playwright install chromium --only-shell
    pytest tests/e2e -v

A failure here means a change broke a design that used to work.
"""

from __future__ import annotations

import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from src.atsapply.apply import wd_source  # noqa: E402
from tests.e2e.harness import RESUME_NAME, Zoo, chromium_executable  # noqa: E402


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except PlaywrightError:
            exe = chromium_executable()
            if not exe:
                pytest.skip("no Chromium for Playwright: python -m playwright install chromium --only-shell")
            b = p.chromium.launch(executable_path=exe)
        yield b
        b.close()


@pytest.fixture
def zoo(browser, tmp_path):
    context = browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 2400})
    yield Zoo(context, tmp_path)
    context.close()


def no_errors(page) -> None:
    assert page.errors == [], page.errors


# ---------------------------------------------------------------------------
# Workday
# ---------------------------------------------------------------------------

def test_workday(zoo) -> None:
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually?source=LinkedIn",
                    "workday.html")
    v = lambda sel: zoo.value(page, sel)  # noqa: E731
    pills = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('[data-automation-id="multiselectInputContainer"]')]
        .map(b => [b.querySelector('input').id, [...b.querySelectorAll('[data-automation-id="selectedItem"]')].map(x => x.textContent).join(', ')]))""")
    assert pills["src"] == "Company Website"                    # how did you hear: the company's own site, whatever ?source= says
    assert pills["pc"] == "India (+91)"                         # pre-selected phone code left alone
    assert pills["sc"] == "Example Institute of Technology"     # school search box
    assert pills["fs"] == "Computer Science"                    # field of study, the plain name
    assert (v("#pre"), v("#reg"), v("#pt"), v("#dg")) == ("Mr.", "Maharashtra", "Mobile", "Bachelor of Technology")
    assert v("#ph") == "9000000000"                             # no +91: the form has a code box
    assert (v("#jt"), v("#co"), v("#cw")) == ("Data Engineer", "Acme Analytics", True)
    assert (v("#sm"), v("#sy"), v("#em"), v("#ey")) == ("06", "2025", "", "")  # current job: no end
    assert (v("#gpa"), v("#efy"), v("#ely")) == ("8.1", "2021", "2025")
    assert v("#rf") == RESUME_NAME
    no_errors(page)


def test_a_work_section_by_a_longer_name_is_the_job_entry(zoo) -> None:
    """Jabil's "Work or Other Experience 1" (2026-12-26): its date boxes were read as loose questions, and
    the AI answered "To month" with the wanted pay."""
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually?section=other", "workday.html")
    v = lambda sel: zoo.value(page, sel)  # noqa: E731
    assert (v("#jt"), v("#co"), v("#cw")) == ("Data Engineer", "Acme Analytics", True)
    assert (v("#sm"), v("#sy"), v("#em"), v("#ey")) == ("06", "2025", "", "")


def test_workday_questionnaire_and_one_resume(zoo) -> None:
    """Accenture's Workday (2026-12-18): the question is the fieldset's legend, not the dropdown's
    aria-label " Select One Required"; and one Resume/CV box (drop zone, "Select files", file
    input) gets one copy, even as the script scans the page again."""
    zoo.job = {"found": True, "company": "Acme", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually", "workday_questions.html")
    # A draft's wrong "No" is answered again; and a "No" right after a "Yes" goes into its own
    # question, not the one above whose list is still on screen (Accenture, 2026-12-18).
    # GE Vernova: a Country list that won't close on Escape doesn't stop the dropdowns after it.
    assert zoo.value(page, "#ctry") == "India"
    assert (zoo.value(page, "#q1"), zoo.value(page, "#q2"), zoo.value(page, "#q3")) == ("Yes", "Yes", "No")
    # PayPal's statement over a date box: its last sentence asks for today's date (2026-12-24).
    import datetime
    day = datetime.date.today()
    assert [zoo.value(page, x) for x in ("#ackm", "#ackd", "#acky")] == [f"{day.month:02d}", f"{day.day:02d}", str(day.year)]
    # PUMA's salary box: the whole legend is its question, so the amount, never the currency "INR".
    assert zoo.value(page, "#sal").isdigit(), zoo.value(page, "#sal")
    # No "Company website" in this tree: a search for it shows the categories again, so the
    # choices go on down to "Not Listed", which Workday picks on Enter (Accenture).
    chips = page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    assert chips == ["Not Listed"]
    page.wait_for_timeout(4000)                                   # later scans of the same page
    page.evaluate(zoo.script)                                     # and a second run of the script
    zoo.settle(page, 3000)
    assert page.evaluate("window.__uploads") == 1
    no_errors(page)


def test_a_box_for_robots_is_never_filled(zoo) -> None:
    """Workday's "beecatcher" (PUMA's Create Account): filling it marks the applicant a robot.
    The email beside it, in the same form, is still filled."""
    page = zoo.open("https://puma.wd502.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually", "workday_honeypot.html")
    assert zoo.value(page, "#em") == "test@example.com"
    assert (zoo.value(page, "#web"), zoo.value(page, "#site2")) == ("", "")
    assert (zoo.value(page, "#blank"), zoo.value(page, "#hum")) == ("", "")
    no_errors(page)


def test_leave_blank_if_none_is_not_a_trap(zoo) -> None:
    """An instruction to the applicant: the box is filled when the answer is known, else asked."""
    page = zoo.open("https://job-boards.greenhouse.io/acme/jobs/1", "leave_blank_if_none.html")
    assert (zoo.value(page, "#ln"), zoo.value(page, "#ct")) == ("Person", "Pune")
    sent = [f["label"] for name, body in zoo.calls if name == "/autofill/match" for f in body.get("fields", [])]
    assert any("Robot Framework" in q for q in sent), sent
    no_errors(page)


# ---------------------------------------------------------------------------
# SuccessFactors (HSBC, Yash)
# ---------------------------------------------------------------------------

def test_successfactors(zoo) -> None:
    page = zoo.open("https://career10.successfactors.com/careers?company=acme", "successfactors.html")
    v = lambda sel: zoo.value(page, sel)  # noqa: E731
    assert v("#fname") == RESUME_NAME            # the "+" dialog's file input
    assert v("#cover") == ""                     # the cover-letter tile is left alone
    assert (v("#cc"), v("#ph")) == ("India (+91)", "9000000000")
    assert (v("#c1"), v("#c2")) == ("India", "Maharashtra")
    assert (v("#c3"), v("#c4")) == ("2", "0")    # whole years, rounded up: 2 years, 0 months
    assert (v("#c5"), v("#c6"), v("#c7")) == ("15 Days", "INR", "")
    no_errors(page)


def test_hcltech_ui5_checkbox_with_a_late_aria_checked(zoo) -> None:
    """HCLTech's declaration box: ticked once (not pressed, then clicked back off while its
    aria-checked still lags) and read as ticked at once, so the job is not skipped as unanswered."""
    page = zoo.open("https://careers.hcltech.com/job/x/1-en_US/apply", "hcltech_ui5_checkbox.html",
                    auto={"jobId": "job-1", "noFiles": True})
    state = page.evaluate("""() => { const h = document.getElementById('aadhar');
        const f = window.__jabFieldsNow().find(x => /aadhar/i.test(x.question));
        return [h.checked, window.__clicks, h.shadowRoot.querySelector('[role=checkbox]').getAttribute('aria-checked'), f && f.value, f && f.required]; }""")
    assert state[:2] == [True, 1], state  # ticked once, and left ticked
    assert state[3] == "Yes", state       # read from the box's own "checked", aria-checked or not
    assert state[4] is True, state
    no_errors(page)


# ---------------------------------------------------------------------------
# IBM
# ---------------------------------------------------------------------------

def test_ibm(zoo) -> None:
    page = zoo.open("https://careers.ibm.com/apply", "ibm.html")
    v = lambda sel: zoo.value(page, sel)  # noqa: E731
    assert v("#cvout") == "Uploaded " + RESUME_NAME          # "From Device", never "Without Resume"
    assert v(".ph") == "India"                               # Select2 list loading from a server
    assert v("#cc") == "Acme Analytics"
    assert v("#pw") == "Yes"                                 # past experience: opens the section
    assert (v("#co"), v("#sd"), v("#cur"), v("#pt")) == ("Acme Analytics", "2025-06-01", "Yes", "Data Engineer")
    assert (v("#un"), v("#esd"), v("#eed")) == ("Example Institute of Technology", "2021-08-01", "2025-04-30")
    assert (v("#dm"), v("#dd"), v("#dy")) == ("March", "4", "2000")   # date of birth in three boxes
    assert page.evaluate("() => document.querySelector('input[name=g]:checked').value") == "f"
    assert v("#mr") == "Yes"                                 # hybrid requirement: open to any mode
    assert page.evaluate("() => document.querySelector('input[name=au]:checked').value") == "y"
    no_errors(page)


def test_ibm_availability_date_is_not_an_entry_date(zoo) -> None:
    from datetime import date, timedelta

    page = zoo.open("https://careers.ibm.com/apply", "ibm.html")
    assert zoo.value(page, "#es") == (date.today() + timedelta(days=15)).isoformat()


# ---------------------------------------------------------------------------
# Awkward designs, coverage, learning a missed field
# ---------------------------------------------------------------------------

def test_gallery_of_awkward_designs(zoo) -> None:
    page = zoo.open("https://careers.example.org/apply", "gallery.html")
    v = lambda sel: zoo.value(page, sel)  # noqa: E731
    assert page.evaluate("() => document.querySelector('job-field').shadowRoot.getElementById('fn').value") == "Test"
    assert v("#co") == "Acme Analytics"                       # label above, linked to nothing
    assert page.evaluate("() => document.querySelector('#rg [aria-checked=true]').textContent") == "Yes"
    assert page.evaluate("() => document.getElementById('swi').getAttribute('aria-checked')") == "true"
    assert v("#ed") == "English, Hindi"                       # rich-text editor
    assert v("#np") == "15 days"                              # read-only picker
    assert (v("#cty"), v("#cw")) == ("India", "India")        # hidden select and its widget
    assert v("#ph").replace(" ", "").endswith("9000000000")   # reformatting box keeps the digits
    assert v("#em") == "test@example.com"                     # only takes real typing
    assert zoo.mark(page, ".fancy-select") == "unseen"        # nothing missed silently
    assert zoo.sent("/autofill/debug"), "a snapshot is sent for the unrecognised field"

    page.click("button[type=submit]")
    page.wait_for_timeout(2200)
    assert "the site says: This field is required" in page.evaluate("() => document.querySelector('.fancy-select').title")
    page.evaluate("() => { document.querySelector('.fancy-select').textContent = 'B.Tech'; }")
    page.click("button[type=submit]")
    page.wait_for_timeout(1500)
    missed = [m for b in zoo.sent("/autofill/learn") for m in b.get("missed", [])]
    assert {"selector": "div.fancy-select", "question": "Highest qualification *"} in missed
    no_errors(page)


def test_a_learned_selector_finds_the_missed_field_next_time(zoo) -> None:
    zoo.site_selectors = ["div.fancy-select"]
    page = zoo.open("https://careers.example.org/apply", "gallery.html")
    assert zoo.mark(page, ".fancy-select") in ("review", "optional", "missing")   # seen now, not grey


def test_learning_from_a_submit(zoo) -> None:
    page = zoo.open("https://careers.example.org/apply", "learn.html")
    assert zoo.value(page, "#n") == "Test Person"
    page.check("input[name=pp][value=y]")
    page.fill("#why", "Because.")
    page.click("button[type=submit]")
    page.wait_for_timeout(1500)
    text = zoo.learned_path.read_text()
    assert "Do you hold a valid passport?" in text and "Because." not in text   # essays are never learned
    again = zoo.open("https://careers.example.org/apply", "learn.html")
    assert again.evaluate("() => document.querySelector('input[name=pp]:checked').value") == "y"
    assert zoo.mark(again, "input[name=pp]") == "review"        # learned once: outlined until confirmed


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("page_file,shows", [
    ("upload_drop_only.html", "#out"),        # no input at all: a drop
    ("upload_hidden_input.html", "#out"),     # hidden input inside the area
    ("upload_drop_listener.html", "#out"),    # input ignored: falls back to a drop
    ("upload_plain.html", "#out"),            # plain input; the caption is no second upload
])
def test_resume_uploads(zoo, page_file, shows) -> None:
    page = zoo.open(f"https://{page_file.split('.')[0].replace('_', '-')}.example.org/apply", page_file)
    assert RESUME_NAME in zoo.value(page, shows)
    assert "resume attached" in zoo.panel(page)
    no_errors(page)


# ---------------------------------------------------------------------------
# Chips and toggle buttons
# ---------------------------------------------------------------------------

def test_chips_and_toggles(zoo) -> None:
    page = zoo.open("https://chips.example.org/apply", "chips.html")
    chips = page.evaluate("() => [...document.querySelectorAll('[role=checkbox]')].map(c => c.getAttribute('aria-checked'))")
    assert chips == ["true", "true", "true"]
    pressed = page.evaluate("() => [...document.querySelectorAll('[aria-pressed]')].map(c => c.textContent + '=' + c.getAttribute('aria-pressed'))")
    assert pressed == ["Yes=true", "No=false"]


# ---------------------------------------------------------------------------
# A job opened on a board, applied for on the company site
# ---------------------------------------------------------------------------

def test_board_then_company_site(zoo) -> None:
    zoo.job = {"found": True, "company": "Acme", "role": "Data Engineer"}
    zoo.serve("https://acme.wd3.myworkdayjobs.com/apply", "company_form.html")
    zoo.serve("https://other.example-ats.com/apply", "company_form.html")
    board = zoo.open("https://www.linkedin.com/jobs/view/123/", "board.html", tag="job-9", wait_ms=500)
    assert "remembered this job: Acme" in zoo.panel(board)
    assert zoo.store["jab-pending"]["jobId"] == "job-9"
    site = zoo.open("https://acme.wd3.myworkdayjobs.com/apply", tag=None)
    assert zoo.value(site, "#r") == RESUME_NAME                 # the company's own site: filled for that job
    other = zoo.context.new_page()
    other.goto("https://other.example-ats.com/apply")
    other.evaluate("(s) => { window.__gm = s; }", zoo.store)
    from tests.e2e.harness import GM_SHIM
    other.evaluate(GM_SHIM)
    other.evaluate(zoo.script)
    other.wait_for_timeout(2500)
    assert "Autofill for Acme — Data Engineer" in zoo.panel(other)   # an unrelated site only offers


# ---------------------------------------------------------------------------
# Timing: picked the moment it shows, never more than 8 s
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("delay_ms,expect_pick", [(0, True), (1500, True), (10000, False)])
def test_dropdown_timing(zoo, delay_ms, expect_pick) -> None:
    import time

    zoo.serve("https://slow.example.org/apply", "slow_list.html")
    start = time.monotonic()
    page = zoo.open(f"https://slow.example.org/apply?delay={delay_ms}")
    picked = zoo.value(page, ".ph") == "India"
    elapsed = time.monotonic() - start
    assert picked is expect_pick
    if expect_pick:
        assert elapsed < delay_ms / 1000 + 4.5, elapsed   # soon after the list shows (settle adds ~1.5 s)
    else:
        assert elapsed < 12, elapsed                      # gave up within the 8 s budget
        assert zoo.mark(page, ".select2-selection") == "review"


def test_greenhouse_phone_with_its_own_country_box(zoo) -> None:
    """A "Country" box inside the phone block is the code box: the number goes without +91."""
    page = zoo.open("https://job-boards.greenhouse.io/acme/jobs/1", "greenhouse_phone.html")
    assert zoo.value(page, "#country") == "+91"
    assert zoo.value(page, "#phone") == "9000000000" or zoo.value(page, "#phone").replace("-", "").replace(" ", "") == "9000000000"


@pytest.mark.parametrize("company, question, past_job_here", [
    ("Yext", "Have you been employed by Yext in the past?", True),
    ("Yext", "Have you ever worked for Yext or any of its subsidiaries?", True),
    ("Acme Technologies Inc", "Have you previously been employed by Acme?", True),
    ("Payoneer", "Have you ever worked for us before?", True),
    ("Yext", "Have you worked with Spark before?", False),           # a skill, not a past job
    ("Yext", "Have you worked at a fintech before?", False),
    ("Yext", "Have you worked for a startup in the past?", False),
])
def test_a_past_job_at_this_company_is_known_by_its_name(browser, company, question, past_job_here) -> None:
    """#290: "employed by Yext in the past?" is a past job here (No); one naming no company is not."""
    import re as _re

    from tests.e2e.harness import SCRIPT
    fn = _re.search(r"  function pastEmployerHere\(q\) \{.*?\n  \}\n", SCRIPT.read_text(encoding="utf-8"), _re.S).group(0)
    page = browser.new_page()
    got = page.evaluate("([fn, co, q]) => { window.__jabCompany = co; "
                        "return eval('(' + fn.trim().replace(/^function pastEmployerHere/, 'function') + ')')(q); }",
                        [fn, company, question])
    page.close()
    assert got is past_job_here


def test_ashby_autofill_helper_is_no_question_and_group_titles_say_required(zoo) -> None:
    """#328: Ashby's "Autofill from resume" box was read as a question named after the job's
    "Location" heading (10 jobs waited on it); a group's "required" lives in its title's class."""
    page = zoo.open("https://jobs.ashbyhq.com/exampleco/1111-2222/application", "ashby.html")
    no_errors(page)
    fields = zoo.sent("/autofill/match")[0]["fields"]
    files = [f for f in fields if f["type"] == "file"]
    assert len(files) == 1 and "Resume" in (files[0]["label"] + files[0]["context"])   # the real Resume field only
    assert not any(f["label"] == "Location" for f in fields)
    office = next(f for f in fields if f["label"].startswith("Which office is commutable"))
    teams = next(f for f in fields if f["label"].startswith("Which teams interest you"))
    assert office["required"] is True and teams["required"] is False
    assert zoo.value(page, "#_systemfield_resume") == RESUME_NAME
    assert zoo.value(page, "#autofill") == ""                                            # the helper stays empty
    heard = next(f for f in fields if f["label"].startswith("Where did you hear"))
    assert heard["type"] == "checkbox_group" and heard["required"] is True                # one question, not 5 lone boxes
    assert heard["options"] == ["Recruiter", "Referral", "Website", "Linkedin", "Job alerts email"]
    assert zoo.value(page, "#h3") is True                                                 # "Company website" -> Website



def test_workday_dropdown_options_are_read_by_the_bot(zoo) -> None:
    """JLL's Workday (2026-12-18): a question's dropdown went to the rules (and to Telegram) with no
    options, so an acknowledgement-only list ("I Acknowledge") was asked instead of ticked. The bot
    opens each one first and reads its options."""
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually", "workday_questions.html",
                    auto={"jobId": "job-1", "noFiles": True})
    sent = [f for name, body in zoo.calls if name == "/autofill/match" for f in body.get("fields", [])
            if "artificial intelligence" in (f.get("label") or "")]
    assert sent and "I Acknowledge" in sent[-1].get("options", []), sent
    page.wait_for_timeout(3000)
    assert zoo.value(page, "#ai") == "I Acknowledge"
    assert (zoo.value(page, "#q1"), zoo.value(page, "#q3")) == ("Yes", "No")


def test_dropdowns_not_read_in_one_pass_are_read_in_the_next(zoo) -> None:
    """JLL's Workday (2026-12-18): a page of many dropdowns ran out of the 15 s for reading them, and
    the last two went to Telegram with no options. Those left are read, and answered, in a pass of
    their own (here with a budget so small that each pass reads only one or two)."""
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually", "workday_questions.html",
                    auto={"jobId": "job-1", "noFiles": True, "readBudgetMs": 1})
    page.wait_for_timeout(6000)
    sent = [f for name, body in zoo.calls if name == "/autofill/match" for f in body.get("fields", [])
            if f.get("type") == "combobox" and f.get("label")]
    assert sent and all(f.get("options") or f.get("typeahead") for f in sent), [
        (f["label"][:40], f.get("options")) for f in sent if not f.get("options")]
    assert zoo.value(page, "#ai") == "I Acknowledge"
    assert (zoo.value(page, "#q1"), zoo.value(page, "#q3")) == ("Yes", "No")


def test_how_did_you_hear_picks_inside_a_named_category(zoo) -> None:
    """JLL (2026-12-18): "Company website" is a category there, its one option "JLL Careers"; the
    picker matched options only, chose nothing, and Next was refused."""
    zoo.job = {"found": True, "company": "Acme", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually?tree=jll",
                    "workday_questions.html")
    chips = page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    assert chips == ["JLL Careers"]
    # What the list offered is kept, for a failure's record (Citi, 2026-12-24).
    assert any('"Company Website >"' in t for t in page.evaluate("() => window.__jabPromptTrace"))


def test_a_draft_answer_that_goes_empty_is_filled_on_a_retry(zoo) -> None:
    """JLL (2026-12-18): a saved application showed How Did You Hear answered, so it was left; Workday
    then held it empty and refused the step. The bot's retry looks at every required field that is
    empty now, even one first taken as answered."""
    zoo.job = {"found": True, "company": "Acme", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually?tree=jll&draft=1",
                    "workday_questions.html")
    chips = lambda: page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    page.wait_for_timeout(3500)
    assert chips() == []                                           # dropped, and left as it was
    page.evaluate("() => window.__jabRescan(true)")
    zoo.settle(page, 6000)
    assert chips() == ["JLL Careers"]


def test_a_list_that_fills_late_is_read_again_and_no_longer_asked(zoo) -> None:
    """Dow (2026-12-24): Degree held only "Select One" when read, was filled in a later pass, and was
    still sent to Telegram. A question nothing answers is asked with the section it sits in."""
    zoo.job = {"found": True, "company": "Dow", "role": "Data Engineer", "location": "Navi Mumbai, India"}
    page = zoo.open("https://dow.wd1.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually", "workday_late_list.html",
                    auto={"jobId": "job-1", "noFiles": True, "neverSkip": True})
    page.wait_for_timeout(5000)
    assert "Bachelor" in page.inner_text("#deg")
    sent = [f for name, body in zoo.calls if name == "/autofill/match" for f in body.get("fields", []) if f.get("type") == "checkbox_group"]
    assert sent and sent[-1]["label"].startswith("Are you legally eligible") and sent[-1]["required"], sent
    assert (page.is_checked("#e1"), page.is_checked("#e2")) == (True, False)
    asked = page.evaluate("() => window.__jabFallbacks")
    assert [d["question"].rstrip("*").strip() for d in asked] == ["Dialect strength"], asked
    assert asked[0]["section"].startswith("Languages") and asked[0]["all_options"] == ["Select One", "Foo", "Bar"], asked


@pytest.mark.parametrize("tree", ["citizen", "citizenstuck"])
def test_citizenship_goes_straight_to_the_home_country(zoo, tree) -> None:
    """Medline: the list never scrolls past its first rows, so the answer is searched. Caterpillar (2026-12-24): a list of every country, drawn a few rows at a time, each holding
    "Citizen (X)" and "Non-citizen (X)". Read as its first two rows, and left empty."""
    zoo.job = {"found": True, "company": "Caterpillar", "role": "Data Engineer", "location": "Chennai, India"}
    page = zoo.open("https://cat.wd5.myworkdayjobs.com/en-US/c/job/x/apply/applyManually?tree=" + tree, "workday_questions.html")
    zoo.settle(page, 9000)
    chips = page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    assert chips == ["Citizen (India)"], page.evaluate("() => window.__jabPromptTrace")


def test_a_list_drawn_bit_by_bit_is_read_whole(zoo) -> None:
    """Citi (2026-12-24): How Did You Hear was read as its first two rows ("Advertising", "Agency"),
    none fit, and the job stopped. The rows still to come and those out of view are read too."""
    zoo.job = {"found": True, "company": "Citi", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open("https://citi.wd5.myworkdayjobs.com/en-US/2/job/x/apply/applyManually?tree=citi", "workday_questions.html")
    zoo.settle(page, 9000)
    chips = page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    assert chips == ["Citi Careers Site"], page.evaluate("() => window.__jabPromptTrace")


def test_a_list_squashed_when_it_opens_is_read_once_it_is_all_there(zoo) -> None:
    """Jabil (2026-12-26): the first openings stood 1 px high with two rows of seven. That was kept as the
    whole list, and a search for "career" picked "Amazon Career Choice" again and again."""
    zoo.job = {"found": True, "company": "Acme", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open("https://acme.wd5.myworkdayjobs.com/en-US/2/job/x/apply/applyManually?tree=jabil", "workday_questions.html",
                    auto={"jobId": "job-1", "noFiles": True})
    for _ in range(40):  # read over several passes
        page.wait_for_timeout(500)
        if page.locator("#srcbox [data-automation-id=selectedItem]").count():
            break
    assert wd_source(page, "job-1", structlog.get_logger()) is None, page.evaluate("() => window.__jabPromptTrace")
    chips = page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    assert chips == ["Acme Website"], page.evaluate("() => window.__jabPromptTrace")


def test_a_list_showing_few_choices_is_searched_for_more(zoo) -> None:
    """Citi (2026-12-24): the list shows two adverts and an agency, none true. Its search finds more."""
    zoo.job = {"found": True, "company": "Citi", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open("https://citi.wd5.myworkdayjobs.com/en-US/2/job/x/apply/applyManually?tree=few", "workday_questions.html")
    zoo.settle(page, 9000)
    chips = page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)")
    assert chips == ["Citi Careers Site"], page.evaluate("() => window.__jabPromptTrace")
