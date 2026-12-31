"""Ways in for those who are new: a part beside the sign-in that begins with the resume, and "Create one now" (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

LOGIN = '<section><h2>Already registered?</h2><form id=in><label>Username * <input name=u required></label><label>Password * <input type=password name=p required></label><button>Login</button></form></section>'
NEW = ('<section><h2>First time here?</h2><p>Please click the button below to upload your resume.</p><a role=button tabindex=0 onclick="extra.style.display=\'\'">With resume</a>'
       '<form id=new><fieldset id=extra style="display:none"><label for=cv>With resume *</label><input id=cv type=file required><button>Continue</button></fieldset></form></section>')


def test_new_here_begins_with_the_resume_beside_the_sign_in(page, tmp_path):
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    page.set_content(f"<!doctype html><main><h1>Apply: Data Engineer</h1>{NEW}{LOGIN}</main>")
    f = Form(page, lambda q, k, o, b: str(cv) if k == "file" else "asha@example.com")
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "joined"
    rows = f.page()
    assert page.evaluate("cv.files.length") == 1 and [r["kind"] for r in rows if r["filled"]] == ["file"]
    assert page.input_value("[name=u]") == "" and page.input_value("[name=p]") == "" and not [r for r in rows if r["why"]]
    f.close()


def test_a_sign_in_alone_is_still_a_sign_in(page):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><h1>Apply: Data Engineer</h1>{LOGIN}</main>")
    f = Form(page, lambda *a: "asha@example.com")
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "sign-in" and page.input_value("[name=p]") == ""
    f.close()


def test_a_form_for_a_new_account_with_a_resume_keeps_all_its_boxes(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><main><form><label>Email * <input type=email required></label><label>Password * <input type=password required></label><label>Resume * <input type=file required></label><button>Register</button></form></main>")
    f = Form(page, lambda *a: None)
    f.page()
    assert len(f.p.boxes()) == 3
    f.close()


@pytest.mark.parametrize("words", ["Create one now.", "Create one", "Create an account", "Don't have an account? Create one"])
def test_words_for_a_new_account(words):
    from src.atsapply.forms.fill import role
    assert role({"text": words, "label": "", "submits": False}) == "create"


@pytest.mark.parametrize("terms", ['<input type=button value="I Accept" onclick="next_()"><input type=button value="I Decline" onclick="document.title=1">',
                                   '<button type=button onclick="next_()">Accept and continue</button><button type=button>Cancel</button>'])
def test_terms_with_a_button_come_before_a_new_account(page, terms):
    """The page between "New user" and the form was taken for being signed in."""
    from src.atsapply.forms.fill import Form
    page.set_content(f"""<!doctype html><body><div id=a><form onsubmit="return false"><label>User Name <input id=u></label><label>Password <input type=password></label><button>Login</button></form>
        <p>Don't have an account?</p><button type=button onclick="a.remove(); t.hidden = false">New User</button></div>
        <div id=t hidden><h1>Privacy agreement</h1><p>Please read this before you go on.</p>{terms}</div>
        <div id=n hidden><form onsubmit="done.hidden = false; n.remove(); return false"><label>Email Address <input id=e type=email required></label><label>Password <input id=p type=password required></label>
        <label>Re-enter Password <input id=q type=password required></label><button>Register</button></form></div><div id=done hidden><h1>Welcome Asha</h1><button>Apply</button></div>
        <script>const next_ = () => {{ t.remove(); n.hidden = false; }}</script>""")
    f = Form(page, lambda *a: None)
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "in" and f.made and page.is_visible("#done")
    f.close()


def test_new_here_where_the_file_is_asked_for_at_once(page, tmp_path):
    """The part shows its box only once the browser's own window gave it a file."""
    from src.atsapply.forms.fill import Form
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    late = ('<section><h2>First time here?</h2><p>Please click the button below to upload your resume.</p><a role=button tabindex=0 onclick="cv.click()">With resume</a>'
            '<form id=new><fieldset id=extra style="display:none"><label for=cv>With resume *</label><input id=cv type=file required style="display:none" onchange="extra.style.display=\'\'; nm.textContent=this.files[0].name">'
            '<div><span id=nm>No file selected</span><a role=button tabindex=0>Choose another file</a></div><button>Continue</button></fieldset></form></section>')
    page.set_content(f"<!doctype html><main><h1>Apply: Data Engineer</h1>{late}{LOGIN}</main>")
    f = Form(page, lambda q, k, o, b: str(cv) if k == "file" else "asha@example.com", str(cv))
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "joined"
    rows = f.page()
    assert page.evaluate("cv.files.length") == 1 and page.input_value("[name=u]") == "" and not [r for r in rows if r["why"]]
    f.close()


