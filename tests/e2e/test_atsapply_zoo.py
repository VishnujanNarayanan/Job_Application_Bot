"""The ATS bot (src/atsapply/apply.py) on a Greenhouse-shaped zoo page (#290).

The userscript fills the whole page in auto mode and uploads the tailored PDF
itself; the bot checks, presses Submit and reads the confirmation. Made-up
data; the endpoint is answered in-process, nothing touches a real site.
"""

from __future__ import annotations

import base64
import json
import re

import pytest

pytest.importorskip("playwright.sync_api")

import structlog  # noqa: E402

from src.atsapply import apply as ats  # noqa: E402
from src.atsapply import sites  # noqa: E402
from src.autofill.matcher import ats_of, match_form  # noqa: E402
from tests.e2e.harness import FAKE_PDF, ZOO, Zoo  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

JOB_ID = "greenhouse-exampleco-1234567"
FORM = sites.apply_url("ats:greenhouse", JOB_ID, "https://example.com/careers/?gh_jid=1234567")


def _job(url: str = FORM) -> dict:
    return {"job_id": JOB_ID, "site": "ats:greenhouse", "url": "https://example.com/careers/?gh_jid=1234567",
            "apply_url": url, "role": "Data Engineer", "company": "Example Co"}


@pytest.fixture
def board(browser, tmp_path, monkeypatch):  # noqa: F811
    context = browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 1000})
    zoo = Zoo(context, tmp_path)
    html = (ZOO / "greenhouse.html").read_text()
    context.route("https://job-boards.greenhouse.io/**", lambda r, q: r.fulfill(status=200, content_type="text/html", body=html))
    context.route("https://www.google.com/recaptcha/**", lambda r, q: r.fulfill(status=200, content_type="text/html",
                                                                               body="<p>Select all images with buses</p>"))

    def forward(req: dict) -> dict:
        """The bot's request path, answered by the real matcher over fake facts."""
        url = req["url"]
        if "/resume/" in url:
            return {"status": 200, "text": "", "b64": base64.b64encode(FAKE_PDF).decode(), "type": "application/pdf"}
        body = json.loads(req.get("data") or "{}")
        out: dict = {}
        if url.endswith("/autofill/match"):
            out = {"decisions": match_form(body["fields"], zoo.facts(), {"company": "Example Co"}, site=ats_of(body["url"]),
                                           prefilled=body.get("prefilled"), auto=bool(body.get("auto"))),
                   "resume": {"url": "http://localhost:8000/resume/j.pdf", "filename": ats.settings.resume_filename},
                   "job": {}}
        elif "/autofill/site" in url:
            out = {"selectors": []}
        return {"status": 200, "text": json.dumps(out), "b64": None, "type": "application/json"}

    monkeypatch.setattr(ats, "_forward", forward)
    # atsapply.ai_answers drafts its answers itself, past the drafts_on switch: never a real LLM here.
    monkeypatch.setattr("src.autoapply.drafts.draft", lambda q, job=None: None)
    for name in ("SHOTS", "FAILURES", "APPLIED"):
        monkeypatch.setattr(ats, name, tmp_path / name.lower())
    yield context
    context.close()


def _apply(board, url: str = FORM, dry_run: bool = False):
    page = board.new_page()
    out = ats.apply(page, _job(url), dry_run=dry_run, log=structlog.get_logger())
    return page, out


def test_apply_url_opens_greenhouses_own_form() -> None:
    assert FORM == "https://job-boards.greenhouse.io/embed/job_app?for=exampleco&token=1234567"
    # A board name with dashes keeps them; the job number is the last part.
    assert sites.apply_url("ats:greenhouse", "greenhouse-acme-labs-42", "x").endswith("for=acme-labs&token=42")
    assert sites.apply_url("ats:lever", "lever-x-1", "https://jobs.lever.co/x/1", "https://jobs.lever.co/x/1/apply") \
        == "https://jobs.lever.co/x/1/apply"


