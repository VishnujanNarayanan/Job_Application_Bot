"""The Easy Apply bot (src/autoapply/linkedin.py) on a LinkedIn-shaped zoo page.

The page pre-selects an old resume, as LinkedIn does: the bot must upload the
tailored PDF and confirm it is the selected one before going on. Made-up data;
the endpoint is answered in-process, nothing touches LinkedIn.
"""

from __future__ import annotations

import base64
import json

import pytest

pytest.importorskip("playwright.sync_api")

import structlog  # noqa: E402

from src.autoapply import linkedin  # noqa: E402
from src.autofill.matcher import ats_of, match_form  # noqa: E402
from tests.e2e.harness import FAKE_PDF, ZOO, Zoo  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

JOB_URL = "https://www.linkedin.com/jobs/view/1234567890/"


@pytest.fixture
def board(browser, tmp_path, monkeypatch):  # noqa: F811
    context = browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 1600})
    zoo = Zoo(context, tmp_path)
    html = (ZOO / "linkedin_easy_apply.html").read_text()
    context.route("https://www.linkedin.com/**", lambda r, q: r.fulfill(status=200, content_type="text/html", body=html))

    def forward(req: dict) -> dict:
        """The bot's request path, answered by the real matcher over fake facts."""
        url = req["url"]
        if "/resume/" in url:
            return {"status": 200, "text": "", "b64": base64.b64encode(FAKE_PDF).decode(), "type": "application/pdf"}
        body = json.loads(req.get("data") or "{}")
        out: dict = {}
        if url.endswith("/autofill/match"):
            out = {"decisions": match_form(body["fields"], zoo.facts(), {}, site=ats_of(body["url"]),
                                           prefilled=body.get("prefilled"), auto=bool(body.get("auto"))),
                   "resume": {"url": "http://localhost:8000/resume/j.pdf", "filename": linkedin.settings.resume_filename},
                   "job": {}}
        elif url.endswith("/autofill/site") or "/autofill/site?" in url:
            out = {"selectors": []}
        return {"status": 200, "text": json.dumps(out), "b64": None, "type": "application/json"}

    monkeypatch.setattr(linkedin, "_forward", forward)
    monkeypatch.setattr("src.autoapply.drafts.draft", lambda q, job=None: None)  # no AI in tests
    monkeypatch.setattr("src.autofill.who_applies._ask", lambda text: False)
    monkeypatch.setattr(linkedin, "_pause", lambda lo=0, hi=0: None)
    monkeypatch.setattr(linkedin, "SHOTS", tmp_path / "shots")
    monkeypatch.setattr(linkedin, "FAILURES", tmp_path / "failures")
    monkeypatch.setattr(linkedin, "STEPS", tmp_path / "steps")
    yield context
    context.close()


def test_dry_run_fills_every_step_and_stops_before_submit(board) -> None:
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL, dry_run=True, log=structlog.get_logger())
    assert out.status == "dry_run", out
    assert out.screenshot.endswith("ready-to-submit.png")
    assert page.evaluate("() => window.__discarded") is True       # nothing sent
    assert page.evaluate("() => window.__submitted") is None
    assert page.evaluate("() => window.__phone") == "9000000000"
    resume = page.evaluate("() => window.__resume")
    assert linkedin._today_us() in resume, resume                  # the fresh upload, not the pre-selected 11/9 one
    # LinkedIn's boxes take whole numbers ("Invalid input" for 1.5): 1.5 years is sent as 2.
    assert page.evaluate("() => window.__azure") == "2"
    assert page.evaluate("() => window.__python") == "2"           # LinkedIn's remembered "5" replaced by the rule
    assert page.evaluate("() => window.__whole") == "2"            # "(Only Whole Numbers Allowed)": rounded up
    assert page.evaluate("() => window.__auth") == "Yes"           # radios labelled with the question itself
    assert page.evaluate("() => window.__start") == "Yes"          # already answered by LinkedIn: not "missing"
    assert page.evaluate("() => window.__notice") == "15"          # "15 days" rejected, retyped as 15
    assert page.evaluate("() => window.__consent") is True         # lone "I consent" box beside its text
    assert page.evaluate("() => window.__sponsor") == "No"


