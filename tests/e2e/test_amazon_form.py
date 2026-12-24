"""Amazon's own form controls (atoz.amazon, 2026-12-24)."""
from tests.e2e.test_form_zoo import browser, zoo  # noqa: F401 - the fixtures

URL = "https://atoz.amazon.work/en-us/jobs/applications/1/apply"


def test_amazon_dropdowns_radios_and_short_boxes(zoo) -> None:  # noqa: F811
    zoo.job = {"found": True, "company": "Amazon", "role": "Data Engineer", "location": "Chennai, TN, IND"}
    p = zoo.tmp / "ats_answers.yaml"
    long = "Data engineering with Python and SQL. Then a second sentence that is too long for the box."
    p.write_text(p.read_text().replace("\nunanswered:", f'\n  domain_skills:\n    asks: ["list your domain skills"]\n    answer: "{long}"\n'
                 '  work_place:\n    asks: ["preferred work location"]\n    answer: Pune\n    choose: ["Pune", "Bangalore"]\nunanswered:'))
    page = zoo.open(URL, "amazon_basic.html", auto={"jobId": "job-1", "noFiles": True, "neverSkip": True})
    zoo.settle(page, 5000)
    assert page.inner_text("#country-toggle-button") == "India"
    assert page.inner_text("#loc-toggle-button") == "Bangalore"
    assert (page.is_checked("#rel-YES"), page.is_checked("#rel-NO")) == (True, False)
    assert page.input_value("#skills") == "Data engineering with Python and SQL."
    sent = {f["label"].strip(" *"): f for name, body in zoo.calls if name == "/autofill/match" for f in body["fields"]}
    assert "Country/Region" in sent and sent["Are you willing to relocate?"]["options"] == ["Yes", "No"], list(sent)


def test_a_saved_drafts_wrong_choice_is_answered_again(zoo) -> None:  # noqa: F811
    """An earlier run's wrong answer stays ticked in Amazon's saved draft (2026-12-24)."""
    zoo.job = {"found": True, "company": "Amazon", "role": "Data Engineer", "location": "Chennai, TN, IND"}
    page = zoo.open(URL + "?draft=no", "amazon_basic.html", auto={"jobId": "job-1", "noFiles": True, "neverSkip": True})
    zoo.settle(page, 3000)
    assert (page.is_checked("#rel-YES"), page.is_checked("#rel-NO")) == (True, False)


def test_a_question_that_left_the_page_is_not_asked(zoo) -> None:  # noqa: F811
    """"Which sanctioned country?" goes when the answer above it turns to No (2026-12-24)."""
    zoo.job = {"found": True, "company": "Amazon", "role": "Data Engineer", "location": "Chennai, TN, IND"}
    page = zoo.open(URL + "?follow=1", "amazon_basic.html", auto={"jobId": "job-1", "noFiles": True, "neverSkip": True})
    asked = "() => window.__jabOpenFallbacks().filter((x) => x.answer === null).map((x) => x.question)"
    assert any("favourite moon" in q for q in page.evaluate(asked))
    page.evaluate("() => document.getElementById('follow').remove()")
    assert not any("favourite moon" in q for q in page.evaluate(asked))


def test_an_expired_sign_in_goes_by_the_applicants_card(zoo, monkeypatch) -> None:  # noqa: F811
    """The employees' login page has the applicants' "Log In" in a card below (2026-12-24)."""
    import structlog

    from src.atsapply import amazon

    page = zoo.context.new_page()
    html = """<h2>Log in</h2><input id="associate-login-input"><button type="submit">Continue</button>
      <div data-testid="jobseeker-card"><h2>Log in to the Amazon A to Z public experience</h2>
      <button type="button" onclick="document.body.innerHTML = '<input id=login-email>';
        document.querySelector('#login-email').addEventListener('keydown', (e) => { if (e.key === 'Enter')
          document.body.innerHTML = '<nav aria-label=\\'Application progress\\'>x</nav><main><h1>Resume</h1></main>'; })">Log In</button></div>"""
    page.route("**/*", lambda r: r.fulfill(body=html, content_type="text/html"))
    monkeypatch.setattr(amazon, "_to_resume", lambda p: True)
    assert amazon.enter(page, URL, "t@example.com", structlog.get_logger(), limit_s=15) == "form"


def test_a_page_waiting_for_the_code_is_left_open(zoo) -> None:  # noqa: F811
    """The operator types the code there; the next run used to navigate away from it (2026-12-24)."""
    import structlog

    from src.atsapply import amazon

    page = zoo.context.new_page()
    page.set_content("<h1>Enter verification code</h1><input id=code>")
    assert amazon.enter(page, URL, "t@example.com", structlog.get_logger(), limit_s=3) == "code"
    assert page.locator("#code").count() == 1
