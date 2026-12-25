"""No password in an exception, a log line or a failure folder: Playwright's own error text holds
what it was typing (``fill("...")``). Invented secret, fake pages."""
import json

import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from src.atsapply import run as runner  # noqa: E402
from tests.e2e.test_atsapply_zoo import _job, board  # noqa: E402,F401
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

SECRET = 'FAKE-"SECRET"&-123'
#: Clickable, then greyed as the site works: Playwright waits for it and gives up.
GREYED = "<input data-automation-id=password type=password name=password onfocus='this.disabled=true'>"


def _written(tmp_path) -> str:
    return "\n".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file() and p.suffix != ".png")


def _clean(text: str) -> bool:
    return not any(w in text for w in ("FAKE-", "SECRET", "&-123", "&amp;-123"))


@pytest.fixture
def page(board, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WORKDAY_PASSWORD", SECRET)
    monkeypatch.setenv("SF_PASSWORD_ACME", SECRET)
    p = board.new_page()
    p.set_default_timeout(1500)
    yield p
    p.close()


def test_a_password_box_that_cannot_be_filled_never_quotes_it(page) -> None:
    page.set_content(GREYED)
    with pytest.raises(Exception) as err:
        A._wd_fill(page, "password", SECRET)
    exc = err.value
    while exc is not None:
        assert _clean(str(exc)), str(exc)
        exc = exc.__cause__ or exc.__context__


def test_workdays_sign_in_leaves_no_password_in_the_failure_folder(page, tmp_path, monkeypatch) -> None:
    def op(page, site, url):
        page.set_content(GREYED)
        A._wd_fill(page, "password", SECRET)

    monkeypatch.setattr(A, "_open_form", op)
    out = runner._apply_one(page, dict(_job(), site="ats:workday", job_id="workday-x"), dry=True)
    assert out.status == "error" and "password" in out.detail and _clean(out.detail)
    assert (tmp_path / "failures" / "index.jsonl").exists() and _clean(_written(tmp_path))


def test_successfactors_sign_in_never_quotes_it(page, monkeypatch) -> None:
    from types import SimpleNamespace

    import src.autofill.facts as F

    monkeypatch.setattr(F, "load_facts", lambda: SimpleNamespace(values={"email": "me@example.com"}))
    monkeypatch.setattr(A, "_sf_wait", lambda page, wanted, s: "login" if "login" in wanted else None)
    page.set_content("<input name=username><input type=password disabled>")
    with pytest.raises(Exception) as err:
        A._sf_enter_once(page, "https://careers.acme.com/job/1")
    assert "password" in str(err.value) and _clean(str(err.value))


def test_a_page_that_writes_the_password_in_its_html_is_kept_without_it(page, tmp_path) -> None:
    page.set_content("<input id=p type=password><p id=t></p>")
    page.evaluate("s => { p.setAttribute('value', s); t.textContent = s; t.className = 'jab-missing'; t.title = s; }", SECRET)
    A.record_failure(page, "workday-x", "login", f'fill("{SECRET}")', [f"said {SECRET}"])
    said = _written(tmp_path)
    assert _clean(said) and "(secret)" in said
    assert json.loads(next(tmp_path.rglob("failure.json")).read_text())["tag"] == "login"


def test_any_other_error_that_quotes_a_password_is_cleaned(page, monkeypatch) -> None:
    def boom(*a, **k):
        raise RuntimeError(f'Timeout\n - fill("{SECRET}")')

    monkeypatch.setattr(A, "_open_form", boom)
    with pytest.raises(RuntimeError) as err:
        A.apply(page, _job(), dry_run=True, log=structlog.get_logger())
    assert "Timeout" in str(err.value) and _clean(str(err.value))
