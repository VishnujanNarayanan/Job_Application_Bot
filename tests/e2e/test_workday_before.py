"""A box that is only clear from the question above it (NCR's salary amount, 2026-12-25)."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser, zoo  # noqa: E402,F401 - the shared browser fixture


def test_the_questions_above_a_box_go_with_it(board, monkeypatch) -> None:  # noqa: F811
    import tests.e2e.test_atsapply_zoo as Z
    seen = {}
    real = Z.match_form

    def spy(fields, *a, **k):
        seen.update({(f["label"] or f["context"]).rstrip("* "): f["before"] for f in fields})
        return real(fields, *a, **k)
    monkeypatch.setattr(Z, "match_form", spy)
    box = '<div data-automation-id=formField-{0}><fieldset><legend>{1}*</legend><input type=text id=q{0}></fieldset></div>'
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=(
        box.format(1, "Are you willing to relocate?") + box.format(2, "What is your Desired Annual Gross /Monthly Gross Salary?")
        + box.format(3, "Salary Currency") + box.format(4, "Please Enter Salary amount"))))
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    A.apply(board.new_page(), dict(_job("https://acme.wd3.myworkdayjobs.com/x"), site="ats:workday", job_id="workday-x"),
            dry_run=True, log=structlog.get_logger())
    assert [q.rstrip("* ") for q in seen["Please Enter Salary amount"]] == ["What is your Desired Annual Gross /Monthly Gross Salary?", "Salary Currency"]
    assert seen["Are you willing to relocate?"] == []


def test_a_drafts_old_text_is_answered_again(board, monkeypatch) -> None:  # noqa: F811
    box = '<div data-automation-id=formField-{0}><fieldset><legend>{1}*</legend><textarea id={3}Questionnaire--{0}>{2}</textarea></fieldset></div>'
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=(
        box.format(1, "Please enter your phone number", "INR", "primary") + box.format(2, "Which moon is your favourite?", "Titan", "primary")
        + box.format(3, "Phone number", "INR", "secondary") + box.format(4, "Your mobile phone number", "", "primary")
        # the box drawn again with the draft's text
        + "<script>setTimeout(() => { const o = document.getElementById('primaryQuestionnaire--4'); const t = o.cloneNode(); t.value = 'INR'; o.replaceWith(t); }, 1500)</script>")))
    page = board.new_page()
    monkeypatch.setattr(A, "_open_form", lambda page, site, url: page.goto(url) and "form")
    held = {}
    real = A.wait_filled

    def look(p, *a, **k):
        out = real(p, *a, **k)
        held.update(p.evaluate("() => Object.fromEntries([...document.querySelectorAll('textarea')].map((t) => [t.id.slice(-1), t.value]))"))
        return out
    monkeypatch.setattr(A, "wait_filled", look)
    A.apply(page, dict(_job("https://acme.wd3.myworkdayjobs.com/x"), site="ats:workday", job_id="workday-x"), dry_run=True, log=structlog.get_logger())
    assert held["1"] != "INR" and any(c.isdigit() for c in held["1"])
    assert held["2"] == "Titan"
    assert "INR" not in (held["3"], held["4"])


def test_a_drafts_choice_the_ai_confirms_is_answered(board, monkeypatch) -> None:  # noqa: F811
    """Thermo Fisher (2026-12-25): the draft's dropdown said "No", the AI said "No", and the box still counted as unanswered."""
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body="""
      <div data-automation-id=formField-1><fieldset><legend>Are you eligible for the lunar medal?*</legend>
      <button type=button aria-haspopup=listbox id=primaryQuestionnaire--1 aria-required=true aria-label=" No Required">No</button></fieldset></div>
      <script>const b = document.querySelector('button'); b.onclick = () => { if (document.querySelector('ul')) return;
        const u = document.createElement('ul'); u.setAttribute('role', 'listbox');
        for (const x of ['Select One', 'Yes', 'No']) { const l = document.createElement('li'); l.setAttribute('role', 'option'); l.textContent = x;
          l.onclick = () => { if (b.textContent !== x) b.textContent = x; u.remove(); }; u.append(l); }
        document.body.append(u); };
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') document.querySelector('ul')?.remove(); });</script>"""))
    page = board.new_page()
    page.expose_function("__jabRequest", A._forward_ats)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    asked = page.evaluate("() => window.__jabFallbacks")
    assert [a["answer"] for a in asked] == [None], asked
    assert A.problems(page)
    page.evaluate("(a) => window.__jabRescan(true, a)", [{"question": asked[0]["question"], "value": "No", "at": asked[0]["at"]}])
    page.wait_for_timeout(5000)
    assert page.inner_text("button") == "No" and not A.problems(page)


