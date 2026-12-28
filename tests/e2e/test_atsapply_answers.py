"""The AI's answer goes into the box, over the bot's own guess, and a question is settled only once
its box holds the answer. Fake Greenhouse-shaped and Workday-shaped forms, invented questions."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from src.config import settings  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

FORM = """<form><label for=a>First name</label><input id=a required><label for=b>Last name</label><input id=b required>
<label for=c>Email</label><input id=c required><label for=f>Resume</label><input id=f type=file>%s
<button type=button onclick="window.sent=(%s);document.body.innerHTML='Thank you for applying'">Submit application</button></form>"""
VALUE = "document.querySelector('#q').value"


def _select(*options):
    return "<select id=q required><option value=''>Select...</option>" + "".join(f"<option>{o}</option>" for o in options) + "</select>"


@pytest.fixture
def run(board, monkeypatch):  # noqa: F811
    def go(html, ai, sent=VALUE, before="", dry=False):
        import src.autofill.learn as learn

        monkeypatch.setattr(learn, "record_submission", lambda rows, url, job=None: None)
        monkeypatch.setattr("src.autoapply.drafts.draft",
                            lambda q, job=None: {"answer": ai(q["question"]) if callable(ai) else ai, "by": "llm"} if ai else None)
        board.route("https://job-boards.greenhouse.io/**", lambda r, _: r.fulfill(
            status=200, content_type="text/html", body=FORM % (html, sent)))
        page = board.new_page()
        if before:
            real = A.ai_answer
            monkeypatch.setattr(A, "ai_answer", lambda *a, **k: (page.evaluate(before), real(*a, **k))[1])
        out = A.apply(page, _job(), dry_run=dry, log=structlog.get_logger())
        return page, out
    return go


@pytest.mark.parametrize("question, box, ai", [
    ("Are you willing to handle live animals? *", "<input id=q required>", "No"),
    ("Are you willing to handle live animals? *", _select("Yes", "No"), "No"),
    ("Juggling *", _select("Beginner", "Intermediate", "Advanced", "Expert"), "Beginner"),
])
def test_the_ais_answer_is_sent_not_the_guess(run, question, box, ai) -> None:
    page, out = run(f"<label for=q>{question}</label>{box}", ai)
    assert out.status == "applied", out
    assert page.evaluate("() => window.sent") == ai


def test_radio_buttons_are_changed_too(run) -> None:
    group = "<fieldset><legend>Juggling *</legend>" + "".join(
        f"<label><input type=radio name=q required value={o}>{o}</label>" for o in ("Beginner", "Intermediate", "Expert")) + "</fieldset>"
    page, out = run(group, "Beginner", sent="document.querySelector('[name=q]:checked').value")
    assert out.status == "applied" and page.evaluate("() => window.sent") == "Beginner", out


@pytest.mark.parametrize("dry", [True, False])
def test_a_box_that_does_not_keep_the_answer_holds_the_job(run, dry) -> None:
    """The page puts the guess back each time: never sent, and the question stays asked."""
    q = "Are you willing to handle live animals? *"
    page, out = run(f"<label for=q>{q}</label><input id=q required onchange=\"if (this.value==='No') this.value='Yes'\" "
                    "oninput=\"if (this.value==='No') this.value='Yes'\">", "No", dry=dry)
    assert out.status == "waiting" and page.evaluate("() => window.sent") is None, out
    assert [a["question"].startswith("Are you willing") for a in out.asks] == [True] and "“No”" in out.asks[0]["note"]


def test_what_someone_typed_is_never_written_over(run) -> None:
    q = "Are you willing to handle live animals? *"
    page, out = run(f"<label for=q>{q}</label><input id=q required>", "No", before="() => { document.querySelector('#q').value = 'With gloves'; }")
    assert out.status == "waiting" and page.input_value("#q") == "With gloves", out


def test_a_guess_the_ai_cannot_answer_is_still_asked(run) -> None:
    page, out = run("<label for=q>Juggling *</label>" + _select("Beginner", "Advanced", "Expert"), None)
    assert out.status == "waiting" and page.evaluate("() => window.sent") is None, out


def test_an_answer_for_this_job_only_still_fills_the_form(run) -> None:
    page, out = run("<label for=q>Preferred work location *</label><input id=q required>", "Pune")
    assert out.status == "applied" and page.evaluate("() => window.sent") == "Pune", out


@pytest.mark.parametrize("shown, want, holds", [
    ("Pune, Maharashtra, India", "Pune", True), ("1", "0", False), ("10", "1", False), ("1.5", "1", False), ("15", "15 days", True),
    ("", "No", False), ("No", "No", True), ("Advanced", "Beginner", False), (["A", "B"], ["B", "A"], True), (["A", "B"], ["A"], False),
    ("Yes", "Yes, I agree", False)])
def test_what_counts_as_held(shown, want, holds) -> None:
    assert A._holds(shown, want) is holds


STEPS = """<div data-automation-id=applyFlowXPage><li data-automation-id=progressBarActiveStep>step 1 Questions</li><div id=c>
<label for=q>Juggling *</label>%s</div></div><button data-automation-id=pageFooterNextButton>Save and Continue</button>
<script>window.kept = []; let n = 1; const [b, li, c] = ['button', 'li', '#c'].map(s => document.querySelector(s));
b.onclick = () => { n++; if (n === 2) { kept.push(document.querySelector('#q').value); li.textContent = 'step 2 Voluntary'; c.innerHTML = '<p>nothing</p>'; }
  else if (n === 3) { li.textContent = 'step 3 Review'; c.innerHTML = 'Resume/CV: %s'; b.textContent = 'Submit'; }
  else document.body.innerHTML = 'Application submitted'; };</script>"""


def test_a_question_settled_on_one_step_is_not_asked_on_the_next(run, board, monkeypatch) -> None:  # noqa: F811
    asked = []
    monkeypatch.setattr("src.autofill.learn.record_submission", lambda rows, url, job=None: None)
    monkeypatch.setattr("src.autoapply.drafts.draft", lambda q, job=None: asked.append(q["question"]) or {"answer": "Beginner", "by": "llm"})
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    body = STEPS % (_select("Beginner", "Intermediate", "Expert"), settings.resume_filename)
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=body))
    page = board.new_page()
    job = dict(_job("https://acme.wd3.myworkdayjobs.com/x/job/y_R1"), site="ats:workday", job_id="workday-x")
    out = A.apply(page, job, dry_run=True, log=structlog.get_logger())
    assert out.status == "dry_run" and page.evaluate("() => window.kept") == ["Beginner"], out
    assert len(asked) == 1
