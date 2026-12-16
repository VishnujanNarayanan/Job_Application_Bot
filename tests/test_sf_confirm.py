"""SuccessFactors confirmation (HCLTech, 2026-12-16): the "Success" popup after Apply sits in a UI5
shadow root and names the job, so it was read as "unconfirmed"."""
import pytest

from src.atsapply import apply as A, sites

POPUP = "Your application for Senior Technical Lead has been submitted. Additionally, your profile has been updated with this information."


def test_successfactors_success_words_name_the_job():
    assert sites.SITES["successfactors"].success.search(POPUP)


def test_deep_text_reads_a_popup_inside_a_shadow_root():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        with pw.sync_playwright() as p:
            b = p.chromium.launch()
            page = b.new_page()
            page.set_content("<p>Review</p><x-dialog></x-dialog><script>"
                             "const h = document.querySelector('x-dialog').attachShadow({mode: 'open'});"
                             f"h.innerHTML = '<div role=dialog><b>Success</b><p>{POPUP}</p></div>';</script>")
            assert "has been submitted" not in A._text(page)
            deep = A._deep_text(page)
            b.close()
    except Exception as exc:  # noqa: BLE001 - no browser installed here
        pytest.skip(f"no browser: {exc}")
    assert "Review" in deep and sites.SITES["successfactors"].success.search(deep)


def test_held_boards_are_left_out_of_the_queue(monkeypatch):
    from src.atsapply import run as R
    jobs = [{"job_id": "successfactors-careers.wipro.com-1", "site": "ats:successfactors"},
            {"job_id": "successfactors-careers.hcltech.com-2", "site": "ats:successfactors"}]
    monkeypatch.setattr(R, "candidates", lambda tried, waiting: jobs)
    monkeypatch.setattr(R, "retry_failed", lambda *a: [])
    monkeypatch.setattr(R, "cfg", lambda: {"hold_boards": ["careers.wipro.com"]})
    assert [j["job_id"] for j in R.queue({}, False)] == ["successfactors-careers.hcltech.com-2"]


def test_getting_started_in_a_job_description_is_not_the_form():
    assert A._SF_FIRST_STEP.search("1. Getting Started")
    assert A._SF_FIRST_STEP.search("Getting Started")
    assert not A._SF_FIRST_STEP.search("Getting started with ADK: https://www.skills.google/catalog_lab/32017")