def test_safety_reminder_then_the_form(board) -> None:
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL + "?reminder=1", dry_run=True,
                              log=structlog.get_logger())
    assert out.status == "dry_run", out
    assert linkedin._today_us() in page.evaluate("() => window.__resume")


def test_live_run_submits(board) -> None:
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL, dry_run=False, log=structlog.get_logger())
    assert out.status == "applied", out
    assert page.evaluate("() => window.__submitted") is not None


def _without_citizenship(monkeypatch) -> None:
    import src.autofill.facts as facts_mod
    real = facts_mod.load_facts

    def without(*a, **kw):
        f = real(*a, **kw)
        f.values.pop("citizenship", None)
        return f

    monkeypatch.setattr("tests.e2e.harness.load_facts", without)


def test_an_unknown_question_holds_the_job_and_is_asked(board, monkeypatch) -> None:
    """The operator's rule: no guesses. The form is filled through every page (so all its
    unknown questions are collected at once), then closed unsent; the job waits."""
    _without_citizenship(monkeypatch)  # the sponsorship question now has no stored answer
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL, dry_run=False, log=structlog.get_logger())
    assert out.status == "waiting", out
    ask = next(a for a in out.asks if "sponsorship" in a["question"].lower())
    assert ask["options"] == ["Yes", "No"] and ask["answer"] is None   # work rights are never guessed (#290)
    assert page.evaluate("() => window.__submitted") is None
    assert page.evaluate("() => window.__discarded") is True


def test_without_asking_a_question_it_must_not_guess_is_never_sent(board, monkeypatch) -> None:
    """#290: sponsorship depends on the country, so it is never guessed. With asking switched
    off (the old way), the job is not applied rather than sent with a made-up answer."""
    _without_citizenship(monkeypatch)  # the sponsorship question now has no stored answer
    monkeypatch.setattr(linkedin, "ask_unknown", lambda: False)
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL, dry_run=False, log=structlog.get_logger())
    assert out.status != "applied", out
    assert page.evaluate("() => window.__submitted") is None


def test_with_never_skip_off_an_unanswered_question_skips_the_job(board, monkeypatch) -> None:
    _without_citizenship(monkeypatch)
    monkeypatch.setattr(linkedin, "never_skip", lambda: False)
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL, dry_run=False, log=structlog.get_logger())
    assert out.status == "skipped", out
    assert any("sponsorship" in q.lower() for q in out.questions), out.questions
    assert page.evaluate("() => window.__submitted") is None
    assert page.evaluate("() => window.__discarded") is True


def test_a_box_that_rejects_every_form_is_asked_and_the_job_waits(board) -> None:
    """The operator's rule: try every form we have; if all are rejected, ask them which
    question it was and what LinkedIn said -- never drop the job silently."""
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL + "?reject=1", dry_run=False,
                              log=structlog.get_logger())
    assert out.status == "waiting", out
    ask = next(a for a in out.asks if "notice period" in a["question"].lower())
    assert "15 days" in ask["note"] and ", 15" in ask["note"] and "Invalid input" in ask["note"]
    assert page.evaluate("() => window.__submitted") is None


def test_each_asked_question_comes_with_a_picture_of_its_box(board) -> None:
    from pathlib import Path

    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL + "?reject=1", dry_run=False,
                              log=structlog.get_logger())
    ask = next(a for a in out.asks if "notice period" in a["question"].lower())
    assert ask["shot"] and Path(ask["shot"]).stat().st_size > 1000
    assert "/20" not in ask["note"] and "characters" not in ask["note"]   # LinkedIn's words, not its counter


def test_a_flagged_yes_no_with_no_answer_is_asked_not_dropped(board) -> None:
    """Valorem Reply's consent question: optional-looking, flagged by LinkedIn in plain text."""
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL + "?consent=1", dry_run=False,
                              log=structlog.get_logger())
    assert out.status == "waiting", out
    ask = next(a for a in out.asks if "contact me about future job" in a["question"])
    assert ask["options"] == ["Yes", "No"] and ask["shot"]


