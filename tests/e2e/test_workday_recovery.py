"""A Workday step that loses what was put in, then refuses it (Philips and The Hartford, 2026-12-25):
put right and moved on, never given up with the answers at hand, and never past Review."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

URL = "https://acme.wd3.myworkdayjobs.com/en-US/c/job/x/apply/applyManually"
# The first press does nothing and shows nothing; the second drops the resume and the box's text from the
# page's own copy, and refuses both. A textarea keeps its text on the screen.
PAGE = """<div data-automation-id=applyFlowPage><ol><li data-automation-id=progressBarActiveStep>current step 2 of 3 My Experience</li></ol>
<div id=main><div data-automation-id=formField-q1><fieldset><legend><p>What is your desired start date?<abbr title=required>*</abbr></p></legend>
<div><textarea id=q--1 aria-required=true></textarea></div><div class=e></div></fieldset></div>
<div role=group aria-labelledby=Resume-section><h4 id=Resume-section>Resume/CV</h4>
<input type=file data-automation-id=file-upload-input-ref><div id=files></div><div class=e2></div></div></div></div>
<button data-automation-id=pageFooterNextButton>Save and Continue</button><script>
const MODE = '%s'; window.presses = 0; window.uploads = 0; let state = '', heard = '', file = '';
// 'deaf': only real keys are heard.

const t = document.querySelector('textarea'), f = document.querySelector('input[type=file]'), files = document.getElementById('files');
t.addEventListener('input', (ev) => { if (MODE === 'deaf' && !ev.isTrusted) return; if (t.value !== heard) { heard = t.value; state = t.value; } });
f.addEventListener('change', () => { if (!f.files.length) return; window.uploads++; file = f.files[0].name; f.value = '';
  files.innerHTML = '<div data-automation-id=file-upload-item>' + file + ' Successfully Uploaded!</div>'; });
document.querySelector('button').onclick = (ev) => { window.presses++;
  if (ev.target.textContent === 'Submit') { window.submitted = true; return; }
  if (window.presses === 1) return;
  if (window.presses === 2 || MODE === 'always') { state = ''; file = ''; files.innerHTML = ''; }
  if (!state || !file) { t.setAttribute('aria-invalid', 'true'); t.setAttribute('aria-describedby', 'e1');
    document.querySelector('.e').innerHTML = '<p id=e1 data-automation-id=inputAlert>Error: The field What is your desired start date? is required and must have a value.</p>'; return; }
  window.saved = [state, file];
  document.querySelector('li').textContent = 'current step 3 of 3 Review';
  document.getElementById('main').innerHTML = '<p>Review</p>'; ev.target.textContent = 'Submit'; };
</script>"""


@pytest.mark.parametrize("mode", ["once", "deaf", "always"])
def test_what_a_refused_step_lost_is_put_back(board, monkeypatch, tmp_path, mode) -> None:  # noqa: F811
    pdf = tmp_path / A.settings.resume_filename
    pdf.write_bytes(b"%PDF-1.4 test")

    def upload(page, job_id, selector="input[type=file]"):
        page.locator(selector).first.set_input_files(str(pdf))
        return "fp"
    monkeypatch.setattr(A, "_upload_resume", upload)
    board.route("https://acme.wd3.myworkdayjobs.com/**",
                lambda r, _: r.fulfill(status=200, content_type="text/html", body=PAGE % mode))
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    page = board.new_page()
    out = A.apply(page, dict(_job(URL), site="ats:workday", job_id="workday-x"), dry_run=True, log=structlog.get_logger())
    assert not page.evaluate("window.submitted")
    if mode != "always":
        assert out.status == "dry_run", out
        saved = page.evaluate("window.saved")
        assert saved[0] and saved[1] == pdf.name
        assert page.evaluate("window.uploads") == 2 and page.evaluate("window.presses") <= 1 + A.WD_NEXT_ROUNDS
    else:  # never taken: given up after a few rounds, not pressed for ever
        assert out.status == "skipped" and page.evaluate("window.presses") <= 1 + A.WD_NEXT_ROUNDS


@pytest.mark.parametrize("wrapper, found", [("resumeAttachments--attachments", True), ("otherDocuments--attachments", False)])
def test_a_resume_box_in_an_unnamed_wrapper(board, wrapper, found) -> None:  # noqa: F811
    page = board.new_page()
    page.set_content(f"""<div role=group aria-labelledby=S><h4 id=S>Resume/CV</h4>
      <div data-automation-id="formField-" data-fkit-id="{wrapper}"><label>Upload a file (5MB max)</label>
      <input type=file data-automation-id=file-upload-input-ref></div></div>""")
    assert page.evaluate(A._WD_RESUME_JS, "x")["box"] is found


def test_a_date_shown_but_refused_is_typed_again_with_real_keys(board) -> None:  # noqa: F811
    page = board.new_page()
    part = '<input role=spinbutton data-automation-id=dateSection{0}-input value="{1}">'
    page.set_content(f"""<div data-automation-id=formField-startDate>{part.format('Month', 6)}{part.format('Year', 2025)}
      <p data-automation-id=inputAlert>Error: The field From is required and must have a value.</p></div>
      <div data-automation-id=formField-endDate>{part.format('Month', 7)}{part.format('Year', 2026)}</div><script>window.heard = [];
      document.querySelectorAll('input').forEach((e) => e.addEventListener('keydown', (ev) => {{ if (ev.isTrusted) window.heard.push(ev.key); }}));</script>""")
    assert A.wd_type_lost(page) == 2
    assert page.evaluate("window.heard") == ["Backspace", "0", "6", "Backspace", "2", "0", "2", "5", "Tab"]
