"""Oracle Recruiting forms (#408), on a page built as Oracle's own program builds them."""

from __future__ import annotations

import io

import pytest

pytest.importorskip("playwright.sync_api")

import structlog  # noqa: E402

from src.atsapply import apply as ats  # noqa: E402
from src.atsapply import mail_code, sites  # noqa: E402
from src.autofill.facts import load_facts  # noqa: E402
from tests.e2e.harness import FAKE_PDF, ZOO  # noqa: E402
from tests.e2e.test_atsapply_zoo import board as _board  # noqa: E402,F401 - fixture reused below
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401

HOST = "https://abcd.fa.us2.oraclecloud.com"
JOB = HOST + "/hcmUI/CandidateExperience/en/sites/CX_1/job/155"
board = _board


@pytest.fixture
def oracle(board, tmp_path, monkeypatch):  # noqa: F811
    html = (ZOO / "oracle.html").read_text()
    board.route(HOST + "/**", lambda r, q: r.fulfill(status=200, content_type="text/html", body=html))
    answers = tmp_path / "ats_answers.yaml"
    answers.write_text(answers.read_text().replace("answers:\n", 'answers:\n  postal_code: "411001"\n', 1).replace("unanswered:", """\
  pan_number:
    asks: ["permanent account number", "pan number"]
    answer: "ABCDE1234F"
  aadhaar_number:
    asks: ["aadhaar number", "national id"]
    answer: "000011112222"
unanswered:"""))
    monkeypatch.setattr("src.autofill.facts.load_facts", lambda *a, **k: load_facts(
        tmp_path / "profile.json", answers, tmp_path / "ats_learned.yaml"))
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(FAKE_PDF))
    asked = []
    monkeypatch.setattr(mail_code, "wait_for_code", lambda company, since, **k: asked.append((company, since)) or board.codes.pop(0))
    board.codes, board.asked, board.upload = [], asked, 201
    board.route("**/child/attachments", lambda r, q: r.fulfill(status=board.upload, body="{}"))

    def run(query: str = "", dry_run: bool = False):
        page = board.new_page()
        job = {"job_id": "oracle-abcd.fa.us2.oraclecloud.com_CX_1-155", "site": "ats:oracle", "url": JOB,
               "apply_url": JOB + query, "role": "Data Engineer", "company": "Example Co"}
        return page, ats.apply(page, job, dry_run=dry_run, log=structlog.get_logger())
    run.board = board
    return run


def test_a_new_email_goes_straight_to_the_form_and_every_kind_of_field_is_filled(oracle) -> None:
    page, out = oracle()
    assert out.status == "applied", out
    first, second, third = page.evaluate("() => window.sent.map((s) => Object.fromEntries(s))")
    assert first == {"Last Name": "Person", "First Name": "Test", "Date of Birth": "March 4 2000", "Phone Number": "+91 9000000000"}
    assert second["Notice Period"] == "0 - 15 Days" and second["Willing to Relocate"] == "Yes"
    assert second["Favourite moon"] == ""   # not required, no answer: left empty
    assert third == {"Full Name": "Test Person"}
    assert page.evaluate("() => window.documents") == [["Permanent Account Number", "ABCDE1234F"]]
    assert page.evaluate("() => window.asked") == ["test@example.com", "", True]   # the hidden trap box stays empty
    assert page.evaluate("() => window.resume").endswith(".pdf") and out.resume.startswith("attached")
    assert oracle.board.asked == []


def test_lists_built_as_grids_are_read_too(oracle) -> None:
    """Pearson, 2026-12-27: no row was found, so the city, PIN code and school stayed empty."""
    page, out = oracle("?grid")
    assert out.status == "applied", out
    second = dict(page.evaluate("() => window.sent[1]"))
    assert second["Notice Period"] == "0 - 15 Days" and second["Willing to Relocate"] == "Yes"


@pytest.mark.parametrize("pin", ["six", "one"])
def test_a_known_email_is_asked_for_the_code(oracle, pin) -> None:
    oracle.board.codes = ["246810"]
    page, out = oracle(f"?start=code&pin={pin}")
    assert out.status == "applied", out
    assert page.evaluate("() => window.codes") == ["246810"] and oracle.board.asked[0][0] == "Example Co"


def test_the_short_form_is_left_for_the_ordinary_one(oracle) -> None:
    """Digitide and EXL (2026-12-27): "upload your resume, or fill out manually"."""
    page, out = oracle("?short=1")
    assert out.status == "applied" and page.evaluate("() => window.sent.length") == 3, out


def test_a_late_code_is_asked_for_again(oracle) -> None:
    oracle.board.codes = [None, None, "246810"]
    page, out = oracle("?start=code")
    assert out.status == "applied"
    times = [when for _, when in oracle.board.asked]
    assert len(times) == 3 and times == sorted(set(times))   # only a code newer than the last ask
    assert page.evaluate("() => window.resent") == 2


def test_a_dead_send_again_button_holds_the_job(oracle) -> None:
    oracle.board.codes = [None]
    page, out = oracle("?start=code&dead")
    assert out.status == "email_code" and page.evaluate("() => window.submitted") == 0


def test_no_code_holds_the_job(oracle) -> None:
    oracle.board.codes = [None, None, None]
    page, out = oracle("?start=code")
    assert out.status == "email_code" and page.evaluate("() => window.submitted") == 0


def test_a_code_after_submit_finishes_the_application(oracle) -> None:
    oracle.board.codes = ["246810"]
    page, out = oracle("?end=code")
    assert out.status == "applied", (out.detail, page.evaluate("() => [window.codes, document.body.innerText.slice(0, 300)]"))
    assert page.evaluate("() => window.submitted") == 1


