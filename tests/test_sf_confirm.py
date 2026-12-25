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


def test_an_untested_workday_company_gets_no_real_application(monkeypatch):
    from src.atsapply import run as R
    jobs = [{"job_id": "workday-acme_wd5_2-1", "site": "ats:workday", "apply_url": "https://acme.wd5.myworkdayjobs.com/2/job/x_1/apply"},
            {"job_id": "workday-beta_co_wd1_Ext-2", "site": "ats:workday"},
            {"job_id": "phenom-careers.gamma.com-3", "site": "ats:workday", "apply_url": "https://gamma.wd3.myworkdayjobs.com/g/job/x_3/apply"},
            {"job_id": "ashby-delta-4", "site": "ats:ashby"}]
    monkeypatch.setattr(R, "candidates", lambda tried, waiting: jobs)
    monkeypatch.setattr(R, "retry_failed", lambda *a: [])
    ids = lambda conf, dry=False: [j["job_id"][:9] for j in (monkeypatch.setattr(R, "cfg", lambda: conf), R.queue({}, dry))[1]]  # noqa: E731
    assert ids({"workday_tested": ["acme.wd5"]}) == ["workday-a", "ashby-del"]
    assert ids({"workday_tested": ["beta_co.wd1", "Gamma.wd3"]}) == ["workday-b", "phenom-ca", "ashby-del"]
    assert ids({"workday_tested": []}) == ["ashby-del"]
    from src.atsapply import sites
    assert sites.workday_board("workday-paypal_site.wd1_jobs-R1", "https://wd1.myworkdaysite.com/recruiting/paypal/jobs/job/x_R1") == "paypal_site.wd1"
    assert len(ids({"workday_tested": ["acme.wd5"]}, dry=True)) == 4 and len(ids({})) == 4


def test_getting_started_in_a_job_description_is_not_the_form():
    assert A._SF_FIRST_STEP.search("1. Getting Started")
    assert A._SF_FIRST_STEP.search("Getting Started")
    assert not A._SF_FIRST_STEP.search("Getting started with ADK: https://www.skills.google/catalog_lab/32017")