def test_an_unknown_copied_job_with_empty_dates_is_removed(board, monkeypatch) -> None:
    """LinkedIn copies jobs from the LinkedIn profile; one the bot's profile doesn't know, with
    empty dates, is removed as the operator does by hand; a known one stays."""
    monkeypatch.setattr(linkedin, "_profile_companies", lambda: ["acme analytics"])
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL + "?jobs=1", dry_run=True,
                              log=structlog.get_logger())
    assert out.status == "dry_run", out
    assert page.evaluate("() => window.__removed") == ["Unknown Labs"]


def test_the_easy_apply_control_can_be_a_link() -> None:
    """Since 29 Nov 2026 LinkedIn's job page has <a aria-label="Easy Apply to this job">; a similar-job
    card link that says Easy Apply is still not it."""
    import inspect

    src = inspect.getsource(linkedin._easy_button)
    assert "a[aria-label]" in src and "easy apply to" in src


def test_the_review_page_is_recorded_before_submit(board, tmp_path, monkeypatch) -> None:
    from pathlib import Path

    monkeypatch.setattr(linkedin, "APPLIED", tmp_path / "applied")
    page = board.new_page()
    out = linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL, dry_run=True, log=structlog.get_logger())
    assert out.status == "dry_run", out
    assert out.review and all(Path(p).stat().st_size > 1000 for p in out.review)
    assert "Review your application" in out.review_text


def test_the_safety_reminder_is_found_in_one_call_among_hundreds_of_links(browser) -> None:  # noqa: F811
    """From 2026-11-30 every step checked each button and link with three
    browser calls, 30-100 s a step on a LinkedIn page. One in-page search now;
    a hidden "Continue" is passed over, the visible link is clicked."""
    import time

    context = browser.new_context()
    page = context.new_page()
    links = "".join(f'<a href="#j{i}">Similar job {i}</a>' for i in range(600))
    page.set_content(f"""<body>{links}
        <button style="display:none" onclick="document.title='hidden'">Continue</button>
        <a href="#" aria-label="Continue applying to this job"
           onclick="document.title='continued'; this.remove(); return false">Continue applying</a></body>""")
    calls = []
    real = page.evaluate
    page.evaluate = lambda *a, **k: calls.append(1) or real(*a, **k)
    started = time.monotonic()
    linkedin._through_interstitials(page)
    assert real("document.title") == "continued"
    assert len(calls) == 2            # found and clicked, then none left
    assert time.monotonic() - started < 5
    page.set_content(links)
    calls.clear()
    linkedin._through_interstitials(page)
    assert len(calls) == 1            # no reminder: one look, nothing clicked
    context.close()


@pytest.mark.parametrize("confirms", [True, False])
def test_a_dateless_entry_goes_though_the_click_cannot_get_through(browser, monkeypatch, confirms) -> None:  # noqa: F811
    """A slow Edge gave up on the click, and LinkedIn's empty "From" was asked of the operator (2026-12-26)."""
    monkeypatch.setattr(linkedin, "CLICK_MS", 300)
    page = browser.new_page()
    page.set_content("""<dialog open><div id="e"><label for="c">Company</label><input id="c" value="Unknown Labs">
      <select><option>Month</option><option>June</option></select><button type="button" id="d">Delete experience</button></div></dialog>
      <div style="position:fixed;inset:0;z-index:9"></div>
      <script>d.onclick = () => { if (CONFIRMS) { const b = document.createElement('button'); b.textContent = 'Remove';
        b.onclick = () => { e.remove(); b.remove(); }; document.body.append(b); } }</script>""".replace("CONFIRMS", str(confirms).lower()))
    if not confirms:
        page.set_default_timeout(500)
        monkeypatch.setattr(linkedin, "_press", lambda b: b.evaluate("x => x.click()", timeout=500))
    assert linkedin._remove_unknown_jobs(page, "j", structlog.get_logger()) == (1 if confirms else 0)
    assert linkedin._dateless_left(linkedin._modal(page)) is not confirms  # left in: the step fails, nothing is asked
    page.close()