def test_the_links_are_opened_before_the_tick(page):
    """The tick is taken back until both papers have been looked at."""
    from tests.exam.test_unit_beside import fill
    page.context.route("**/paper*", lambda r: r.fulfill(status=200, content_type="text/html", body="paper"))
    f, rows, heard = fill(page, """<div><p>This is subject to the <a href="http://x.test/paper1" target=_blank onclick="seen.add(1)">Privacy Statement</a> and <a href="http://x.test/paper2" onclick="seen.add(2)">Terms of Use</a>.</p>
        <div><div><div><div><div><div><div><label><input id=t type=checkbox required onchange="if (seen.size < 2) setTimeout(() => { t.checked = false; }, 400)"> I agree to the statement, I clicked the links above and reviewed these documents.</label></div></div></div></div></div></div></div></div>
        <script>window.seen = new Set();</script>""", {"I agree": True})
    page.wait_for_timeout(600)
    assert page.is_checked("#t") and page.evaluate("seen.size") == 2 and len(page.context.pages) == 1 and page.url == "about:blank"
    f.close()


def test_half_a_page_after_the_terms_is_waited_for(page):
    """Taleo: terms with a list of languages before the sign-in, then a page that stands half drawn while its script comes."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from src.atsapply.forms.fill import Form
    pages = {"/": "<title>t</title><h1>Privacy Agreement</h1><label for=g>Select your preferred language</label><select id=g><option>English<option>French</select><p>Please accept or decline.</p><input type=button value='I Accept' onclick=\"location='/two'\"><input type=button value='I Decline'>",
             "/two": "<title>t</title><script src=/slow.js></script><h1>Sign in</h1><form action=/in><label>User Name <input name=u required></label><label>Password <input type=password name=p required></label><button>Sign In</button></form>",
             "/in": "<title>t</title><h1>Your application</h1><p>Step 1 of 3</p><label>City <input></label>"}

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/slow.js":
                time.sleep(3)
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript" if self.path.endswith(".js") else "text/html")
            self.end_headers()
            self.wfile.write(pages.get(self.path.split("?")[0], "").encode())

        def log_message(self, *a):
            pass
    site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    try:
        page.goto(f"http://127.0.0.1:{site.server_port}/")
        f = Form(page, lambda *a: None)
        assert f.sign_in("asha@example.com", "Secret-1", known=True) == "in" and "/in?u=asha" in page.url
        f.close()
    finally:
        site.shutdown()


def test_a_press_that_came_to_nothing_is_followed_before_the_page_is_called_a_door(page):
    """Kyndryl: the page of the job says "sign in to apply"; the press on Apply was lost under a notice on cookies."""
    from src.atsapply.forms.reach import reach
    job = """<!doctype html><title>t</title><h1>Data Engineer</h1><p>Returning? Please sign in to apply faster with your account.</p><a href="http://x.test/form" onclick="event.preventDefault()">Apply</a>"""
    form = """<!doctype html><title>t</title><h1>Your application</h1><p><label>First name <input required></label></p><p><label>Last name <input required></label></p><p><label>Resume <input type=file required></label></p><button>Submit</button>"""
    page.context.route("http://x.test/**", lambda r: r.fulfill(status=200, content_type="text/html", body=form if r.request.url.endswith("/form") else job))
    page.goto("http://x.test/job")
    assert reach(page, enter=lambda pg: "sign-in")[1] == "form"


def test_security_questions_of_a_new_account(page):
    """Infinite (BrassRing): three questions to choose and to answer; the AI had been asked for them."""
    from src.atsapply.forms.fill import Form
    ask = "<option>Select one<option>Your first pet?<option>Your first school?<option>Your first car?"
    page.set_content("<!doctype html><h2>Create your account</h2><form onsubmit='sent=1;document.body.innerHTML=\"<h1>Your application</h1><p>Step 1</p>\";return false'><label>Email <input type=email required></label><label>Password <input type=password required></label><label>Confirm password <input type=password required></label>"
                     + "".join(f"<p><label>Question {n} * <select id=q{n} required>{ask}</select></label></p><p><label>Question {n} Answer * <input id=a{n} required></label></p>" for n in (1, 2, 3)) + "<button>Create account</button></form>")
    asked = []
    f = Form(page, lambda q, *a: asked.append(q))
    page.evaluate("() => { window.kept = {}; document.addEventListener('submit', () => { for (const x of document.querySelectorAll('select,input')) kept[x.id || x.type] = x.value; }, true); }")
    f.register("asha@example.com", "Secret-1")
    kept = page.evaluate("kept.q1 ? kept : Object.fromEntries([...document.querySelectorAll('select,input')].map(x => [x.id || x.type, x.value]))")
    assert len({kept[f"q{n}"] for n in (1, 2, 3)}) == 3 and "Select one" not in kept.values()
    assert len({kept[f"a{n}"] for n in (1, 2, 3)}) == 3 and all(len(kept[f"a{n}"]) == 12 and kept[f"a{n}"].isalpha() for n in (1, 2, 3)) and not asked
    f.close()


@pytest.mark.parametrize("then", ["<h1>Your application</h1><p><label>City <input id=city></label></p>",
                                  "<h1>Sign in</h1><form onsubmit='document.body.innerHTML=`<h1>Your application</h1><p><label>City <input id=city></label></p>`;return false'><label>Email <input type=email></label><label>Password <input type=password></label><button>Sign in</button></form>"])
def test_the_note_that_the_account_is_made_is_answered(page, then):
    """Dassault (Taleo): "An account has been created for you in the system. OK / Sign out"; left there, the site asked to sign in again."""
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><h2>Create your account</h2><form id=f><label>Email <input type=email required></label><label>Password <input type=password required></label><label>Confirm password <input type=password required></label><button>Create account</button></form>")
    page.evaluate("""then => { f.onsubmit = () => { document.body.innerHTML = '<h1>Registration Confirmation</h1><p>An account has been created for you in the system.</p><button id=ok>OK</button><button id=out>Sign out</button>';
        ok.onclick = () => { document.body.innerHTML = then; }; out.onclick = () => { document.body.innerHTML = 'Signed out'; }; return false; }; }""", then)
    f = Form(page, lambda q, *a: None)
    assert f.sign_in("asha@example.com", "Secret-1", known=False, may_create=True) == "in" and f.made and page.locator("#city").count() == 1
    f.close()


@pytest.mark.parametrize("links, why", [(True, ""), (False, "unknown")])
def test_the_links_stand_in_the_form_itself(page, links, why):
    """Natus (Dayforce): the papers are named in another row of the form than the tick; it was called ticked, and the page had taken it back."""
    from tests.exam.test_unit_beside import fill
    page.context.route("**/paper*", lambda r: r.fulfill(status=200, content_type="text/html", body="paper"))
    named = """<a href="http://x.test/paper1" target=_blank onclick="seen.add(1)">Privacy Statement</a> and <a href="http://x.test/paper2" target=_blank onclick="seen.add(2)">Terms of Use</a>""" if links else "our papers"
    f, rows, _ = fill(page, f"""<form><div><div>This is subject to {named}.</div></div>
        <div><div><label><input id=t type=checkbox required onchange="if (seen.size < 2) setTimeout(() => {{ t.checked = false; }}, 400)"> I agree to the statement, I clicked the links above and reviewed these documents.</label></div></div></form>
        <script>window.seen = new Set();</script>""", {"I agree": True})
    assert page.is_checked("#t") == links and rows[-1]["why"] == why
    f.close()


def test_a_paper_whose_name_is_broken_over_two_lines(page):
    """Natus (Dayforce): the link ran on to the next line, and the middle of it all lay on the text between."""
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><title>t</title><p style="width:420px;font:16px/24px Arial"><span style="display:inline-block;width:320px">This is subject to</span> <a href="#" onclick="window.hit=1">Our Global Privacy Statement</a> and to the terms of use, which you find there as well.</p>""")
    p = Page(page)
    b = next(b for b in p.gather("buttons") if b["text"].startswith("Our"))
    assert page.evaluate("document.querySelector('a').getClientRects().length") == 2
    assert p.click(b["frame"], b["id"]) and page.evaluate("window.hit") == 1


