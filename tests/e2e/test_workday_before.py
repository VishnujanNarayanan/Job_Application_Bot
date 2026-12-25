"""A box that is only clear from the question above it (NCR's salary amount, 2026-12-25)."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture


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
    box = '<div data-automation-id=formField-{0}><fieldset><legend>{1}*</legend><textarea id=primaryQuestionnaire--{0}>{2}</textarea></fieldset></div>'
    board.route("https://acme.wd3.myworkdayjobs.com/**", lambda r, _: r.fulfill(status=200, content_type="text/html", body=(
        box.format(1, "Please enter your phone number", "INR") + box.format(2, "Which moon is your favourite?", "Titan"))))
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
