"""A notice to agree to that comes a while after Apply was pressed, and a currency shown by its code (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = "<p><label>First Name *<input required></label></p><p><label>Email *<input type=email required></label></p><p><label>Resume<input type=file></label></p><button type=button>Next</button>"
SITE = f"""<!doctype html><title>Job</title><main id=m><h1>Data Engineer</h1><p>{'We build things people use. ' * 20}</p><button type=button onclick=apply_()>Apply Now</button></main><script>
function apply_() {{ m.innerHTML = '<h2>Privacy</h2><p>Last Revised: November 15th</p><button type=button>Continue</button>'; setTimeout(() => {{ m.innerHTML = '<h2>Privacy</h2><p>Last Revised: November 15th</p>'; }}, 1500);
setTimeout(() => {{ m.innerHTML += `<button type=button onclick=ok()>I Agree</button><button type=button>I Don't Agree</button>`; }}, 12500); }}
function ok() {{ m.innerHTML = `{FORM}`; }}</script>"""


def test_a_late_notice_is_agreed_to(page):
    from src.atsapply.forms.reach import reach
    page.route("**/*", lambda r: r.fulfill(body=SITE if r.request.url.endswith("/job/1") else "<p>nothing</p>", content_type="text/html"))
    page.goto("http://jobs.test/job/1")
    assert reach(page)[1] == "form"


@pytest.mark.parametrize("held, right", [("INR", "India Rupee (INR)"), ("USD", "US Dollar (USD)"), ("IN", None), ("Ind", None), ("AUD", None)])
def test_a_code_stands_for_the_one_option_that_ends_with_it(held, right):
    from src.atsapply.forms.fill import Form
    assert Form.short_for(held, ["India Rupee (INR)", "US Dollar (USD)", "Australian Dollar (AUD)", "Old Australian Dollar (AUD)", "Indonesian Rupiah (IDR)"]) == right


def test_a_currency_that_stands_there_is_right(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><main><p><label for=b>Current Salary (currency)</label></p><input id=b role=combobox aria-expanded=false value=INR autocomplete=off>
<div id=l role=listbox style="display:none;position:absolute;background:#fff;width:300px"><div role=option>US Dollar (USD)</div><div role=option>India Rupee (INR)</div><div role=option>Euro (EUR)</div></div>
<script>window.picks = 0; const show = o => { l.style.display = o ? 'block' : 'none'; b.setAttribute('aria-expanded', o); }; b.onclick = () => show(true); b.onblur = () => setTimeout(() => show(false), 80);
l.onmousedown = e => e.preventDefault(); l.onclick = e => { picks++; b.value = e.target.innerText.match(/\\((...)\\)/)[1]; show(false); }; b.onkeydown = e => { if (e.key == 'Escape') show(false); };</script></main>""")
    f = Form(page, lambda *a: "India Rupee (INR)")
    row = f.page()[0]
    assert row["filled"] and not row["why"] and page.input_value("#b") == "INR"
    f.close()


def test_lets_get_started_leads_on(page):
    """Infinite (BrassRing): signed in, a page with nothing but a bar, "Let's get started" and "Save and finish later"."""
    from src.atsapply.forms.reach import reach
    page.set_content("""<!doctype html><title>t</title><h1>Start Your Application</h1><p>Welcome, you're about to start your application process</p>
        <a href="#">Back</a> <button onclick="document.body.innerHTML='<h1>Your application</h1><form><p><label>First name <input required></label></p><p><label>Last name <input required></label></p><p><label>Email <input type=email required></label></p><button>Next</button></form>'">Let's get started</button>
        <button onclick="document.body.innerHTML='<p>Saved for later.</p>'">Save and finish later</button>""")
    assert reach(page)[1] == "form"


def test_terms_with_a_language_list_after_the_sign_in(page):
    """Dassault (Taleo): signed in, and the privacy agreement comes once more, with a list of languages above it."""
    from src.atsapply.forms.reach import reach
    form = "<h1>Your application</h1><form><p><label>First name <input required></label></p><p><label>Last name <input required></label></p><p><label>Email <input type=email required></label></p><button>Next</button></form>"
    page.set_content(f"""<!doctype html><title>t</title><a href="#">Sign Out</a><h1>Privacy Agreement</h1><p><label>Select your preferred language <select><option>English<option>French</select></label></p>
        <p>By accepting, you acknowledge that you have read the policy.</p><input type=button value="I Accept" onclick="document.body.innerHTML=`{form}`"><input type=button value="I Decline" onclick="document.body.innerHTML='<p>Declined</p>'">""")
    assert reach(page)[1] == "form"


@pytest.mark.parametrize("ask, state", [("* Are you legally authorized to work in the country in which this job is offered?", True), ("Do you like our site?", False)])
def test_a_first_page_of_two_questions_is_the_form(page, ask, state):
    """Infinite (BrassRing): "Initial Questions", two of them, and Save and continue."""
    from src.atsapply.forms.reach import reach
    pair = lambda n, q: f"<fieldset><legend>{q}</legend><label><input type=radio name=q{n} required>Yes</label><label><input type=radio name=q{n}>No</label></fieldset>"
    page.set_content(f"<!doctype html><title>t</title><h1>Initial Questions</h1><form onsubmit='return false'>{pair(1, ask)}{pair(2, '* Are you able to provide documents?')}<button>Save and continue</button></form>")
    assert (reach(page)[1] == "form") == state
