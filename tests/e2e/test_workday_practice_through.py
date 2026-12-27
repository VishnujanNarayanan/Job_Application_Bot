"""A practice run that lists every step's unknown questions in one go, and whose job is never sent."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

URL = "https://acme.wd3.myworkdayjobs.com/en-US/c/job/x/apply/applyManually"
PAGE = """<ol><li data-automation-id=progressBarActiveStep>current step 1 of 3 Questions</li></ol><div id=main></div>
<button data-automation-id=pageFooterNextButton>Save and Continue</button><script>
const QS = ['Which zorblax tier do you hold?', 'Name your preferred quibble colour?']; let at = 0;
const draw = () => { document.getElementById('main').innerHTML = '<div data-automation-id=formField-q' + at + '><label for=q' + at + '>' + QS[at]
  + '<abbr>*</abbr></label><input type=text id=q' + at + ' aria-required=true></div>'; };
draw();
document.querySelector('button').onclick = (ev) => {
  if (ev.target.textContent === 'Submit') { window.submitted = true; return; }
  if (!document.querySelector('#main input').value) return;
  at++; document.querySelector('li').textContent = 'current step ' + (at + 1) + ' of 3 ' + (at < 2 ? 'More' : 'Review');
  if (at < 2) draw(); else { document.getElementById('main').innerHTML = '<p>Review</p><p>RESUME_NAME</p>'; ev.target.textContent = 'Submit'; } };
</script>"""


@pytest.mark.slow_s(200)
def test_every_steps_questions_in_one_run(board, monkeypatch, tmp_path) -> None:  # noqa: F811
    monkeypatch.setattr(A, "PRACTICE_ONLY", tmp_path / "practice_only.txt")
    from src.autoapply import drafts
    monkeypatch.setattr(drafts, "draft", lambda q, job: None)
    body = PAGE.replace("RESUME_NAME", A.settings.resume_filename)
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=body))
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    page, job, log = board.new_page(), dict(_job(URL), site="ats:workday", job_id="workday-x"), structlog.get_logger()

    monkeypatch.setenv("JAB_PRACTICE_THROUGH", "1")
    out = A.apply(page, job, dry_run=True, log=log)
    assert out.status == "waiting", out
    assert [a["question"].rstrip("*") for a in out.asks] == ["Which zorblax tier do you hold?", "Name your preferred quibble colour?"]
    assert not page.evaluate("window.submitted")
    assert A.apply(page, job, dry_run=False, log=log).status == "skipped"  # placeholders in it: never sent
    assert not page.evaluate("window.submitted")