def test_a_tick_the_page_itself_draws_and_takes_back(page):
    """Natus (Dayforce): the box inside held the tick, the page's own state did not, and the form called it empty."""
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><title>t</title><form><label><my-tick checkedstate=unchecked></my-tick><span>I agree to the terms</span></label></form>
        <script>const r = document.querySelector('my-tick').attachShadow({mode: 'open'}); r.innerHTML = '<input type=checkbox aria-label="I agree to the terms" checked>';</script>""")
    held = lambda: [b["held"] for b in Page(page).boxes() if b["kind"] == "tick"]
    assert held() == [""]
    page.evaluate("document.querySelector('my-tick').setAttribute('checkedstate', 'checked')")
    assert held() == ["yes"]


@pytest.mark.parametrize("keeps", [True, False])
def test_a_pick_that_only_the_value_behind_it_shows(page, keeps):
    """Infinite (BrassRing): "Kerala", typed in full to search the list, looks the same once pressed; the select behind the box took it."""
    from src.atsapply.forms.act import Hand, No
    from src.atsapply.forms.page import Page
    page.set_content("""<!doctype html><title>t</title><form><p><label>Town <input></label></p><div><label id=l>State</label><select id=s style="display:none"><option value="159" selected>Assam</option></select>
        <input id=t role=combobox aria-autocomplete=list aria-expanded=false aria-labelledby=l aria-owns=o required><ul id=o role=listbox style="display:none"></ul></div></form><script>
        const all = {Assam: 159, Goa: 160, Kerala: 1506, Punjab: 170}, shut = () => { o.style.display = 'none'; o.innerHTML = ''; t.setAttribute('aria-expanded', 'false'); };
        t.onfocus = t.oninput = () => { o.innerHTML = Object.keys(all).filter(k => k.toLowerCase().includes(t.value.toLowerCase())).map(k => '<li role=option>' + k + '</li>').join(''); o.style.display = 'block'; t.setAttribute('aria-expanded', 'true');
          for (const l of o.children) l.onmousedown = e => { e.preventDefault(); t.value = l.textContent; if (KEEPS) s.innerHTML = '<option selected value=' + all[l.textContent] + '>' + l.textContent; shut(); }; };
        t.onblur = shut; t.value = 'Kerala'; t.focus();</script>""".replace("KEEPS", str(keeps).lower()))
    p = Page(page)
    try:
        Hand(p).pick(next(b for b in p.boxes() if b["kind"] == "list"), "Kerala")
        got = True
    except No:
        got = False
    assert got == keeps
