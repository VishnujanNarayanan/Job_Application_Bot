"""A failed sign-in is asked once per company, with a link and a button that carries on (2026-12-31);
and an account at one company of Workday's shared site is no account at the next (Wells Fargo)."""
import json

import pytest

from src.atsapply import apply as A
from src.atsapply import run, signin_help
from src.atsapply.apply import Outcome
from src.autoapply import questions
from src.autoapply import run as linkedin

SHARED = "https://wd1.myworkdaysite.com/en-US/recruiting/{}/Careers/job/Pune/Dev_R-{}"
WHY = "the company's Workday refused the bot's password (an older account there may have another)"


def job(n: int, company: str = "acme") -> dict:
    url = SHARED.format(company, n)
    return {"job_id": f"workday-{company}-{n}", "role": f"Dev {n}", "company": company.title(), "site": "ats:workday", "url": url, "apply_url": url, "score": 9}


@pytest.fixture()
def calls(monkeypatch, tmp_path):
    out = {"bot": [], "tell": []}
    monkeypatch.setattr(run, "STATE", tmp_path / "ats" / "state.json")
    monkeypatch.setattr(A, "WD_ACCOUNTS", tmp_path / "ats" / "accounts.json")
    monkeypatch.setattr(questions, "STORE", tmp_path / "q" / "questions.json")
    monkeypatch.setattr(questions, "_chat", lambda: "7")
    monkeypatch.setattr(questions, "_call", lambda method, **k: out["bot"].append((method, k)) or {"message_id": 5})
    monkeypatch.setattr(linkedin, "tell", lambda job_id, status, text, **k: out["tell"].append((job_id, status, text)))
    monkeypatch.setattr(A, "wd_password", lambda: "Not-A-Real-1")
    return out


def fail(state: dict, j: dict) -> None:
    run.report(state, j, Outcome("login", WHY), dry=False)


def press(sid: str) -> None:
    questions._apply_updates([{"update_id": 1, "callback_query": {"id": "c", "data": f"sn:{sid}", "message": {
        "message_id": 5, "text": "Acme", "chat": {"id": 7}}}}], "7")


def test_accounts_on_the_shared_site_are_kept_apart():
    assert len({A._wd_tenant(SHARED.format(c, 1)) for c in ("wf", "acme")}) == 2
    assert A._wd_tenant(SHARED.format("wf", 1)) == A._wd_tenant("https://wd1.myworkdaysite.com/recruiting/wf/Careers/login") == "wd1/wf/Careers"
    assert A._wd_tenant("https://acme.wd3.myworkdayjobs.com/en-US/External/job/x") == "acme.wd3/External"  # as before


def test_one_message_a_company_with_the_link_and_the_button(calls):
    state: dict = {}
    for j in (job(1), job(2), job(3, "other")):
        fail(state, j)
    assert [m for m, _ in calls["bot"]] == ["sendMessage"] * 2 and all(t[2] is None for t in calls["tell"])
    sent = calls["bot"][0][1]
    assert "https://wd1.myworkdaysite.com/en-US/recruiting/acme/Careers/login" == sent["reply_markup"]["inline_keyboard"][0][0]["url"]
    assert sent["reply_markup"]["inline_keyboard"][1][0]["callback_data"] == "sn:s1" and WHY in sent["text"]


def test_done_puts_every_job_there_back_in_the_line(calls, monkeypatch):
    state: dict = {}
    for j in (job(1), job(2), job(3, "other")):
        fail(state, j)
    state["tried"][job(2)["job_id"]]["status"] = "applied"  # sent since: never twice
    run.save_state(state)
    A._wd_note_refused("wd1/acme", "Not-A-Real-1")
    A._wd_note_refused("wd1/other", "Not-A-Real-1")
    press("s1")
    now = run.load_state()
    monkeypatch.setattr(run, "candidates", lambda *a, **k: [])
    monkeypatch.setattr(run, "one_job", lambda i: None)
    monkeypatch.setattr(run.sites, "untested_workday", lambda *a: False)
    assert [j["job_id"] for j in run.queue(now, False)] == [job(1)["job_id"]]
    assert list(now["signins"]) == ["wd1/other"] and not A._wd_is_refused("wd1/acme") and A._wd_is_refused("wd1/other")
    assert json.loads(A.WD_ACCOUNTS.read_text())["wd1/acme/Careers"] == "email"
    assert calls["bot"][-1][0].startswith("edit") and "1 job back" in calls["bot"][-1][1]["text"]
    press("s1")  # pressed twice
    assert run.load_state() == now


def test_a_google_account_gets_no_link_that_cannot_help(calls):
    run.report({}, job(1), Outcome("login", "the way in here is Google's sign-in"), dry=False)
    rows = calls["bot"][0][1]["reply_markup"]["inline_keyboard"]
    assert len(rows) == 1 and "on the laptop" in calls["bot"][0][1]["text"]
    assert signin_help.link_of({"url": "https://jobs.example.com/1"}) == "https://jobs.example.com/1"


def test_when_the_bot_cannot_send_it_the_old_message_goes_out(calls, monkeypatch):
    monkeypatch.setattr(questions, "_call", lambda *a, **k: None)
    state: dict = {}
    fail(state, job(1))
    assert "Not applied" in calls["tell"][0][2] and not state["signins"]