def test_a_link_to_press_in_an_email_is_not_applied(oracle) -> None:
    _, out = oracle("?end=link")
    assert out.status == "email_code" and "not sent yet" in out.detail


@pytest.mark.parametrize("start, status", [("applied", "applied"), ("closed", "closed"), ("outage", "error")])
def test_what_the_page_says_first(oracle, start, status) -> None:
    page, out = oracle(f"?start={start}")
    assert out.status == status and page.evaluate("() => window.submitted") == 0


def test_an_unknown_required_list_is_asked_with_its_options(oracle) -> None:
    page, out = oracle("?moon")
    assert out.status == "waiting" and page.evaluate("() => window.submitted") == 0
    assert [(a["question"], a["options"]) for a in out.asks] == [("Favourite moon", ["Io", "Europa", "Titan"])]


def test_a_practice_run_never_submits(oracle) -> None:
    page, out = oracle(dry_run=True)
    assert out.status == "dry_run" and page.evaluate("() => window.submitted") == 0


def test_only_a_practised_company_is_applied_to() -> None:
    assert not sites.untested_oracle("ats:oracle", ["abcd"], JOB)
    assert sites.untested_oracle("ats:oracle", ["other"], JOB) and sites.untested_oracle("ats:oracle", None, JOB)
    assert not sites.untested_oracle("ats:workday", None, "https://x.wd1.myworkdayjobs.com/a/job/b_1")


def test_a_resume_the_site_did_not_save_stops_the_job(oracle) -> None:
    oracle.board.upload = 500
    page, out = oracle()
    assert out.status == "skipped" and "resume" in out.detail and page.evaluate("() => window.submitted") == 0


def test_both_documents_when_the_site_names_both(oracle) -> None:
    page, out = oracle("?id=Provide%20your%20PAN%20Card%20and%20Aadhaar%20Card", dry_run=True)
    assert out.status == "dry_run", out
    assert sorted(page.evaluate("() => window.documents")) == [["Aadhaar Number", "000011112222"], ["Permanent Account Number", "ABCDE1234F"]]


@pytest.mark.parametrize("said, want", [("Your Aadhaar is needed", ["Aadhaar Number"]), ("A valid PAN card", ["Permanent Account Number"]),
                                        ("Identity details", ["Aadhaar Number"]), ("Company details", ["Aadhaar Number"])])
def test_the_document_given(said, want) -> None:
    from src.atsapply.oracle import wanted_documents

    assert wanted_documents(said, ["Aadhaar Number", "Permanent Account Number"]) == want
    assert wanted_documents(said, []) == ["National ID"]


def test_every_pages_answers_are_kept(oracle) -> None:
    _, out = oracle(dry_run=True)
    for line in ("Page 1: Last Name: Person", "Page 1: Date of Birth: March 4 2000", "Page 2: Notice Period: 0 - 15 Days",
                 "Page 2: Willing to Relocate: Yes", "Page 2: Favourite moon: (empty)", "Page 3: Full Name: Test Person"):
        assert line in out.review_text.split("\n")
    assert "ABCDE1234F" not in out.review_text


def test_the_job_and_the_degree_go_into_the_history(oracle) -> None:
    page, out = oracle("?history", dry_run=True)
    assert out.status == "dry_run", out
    job, degree = page.evaluate("() => window.entries")
    assert job == {"Employer Name": "Acme Analytics", "Job Title": "Data Engineer", "Start Date": "June 2025", "End Date": "",
                   "Current Job": True, "Employer Country": "India"}
    assert degree["Degree"] == "Bachelor of Engineering / Technology (BE/BTech)" and degree["Education Level"] == "Graduation"
    assert degree["School Name"] == "Example Institute of Technology" and degree["End Date"] == "April 2025"


def test_the_aadhaar_from_a_list_when_the_site_does_not_say_which(oracle) -> None:
    page, out = oracle("?idlist&id=Captured%20as%20per%20policy", dry_run=True)
    assert out.status == "dry_run", out
    assert page.evaluate("() => window.documents") == [["Aadhaar Number", "000011112222"]]


def test_the_email_never_goes_into_the_code_boxes(oracle) -> None:
    oracle.board.codes = [None, None, None]
    page, out = oracle("?end=code")
    assert out.status == "email_code"
    assert page.evaluate("() => [...document.querySelectorAll('.pin-code-input__input')].map((b) => b.value).join('')") == ""


def test_a_wrong_answer_left_by_the_last_try_is_replaced(oracle) -> None:
    page, out = oracle("?draft", dry_run=True)
    assert out.status == "dry_run", out
    assert page.evaluate("() => window.works") == "No"
    assert "Notice Period: 0 - 15 Days" in out.review_text


def test_a_label_that_asks_nothing_takes_the_text_above_it(oracle) -> None:
    page, out = oracle("?vague", dry_run=True)
    assert out.status == "dry_run", out
    assert "Are you legally authorized to work in India? Please provide a response: Yes" in out.review_text


@pytest.mark.parametrize("left", ["state", "area"])
def test_another_state_left_in_the_draft_is_emptied_and_the_pin_code_is_the_home_city_s(oracle, left) -> None:
    """Kotak's draft held Mumbai: its PIN list then had only that state's codes (2026-12-26)."""
    page, out = oracle(f"?place={left}", dry_run=True)
    assert out.status == "dry_run", out
    assert page.evaluate("() => window.area") == "411001, Pune, Maharashtra"