def test_dry_run_fills_and_uploads_but_does_not_submit(board) -> None:
    page, out = _apply(board, dry_run=True)
    assert out.status == "dry_run", out
    assert page.evaluate("() => window.__submitted") is None
    assert ats.Path(out.screenshot).exists()
    assert out.review and "Test" in out.review_text
    assert page.evaluate("() => document.getElementById('resume').files.length") == 1


def test_live_run_submits_and_reads_the_confirmation(board) -> None:
    page, out = _apply(board)
    assert out.status == "applied", out
    sent = page.evaluate("() => window.__submitted")
    assert sent["first"] == "Test" and sent["email"] == "test@example.com"
    assert sent["sponsor"] == "No"            # citizen of the job's country: no sponsorship
    assert sent["resume"].endswith(".pdf")    # the tailored PDF, uploaded by the userscript
    # "Careers page" is in two options: the company's own, not the college one listed first.
    assert sent["heard"] == "Example Co Careers Page"


def test_custom_dropdown_answers_are_read_back(board) -> None:
    """Greenhouse's dropdowns keep the choice beside an empty input: the bot must still see it
    as answered (no false "Empty"), and the review shows what was chosen."""
    page, out = _apply(board, dry_run=True)
    assert out.status == "dry_run", out
    assert ats.empty_required(page) == []
    # The hidden box each dropdown keeps for the browser's own "required" check is no question.
    assert not any(f["question"].startswith("Select") for f in page.evaluate("() => window.__jabFieldsNow()"))
    assert "sponsorship to work in India? *: No" in out.review_text, out.review_text


def test_advert_saying_thank_you_is_not_a_confirmation() -> None:
    """The form page says "Thank you for your interest" before anything is sent: that alone
    is not success. Only new words, a new address or the form gone count."""
    assert sites.GENERIC_SUCCESS.search("Thank you for your interest in Example Co")


def test_closed_job(board) -> None:
    _, out = _apply(board, FORM + "&closed=1")
    assert out.status == "closed", out


def test_captcha_stops_the_job(board) -> None:
    page, out = _apply(board, FORM + "&captcha=1")
    assert out.status == "captcha", out
    assert page.evaluate("() => window.__submitted") is None


def test_emailed_code_stops_after_submit(board) -> None:
    _, out = _apply(board, FORM + "&code=1")
    assert out.status == "email_code", out


def test_no_confirmation_after_submit_is_never_retried(board, monkeypatch) -> None:
    """Submit pressed, nothing shown: it may have gone through, so "unconfirmed" (final), not an error."""
    monkeypatch.setattr(ats, "CONFIRM_WAIT_S", 3.0)
    page, out = _apply(board, FORM + "&silent=1")
    assert out.status == "unconfirmed", out
    assert page.evaluate("() => window.__submitted") is not None
    from src.atsapply.run import RETRY_STATUSES
    assert out.status not in RETRY_STATUSES


def test_a_confirmation_is_kept_as_proof(board, tmp_path) -> None:
    _, out = _apply(board)
    assert out.status == "applied", out
    folder = ats.Path(out.screenshot).parent
    assert folder.parent == tmp_path / "applied" and folder.name.endswith("-sent")
    assert "Thank you for applying" in (folder / "confirmation.txt").read_text()


@pytest.mark.parametrize("mode,why", [
    ("banner=1", "needs corrections"),     # Snowflake (Ashby): a long banner
    ("refuse=1", "requisition"),           # DataMark (Workable): a required field left empty, no message
])
def test_a_refused_form_is_refused_not_unconfirmed(board, monkeypatch, mode, why) -> None:
    """Live 2026-12-09: both were reported "pressed Submit but saw no confirmation" and never
    retried, though the site had kept them (#290). Refused: retried once the cause is fixed."""
    monkeypatch.setattr(ats, "CONFIRM_WAIT_S", 3.0)
    page, out = _apply(board, FORM + "&" + mode)
    assert out.status == "skipped" and "refused" in out.detail, out
    assert any(why in q.lower() for q in out.questions), out.questions
    assert page.evaluate("() => window.__submitted") is None
    from src.atsapply.run import RETRY_STATUSES
    assert out.status in RETRY_STATUSES


