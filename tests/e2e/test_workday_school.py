"""Workday's School box shows its answer, but the page's own copy of the form has none (Philips,
2026-12-25): refused as "required and must have a value" with the school on the screen."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

URL = "https://acme.wd3.myworkdayjobs.com/en-US/c/job/x/apply/applyManually"


def _box(name: str, label: str, required: str) -> str:
    return f"""<div data-automation-id=formField-{name} data-fkit-id=education-45--{name}>
<label for=education-45--{name}><span>{label}</span></label><div><div>
<input type=text id=education-45--{name} name={name} aria-required={required} value=""></div><div class=e></div></div></div>"""


# The boxes work as React's do: the page hears a box only when its text differs from what it last
# heard there, and keeps the value attribute the same as its own copy ("state").
PAGE = """<div data-automation-id=applyFlowMyExpPage><ol><li data-automation-id=progressBarActiveStep>current step 2 of 3 My Experience</li></ol>
<div id=main><div role=group aria-labelledby=Education-section><h4 id=Education-section>Education</h4>
<div role=group aria-labelledby=Education-1-panel><h5 id=Education-1-panel>Education 1</h5>""" + \
    _box("schoolName", "School or University<abbr aria-hidden=true>*</abbr>", "true") + \
    _box("gradeAverage", "Overall Result (GPA)", "false") + """</div></div></div></div>
<button data-automation-id=pageFooterNextButton>Save and Continue</button><script>
const MODE = '%s'; window.state = {}; window.refusals = 0; window.saved = null; window.typed = {};
const boxes = [...document.querySelectorAll('input')], heard = new Map(boxes.map(b => [b, '']));
const lose = (b) => { state[b.name] = ''; b.setAttribute('value', ''); };
let deaf = MODE === 'unheard';
for (const b of boxes) b.addEventListener('input', () => {
  if (b.value) typed[b.name] = (typed[b.name] || 0) + 1;
  if (deaf || heard.get(b) === b.value) return;
  heard.set(b, b.value); state[b.name] = b.value; b.setAttribute('value', b.value);
  if (MODE === 'wiped' && b.value && !b.wiped) { b.wiped = true; setTimeout(() => lose(b), 300); }
});
setTimeout(() => { deaf = false; }, 2500);
document.querySelector('button').onclick = (ev) => {
  if (ev.target.textContent === 'Submit') { window.submitted = true; return; }
  const b = boxes[0], e = document.querySelector('.e');
  if (MODE === 'late' && !window.refusals) lose(b);  // lost as the step is saved
  if (!state.schoolName) { window.refusals++; b.setAttribute('aria-invalid', 'true'); b.setAttribute('aria-describedby', 'error1');
    e.innerHTML = '<p id=error1 data-automation-id=inputAlert><span>Error: </span>The field School or University is required and must have a value.</p>'; return; }
  window.saved = { ...state };
  document.querySelector('li').textContent = 'current step 3 of 3 Review';
  document.getElementById('main').innerHTML = '<p>Review</p><p>RESUME_NAME</p>'; ev.target.textContent = 'Submit'; };
</script>"""


@pytest.mark.parametrize("mode", ["unheard", "wiped", "late", "fine"])
def test_a_school_the_page_lost_is_typed_again(board, monkeypatch, mode) -> None:  # noqa: F811
    board.route("https://acme.wd3.myworkdayjobs.com/**",
                lambda r, _: r.fulfill(status=200, content_type="text/html", body=(PAGE % mode).replace('RESUME_NAME', A.settings.resume_filename)))
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    job = dict(_job(URL), site="ats:workday", job_id="workday-x")
    page = board.new_page()
    out = A.apply(page, job, dry_run=True, log=structlog.get_logger())
    assert out.status == "dry_run", out
    saved = page.evaluate("window.saved")
    assert saved["schoolName"] and saved["gradeAverage"], saved  # the optional box too: lost without a word
    assert page.evaluate("window.refusals") == (1 if mode == "late" else 0)
    if mode == "fine":
        assert page.evaluate("window.typed") == {"schoolName": 1, "gradeAverage": 1}
    assert not page.evaluate("window.submitted")