_LISTS = """<script>for (const b of document.querySelectorAll('button')) b.onclick = () => { if (document.querySelector('ul')) return;
        const u = document.createElement('ul'); u.setAttribute('role', 'listbox');
        for (const x of b.dataset.opts.split('|')) { const l = document.createElement('li'); l.setAttribute('role', 'option');
          l.textContent = x; l.onclick = () => { b.textContent = x; u.remove(); }; u.append(l); }
        document.body.append(u); };
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') document.querySelector('ul')?.remove(); });</script>"""


@pytest.mark.parametrize("opts,want", [("Select One|Landline|Mobile", "Mobile"), ("Select One|Fax|Landline", "Landline")])
def test_a_drafts_landline_becomes_the_mobile(board, opts, want) -> None:  # noqa: F811
    """Dow (2026-12-25). A list with no mobile keeps what it had."""
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=f"""
      <div data-automation-id=formField-phoneType><label for=phoneNumber--phoneType>Phone Device Type*</label>
      <button type=button aria-haspopup=listbox name=phoneType id=phoneNumber--phoneType aria-required=true data-opts="{opts}">Landline</button></div>""" + _LISTS))
    page = board.new_page()
    page.expose_function("__jabRequest", A._forward_ats)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    assert page.inner_text("button") == want and not A.problems(page)


@pytest.mark.parametrize("draft,want", [("held", "JLL Careers"), ("true", "Acme Careers")])
def test_the_source_of_the_last_application_is_checked(zoo, draft, want) -> None:  # noqa: F811
    zoo.job = {"found": True, "company": "Acme", "role": "Data Engineer", "location": "Pune, Maharashtra, India"}
    page = zoo.open(f"https://acme.wd3.myworkdayjobs.com/en-US/careers/job/x/apply/applyManually?tree=jll&draft={draft}",
                    "workday_questions.html", auto={"jobId": "job-1", "noFiles": True})
    zoo.settle(page, 6000)
    assert page.evaluate("() => [...document.querySelectorAll('#srcbox [data-automation-id=selectedItem]')].map(x => x.textContent)") == [want]


def test_a_drafts_wrong_nationality_is_put_right(board) -> None:  # noqa: F811
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body="""
      <div data-automation-id=formField-nationality><label for=personalInfoPerson--nationality>Primary Nationality*</label>
      <button type=button aria-haspopup=listbox name=nationality id=personalInfoPerson--nationality aria-required=true>British Indian Ocean Territory</button></div>
      <script>const b = document.querySelector('button'); b.onclick = () => { if (document.querySelector('ul')) return;
        const u = document.createElement('ul'); u.setAttribute('role', 'listbox');
        for (const x of ['Select One', 'British Indian Ocean Territory', 'India', 'Indonesia']) { const l = document.createElement('li'); l.setAttribute('role', 'option');
          l.textContent = x; l.onclick = () => { b.textContent = x; u.remove(); }; u.append(l); }
        document.body.append(u); };
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') document.querySelector('ul')?.remove(); });</script>"""))
    page = board.new_page()
    page.expose_function("__jabRequest", A._forward_ats)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    assert page.inner_text("button") == "India"


def test_the_page_is_not_left_before_the_answers_are_in(board) -> None:  # noqa: F811
    """A slow reply: the bot went on with the source the site remembered (Ecolab, 2026-12-25)."""
    import time

    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body="""
      <div data-automation-id=formField-phoneType><label for=phoneNumber--phoneType>Phone Device Type*</label>
      <button type=button aria-haspopup=listbox name=phoneType id=phoneNumber--phoneType aria-required=true data-opts="Select One|Landline|Mobile">Landline</button></div>""" + _LISTS))
    page = board.new_page()

    def slowly(request):
        if (request.get("url") or "").endswith("/autofill/match"):
            time.sleep(14)
        return A._forward_ats(request)
    page.expose_function("__jabRequest", slowly)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    assert page.inner_text("button") == "Mobile"