def test_an_optional_box_the_site_demands_is_asked_next_time(board, monkeypatch, tmp_path) -> None:
    """Operator, 2026-12-10: a question taken as optional and left empty, that the site then
    refuses to leave empty, is required from then on: asked on the questions bot (or filled)."""
    from src.atsapply import demanded
    monkeypatch.setattr(demanded, "PATH", tmp_path / "demanded.json")
    monkeypatch.setattr(ats, "CONFIRM_WAIT_S", 3.0)
    _, out = _apply(board, FORM + "&demand=1")
    assert out.status == "skipped" and "refused" in out.detail, out
    assert any(q.startswith("Now required: Internal requisition") for q in out.questions), out.questions
    assert "internal requisition reference given by the recruiter" in demanded.load()
    page, out = _apply(board, FORM + "&demand=1")
    assert out.status == "waiting", out
    assert any("requisition" in (a.get("question") or "").lower() for a in out.asks), out.asks
    assert page.evaluate("() => window.__submitted") is None


def test_levers_location_type_ahead_is_chosen(board) -> None:
    """MoonPay (Lever), live 2026-12-10: "Current location" was typed but never chosen, refused."""
    page, out = _apply(board, FORM + "&leverloc=1")
    assert out.status == "applied", out
    # The place the userscript typed (here the job's city, as the resume says "relocating to"),
    # chosen from the list: the suggestion naming its state and country.
    typed = page.evaluate("() => window.__leverTyped")
    assert page.evaluate("() => window.__leverLocation") == typed and typed.endswith(", India"), typed


def test_workables_yes_no_boxes_are_ticked(board) -> None:
    """JoVE and DataMark (Workable), live: a required Yes / No left unticked, the form refused."""
    page, out = _apply(board, FORM + "&wkradio=1")
    assert out.status == "applied", out
    assert page.evaluate("() => window.__wk") == "false"   # No: a citizen needs no sponsorship


def test_a_form_in_steps_is_filled_page_by_page(board) -> None:
    """SmartRecruiters, 2026-12-11: details, then "Next" to the company's questions and Submit."""
    page, out = _apply(board, FORM + "&steps=1")
    assert out.status == "applied", out
    assert page.evaluate("() => window.__steps") == 2
    assert page.evaluate("() => window.__auth") == "Yes"


def test_a_greyed_submit_is_waited_for(board) -> None:
    """Forbes Advisor (Rippling), 2026-12-11: "no Submit button found" while it was greyed out."""
    page, out = _apply(board, FORM + "&busy=1")
    assert out.status == "applied", out


def test_workables_options_are_read_without_their_icons(board) -> None:
    """CoverGo (Workable), 2026-12-11: every option was asked as "SVGs not supported by this browser."
    (its icon's <desc>); the words are a sibling named by aria-labelledby. The years rule picks 2-4."""
    page, out = _apply(board, FORM + "&wkicons=1")
    assert out.status == "applied", out
    assert page.evaluate("() => window.__wkYears") == "2\u20134 years"


def test_cloudflares_box_after_submit_is_a_captcha(board, monkeypatch) -> None:
    """Weekday (Workable), live 2026-12-09: "Verify you are human" and a stuck "Submitting..."."""
    monkeypatch.setattr(ats, "CONFIRM_WAIT_S", 5.0)
    board.route("https://challenges.cloudflare.com/**", lambda r, q: r.fulfill(
        status=200, content_type="text/html", body="<label><input type=checkbox> Verify you are human</label>"))
    _, out = _apply(board, FORM + "&turnstile=1")
    assert out.status == "captcha", out


