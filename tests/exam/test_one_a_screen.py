"""A form that asks one thing a screen, and a notice that is accepted in a window of its own (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

STEPS = [("What's your name?", "<input id=a placeholder='Jane Doe'>"), ("What's your email address?", "<input id=b type=email placeholder='jane@example.com'>"),
         ("Upload your resume", "<label role=button tabindex=0>Attach resume<input id=c type=file hidden></label>")]
JOB = "<!doctype html><title>Job</title><main id=m><h1>Data Engineer</h1><p>" + "We build things people use. " * 20 + """</p><button type=button onclick="m.hidden=true;f.hidden=false">Apply for this role</button></main>
<form id=f hidden>""" + "".join(f"<div class=s aria-hidden={'false' if not i else 'true'} style='{'' if not i else 'visibility:hidden;opacity:0;position:absolute;top:80px'}'><h1>{q}</h1><div><div>{x}</div></div></div>" for i, (q, x) in enumerate(STEPS)) + """
<button type=button style="margin-top:200px" id=n>Next</button></form><script>let at = 0; const s = [...document.querySelectorAll('.s')];
n.onclick = () => { s[at].style.cssText = 'visibility:hidden;opacity:0;position:absolute'; s[at].setAttribute('aria-hidden', 'true'); at++; s[at].style.cssText = ''; s[at].setAttribute('aria-hidden', 'false'); };</script>"""


def test_the_first_screen_is_the_form_and_asks_its_heading(page):
    from src.atsapply.forms.fill import Form
    from src.atsapply.forms.reach import reach
    page.route("**/*", lambda r: r.fulfill(body=JOB if r.request.url.endswith("/job/1") else "<p>nothing</p>", content_type="text/html"))
    page.goto("http://jobs.test/job/1")
    assert reach(page)[1] == "form"
    f = Form(page, lambda *a: None)
    assert [(b["question"], b["kind"]) for b in f.p.boxes()] == [("What's your name?", "text")]  # the file box of a later screen is not there yet
    f.close()


def test_a_lone_box_is_no_form_before_apply_was_pressed(page):
    from src.atsapply.forms.reach import reach
    page.set_content("<!doctype html><title>t</title><h1>What's your email?</h1><div><input type=email placeholder='jane@example.com'></div><button type=button>Next</button>")
    assert reach(page, turns=1)[1] != "form"


NOTICE = """<!doctype html><main><p><label for=b>Global Recruitment Privacy Notice *</label></p><a id=b href="javascript:void(0)" role=combobox aria-haspopup=true aria-required=true style="display:inline-block;padding:4px">Please read our Privacy Notice to learn more about how we process your personal data.</a></main>
<div id=w role=dialog style="display:none;position:absolute;top:120px;left:40px;width:400px;background:#fff;border:1px solid"><p>By clicking below, you are agreeing to the Data Privacy Consent.</p><button type=button id=y>Accept</button><button type=button id=x>Decline</button></div>
<script>window.said = []; b.onclick = () => w.style.display = 'block'; y.onclick = () => { said.push('yes'); %s }; x.onclick = () => { said.push('no'); w.style.display = 'none'; };</script>"""


@pytest.mark.parametrize("closes", [True, False])
def test_a_notice_is_accepted_in_its_window(page, closes):
    from src.atsapply.forms.fill import Form
    page.set_content(NOTICE % ("w.style.display = 'none';" if closes else ""))
    f = Form(page, lambda *a: None)
    assert [(b["kind"], b["must"]) for b in f.p.boxes()] == [("list", True)]
    rows = f.page()
    assert rows[0]["filled"] is closes and bool(rows[0]["why"]) is not closes and page.evaluate("said")[0] == "yes"
    assert not closes or page.evaluate("said") == ["yes"]
    f.close()


WIPES = """<!doctype html><main><p><label>Language <select id=g><option selected>English US (English US)</option><option>English UK (English UK)</option></select></label></p>
<div id=m>""" + "".join(f"<p><label>{q} <input id=i{i}></label></p>" for i, q in enumerate(("First name", "Last name", "City", "Phone", "Notice period"))) + """</div><button type=button>Submit</button></main>
<script>%s</script>"""


def test_the_language_of_an_english_page_is_left_alone(page):
    from src.atsapply.forms.fill import Form
    page.set_content(WIPES % "g.onchange = () => { m.innerHTML = ''; }")
    f = Form(page, lambda q, *a: "English UK (English UK)" if q == "Language" else "x1")
    rows = f.page()
    assert page.evaluate("g.selectedIndex") == 0 and [r["filled"] for r in rows[1:]] == [True] * 5 and not any(r["why"] for r in rows)
    f.close()


def test_questions_that_went_away_unanswered_are_told(page):
    from src.atsapply.forms.fill import Form
    page.set_content(WIPES % "i0.onchange = () => { m.innerHTML = ''; }")
    f = Form(page, lambda q, *a: None if q == "Language" else "x1")
    assert [r["why"] for r in f.page() if "went away" in r["question"]] == ["missed"]
    f.close()


FOLDED = """<!doctype html><main><h1>Application</h1>%s<h2><button type=button aria-expanded=false id=t>Profile Information</button></h2><div id=c style="display:none">
<p><label>First name * <input required></label></p><p><label>Last name * <input required></label></p></div><button type=button id=s>Submit</button></main>
<script>t.onclick = () => { if (%s) { const o = c.style.display == 'none'; c.style.display = o ? '' : 'none'; t.setAttribute('aria-expanded', o); } }; s.onclick = () => window.sent = 1;</script>"""


def test_folded_parts_are_opened_and_filled(page):
    from src.atsapply.forms.fill import Form
    page.set_content(FOLDED % ("", "true"))
    f = Form(page, lambda *a: "Asha")
    got = f.run()
    assert not got["stopped"] and [r["question"] for r in got["filled"]] == ["First name", "Last name"] and not page.evaluate("window.sent")
    f.close()


@pytest.mark.parametrize("extra", ["", "<p><label>City * <input required></label></p><p><label>Phone * <input required></label></p>"])
def test_what_cannot_be_opened_is_never_called_finished(page, extra):
    from src.atsapply.forms.fill import Form
    page.set_content(FOLDED % (extra, "false"))
    f = Form(page, lambda *a: "Asha")
    got = f.run()
    assert got["stopped"] and "folded shut" in got["rows"][-1]["question"]
    f.close()


@pytest.mark.parametrize("body", ["<h1>My profile</h1><p>Welcome back.</p>", "<h1>My profile</h1><p><label>Nickname <input></label></p>"])
def test_a_page_with_nothing_filled_is_never_called_finished(page, body):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main>{body}<button type=button>Submit</button></main>")
    f = Form(page, lambda *a: None)
    assert f.run()["stopped"]
    f.close()