@pytest.mark.parametrize("degree,other,goes", [("", "B.Tech", True), ("Class XII", "B.Tech", False), ("", "", False)])
def test_a_school_without_its_required_degree_goes_when_another_stays(browser, degree, other, goes) -> None:  # noqa: F811
    """Class 12 on the profile has dates but no degree, and "Degree" was asked of the operator (Blumetra,
    TerraTern, 2026-12-26). The only education entry is never removed."""
    page = browser.new_page()
    edit = '<button type="button" aria-label="Edit Acme University">e</button>' if other else ""
    page.set_content(f"""<dialog open>{edit}<div id="e"><label for="s">School*</label><input id="s" required value="Acme School">
      <label for="g">Degree*</label><input id="g" required value="{degree}">
      <select><option>Month</option><option selected>June</option></select><select><option>Year</option><option selected>2019</option></select>
      <button type="button" id="d">Delete education</button></div></dialog>
      <script>d.onclick = () => {{ const b = document.createElement('button'); b.textContent = 'Remove';
        b.onclick = () => {{ e.remove(); b.remove(); }}; document.body.append(b); }}</script>""")
    assert linkedin._dateless_left(linkedin._modal(page)) is goes
    assert linkedin._remove_unknown_jobs(page, "j", structlog.get_logger()) == int(goes)
    assert page.locator("#s").count() == int(not goes)
    page.close()


def _boxes(board, monkeypatch, tmp_path, answer):
    """The step with boxes that refuse words (?boxes=1); the AI gives ``answer`` for the one the rules can't put right."""
    from src.autoapply import drafts, refused

    real = linkedin._forward

    def forward(req):
        out = real(req)
        if req["url"].endswith("/autofill/match"):
            body = json.loads(out["text"])
            for d in body["decisions"]:
                if "Zyxo" in (d.get("question") or ""):
                    d.update(action="fill", value="Two nodes", alts=[])
                if (d.get("question") or "").startswith("I am allowing"):
                    d.update(action="fill", value="Yes", alts=[])
                if "home town" in (d.get("question") or ""):
                    d.update(action="fill", value="Nagpur", alts=[])
            out = dict(out, text=json.dumps(body))
        return out

    monkeypatch.setattr(linkedin, "_forward", forward)
    monkeypatch.setattr(refused, "STORE", tmp_path / "corrected.json")
    monkeypatch.setattr(refused, "_known_number", lambda value, box: True)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": answer} if answer else None)
    page = board.new_page()
    return page, linkedin.easy_apply(page, "linkedin-li-1234567890", JOB_URL + "?boxes=1", dry_run=True, log=structlog.get_logger())


def test_a_refused_answer_is_put_right_and_its_neighbours_stay(board, monkeypatch, tmp_path) -> None:
    from src.autoapply import refused

    page, out = _boxes(board, monkeypatch, tmp_path, "2")
    assert out.status == "dry_run", out
    sent = page.evaluate("() => window.__sent")
    assert sent[0] == ["2", "Two nodes", "Nagpur"]          # the counter's box had its number the first time
    assert sent[-1] == ["2", "2", "Nagpur"]                 # only the refused box changed
    assert page.evaluate("() => window.__future") == "Yes"  # the radios' own words, not the question above them
    assert list(refused._kept().values()) == ["2"]


def test_a_refused_answer_nobody_can_put_right_waits_for_the_operator(board, monkeypatch, tmp_path) -> None:
    page, out = _boxes(board, monkeypatch, tmp_path, None)
    assert out.status == "waiting", out
    assert [a["question"] for a in out.asks] == ["Largest Zyxo cluster you ran"] and out.asks[0]["tried"] == ["Two nodes"]
    assert page.evaluate("() => window.__sent").__len__() == 1