def test_an_unknown_question_holds_the_job(board, monkeypatch) -> None:
    """The operator's rule: no guesses. A required question with no saved answer: nothing is sent."""
    import src.autofill.facts as facts_mod
    real = facts_mod.load_facts

    def without(*a, **kw):
        f = real(*a, **kw)
        f.values.pop("citizenship", None)
        return f

    monkeypatch.setattr("tests.e2e.harness.load_facts", without)
    page, out = _apply(board)
    assert out.status == "waiting", out
    assert any("sponsorship" in q.lower() for q in out.questions), out.questions
    assert page.evaluate("() => window.__submitted") is None


def test_no_site_opens_a_tab_and_an_apply_link_opens_here(browser) -> None:  # noqa: F811
    """#290: a new window came up on the operator's screen before it could be minimised."""
    from src.atsapply.run import NO_POPUPS

    context = browser.new_context()
    context.add_init_script(NO_POPUPS)
    context.route("https://acme.example/**", lambda r, q: r.fulfill(status=200, content_type="text/html", body=(
        '<a id="pp" href="https://acme.example/privacy" target="_blank">Privacy policy</a>'
        '<a id="ap" href="https://acme.example/form" target="_blank">Apply for this job</a>')))
    page = context.new_page()
    page.goto("https://acme.example/job")
    assert page.evaluate("() => window.open('https://acme.example/x')") is None
    page.click("#pp")
    page.wait_for_timeout(500)
    assert len(context.pages) == 1 and page.url.endswith("/job")
    page.click("#ap")
    page.wait_for_url("**/form")
    assert len(context.pages) == 1
    context.close()


_SLOTTED = """<!doctype html><html><body><form>
<script>
customElements.define('spl-button', class extends HTMLElement {
  constructor() { super(); this.attachShadow({mode: 'open'}).innerHTML = '<button type="button"><slot></slot></button>'; }
});
</script>
<oc-button data-test="footer-back"><spl-button><span>Back</span></spl-button></oc-button>
<oc-button data-test="footer-submit"><spl-button><span>Submit</span></spl-button></oc-button>
<div id="jab-panel"><button>Submit</button></div>
</form></body></html>"""


def test_a_submit_whose_word_is_slotted_is_found(browser) -> None:  # noqa: F811
    """SmartRecruiters' Submit is <spl-button><span>Submit</span></spl-button>: the shadow <button>
    has no text of its own, its word comes from the slot (MicroStrategy, 2026-12-14)."""
    page = browser.new_context().new_page()
    page.set_content(_SLOTTED)
    b = ats.find_button(page, sites.SUBMIT)
    assert b is not None
    assert not b.evaluate("e => !!e.closest('#jab-panel')")
    assert b.evaluate("e => e.getRootNode() instanceof ShadowRoot")
    assert ats.find_button(page, re.compile(r"^\s*apply\s*$", re.I)) is None


def test_a_datadome_wall_is_a_captcha(browser) -> None:  # noqa: F811
    """DataDome's challenge replaces the whole SmartRecruiters page (Bosch, 2026-12-14): a CAPTCHA,
    never "no application form found" (which retried each job 3 times into the wall)."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    context.route("https://geo.captcha-delivery.com/**", lambda r, q: r.fulfill(
        status=200, content_type="text/html", body="<p>Verification required</p>"))
    context.route("https://jobs.smartrecruiters.com/**", lambda r, q: r.fulfill(
        status=403, content_type="text/html", body=(
            '<html><head><title>smartrecruiters.com</title></head><body style="margin:0">'
            '<iframe src="https://geo.captcha-delivery.com/captcha/?initialCid=x" title="DataDome CAPTCHA" '
            'width="100%" height="100%" style="height:100vh;" frameborder="0"></iframe></body></html>')))
    page = context.new_page()
    page.goto("https://jobs.smartrecruiters.com/oneclick-ui/company/X/publication/1")
    page.wait_for_load_state("load")
    assert ats.captcha(page)