def test_a_drafts_text_no_rule_answers_is_asked_again(board) -> None:  # noqa: F811
    """Comcast's past supervisor kept a draft's wrong name (2026-12-25)."""
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body="""
      <fieldset><div data-automation-id=formField-q1><label for=primaryQuestionnaire--q1>Name and contact of at least one past supervisor*</label>
      <textarea id=primaryQuestionnaire--q1 aria-required=true>Asha Rao</textarea></div></fieldset>"""))
    page = board.new_page()
    page.expose_function("__jabRequest", A._forward_ats)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    asked = page.evaluate("() => (window.__jabFallbacks || []).map((x) => [x.question, x.answer])")
    assert len(asked) == 1 and "supervisor" in asked[0][0] and asked[0][1] is None


def test_a_false_source_is_put_right_before_the_page_is_left(board) -> None:  # noqa: F811
    """The userscript's own press did not take (Ecolab, 2026-12-25): the bot clicks, and never leaves a false one."""
    deaf = "const real = b.onclick; b.onclick = (e) => { if (e.isTrusted) real(e); };"
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body="""
      <div data-automation-id=formField-source><label for=source--source>How Did You Hear About Us?*</label>
      <button type=button aria-haspopup=listbox name=source id=source--source aria-required=true
        data-opts="Select One|Internet Job Board - CareerBuilder|Internet Job Board - Other|Referral">Internet Job Board - CareerBuilder</button></div>"""
                                                                            + _LISTS + "<script>window.jam = () => { const b = document.querySelector('button'); " + deaf + " }</script>"))
    page = board.new_page()
    page.expose_function("__jabRequest", A._forward_ats)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    assert page.inner_text("button") == "Internet Job Board - Other"
    page.evaluate("() => { document.querySelector('button').textContent = 'Internet Job Board - CareerBuilder'; jam(); }")
    assert A.wd_source(page, "workday-x", structlog.get_logger()) is None
    assert page.inner_text("button") == "Internet Job Board - Other"
    page.evaluate("() => { const b = document.querySelector('button'); b.textContent = 'Internet Job Board - CareerBuilder'; b.onclick = null; }")
    page.set_default_timeout(1000)
    assert A.wd_source(page, "workday-x", structlog.get_logger()) == "Internet Job Board - CareerBuilder"


def test_a_form_drawn_late_is_answered_before_next(board, monkeypatch) -> None:  # noqa: F811
    """The first look found an empty page and counted as done (Ecolab, 2026-12-25)."""
    import time

    box = """<div data-automation-id=formField-phoneType><label for=phoneNumber--phoneType>Phone Device Type*</label>
      <button type=button aria-haspopup=listbox name=phoneType id=phoneNumber--phoneType aria-required=true data-opts="Select One|Landline|Mobile">Landline</button></div>"""
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=(
        "<main></main>" + _LISTS.replace("<script>", "<script>setTimeout(() => { document.querySelector('main').innerHTML = `" + box + "`; "
                                         "const b = document.querySelector('button'); b.onclick = () => window.openList(b); }, 5200); window.openList = (b) => {"
                                         " if (document.querySelector('ul')) return; const u = document.createElement('ul'); u.setAttribute('role', 'listbox');"
                                         " for (const x of b.dataset.opts.split('|')) { const l = document.createElement('li'); l.setAttribute('role', 'option');"
                                         " l.textContent = x; l.onclick = () => { b.textContent = x; u.remove(); }; u.append(l); } document.body.append(u); };", 1))))
    page = board.new_page()

    def slowly(request):
        if (request.get("url") or "").endswith("/autofill/match"):
            time.sleep(5)
        return A._forward_ats(request)
    page.expose_function("__jabRequest", slowly)
    page.goto("https://acme.wd3.myworkdayjobs.com/x")
    A._inject(page, "workday-x", no_files=True)
    A.wait_filled(page)
    page.wait_for_selector("button")
    assert page.inner_text("button") == "Landline"
    A.answers_in(page)
    assert page.inner_text("button") == "Mobile"
    began = time.monotonic()
    assert A.answers_in(page) is False and time.monotonic() - began < 4
