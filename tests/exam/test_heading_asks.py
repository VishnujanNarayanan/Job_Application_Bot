"""A box that says only how to answer is named by the heading over it; a staff login at the foot of a job is no door (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401

ASKS = """<!doctype html><form><label for=n>First name *</label><input id=n required>
<div><h3>How did you hear about us?</h3><ul><li><fieldset><div><legend>Please select: <span>*</span></legend></div><ul>
<li><input type=radio name=q id=a required><label for=a>Job board</label><li><input type=radio name=q id=b required><label for=b>Careers website</label><li><input type=radio name=q id=c required><label for=c>Other</label></ul></fieldset></li></ul></div>
<h3>About you</h3><label for=m>Last name *</label><input id=m><div><label for=s>Please select</label><select id=s><option><option>Red<option>Blue</select></div><button type=button>Submit</button></form>"""

JOB = """<!doctype html><h1>Data Engineer</h1><p>A job for somebody who likes data.</p><button onclick="document.getElementById('f').innerHTML=F">Apply for this job</button><div id=f></div>
<footer><p>Already working here? Let us recruit together.</p><form><label for=e>Email</label><input id=e type=email name=full_email><button>Log in</button></form></footer>
<script>const F='<form><label for=n>First name</label><input id=n><label for=l>Last name</label><input id=l><label for=p>Phone</label><input id=p type=tel><label for=r>Resume</label><input id=r type=file><button type=button>Submit application</button></form>'</script>"""


def test_the_heading_says_what_is_asked(page):
    from src.atsapply.forms.fill import Form
    page.set_content(ASKS)
    f = Form(page, lambda *a: None)
    asked = [b["question"] for b in f.p.boxes()]
    f.close()
    assert asked == ["First name", "How did you hear about us?", "Last name", "Please select"]  # the last one's heading is over another box


def test_the_apply_of_the_job_before_the_login_of_its_staff(page):
    from src.atsapply.forms.reach import reach
    page.route("https://jobs.example.com/**", lambda r: r.fulfill(content_type="text/html", body=JOB))
    page.goto("https://jobs.example.com/jobs/12345-data-engineer")
    assert reach(page, enter=lambda p: "no account", link="https://jobs.example.com/jobs/12345-data-engineer")[1] == "form"
