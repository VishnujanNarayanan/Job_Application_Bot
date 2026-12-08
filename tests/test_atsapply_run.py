"""The ATS runner's bookkeeping (#290): what it retries, what it records, what it tells."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.atsapply import run as runner
from src.autoapply import edge
from src.autoapply.linkedin import Outcome

JOB = {"job_id": "greenhouse-acme-1", "site": "ats:greenhouse", "url": "https://acme.com/careers?gh_jid=1",
       "apply_url": "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=1", "role": "Data Engineer",
       "company": "Acme"}


@pytest.fixture
def sent(monkeypatch, tmp_path):
    out: list[tuple[str, str]] = []
    import src.autoapply.run as li

    monkeypatch.setattr(runner, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(li, "notify", lambda t: out.append(("text", t)))
    monkeypatch.setattr(li, "notify_photo", lambda t, p: out.append(("photo", t)))
    monkeypatch.setattr(li, "notify_review", lambda t, s, r, j: out.append(("review", t)))
    monkeypatch.setattr(li, "mark_applied", lambda j: out.append(("marked", j)))
    return out


def test_retry_only_job_failures_within_a_day_and_three_tries() -> None:
    now = datetime.now().astimezone()
    tried = {
        "a": {"status": "error", "attempts": 1, "at": (now - timedelta(hours=2)).isoformat()},
        "b": {"status": "skipped", "attempts": 3, "at": now.isoformat()},             # used up
        "c": {"status": "error", "attempts": 1, "at": (now - timedelta(hours=30)).isoformat()},  # too old
        "d": {"status": "closed", "attempts": 1, "at": now.isoformat()},              # final
        "e": {"status": "captcha", "attempts": 1, "at": now.isoformat()},             # a person's job
    }
    assert runner.retry_failed(tried, now) == ["a"]


def test_applied_is_marked_counted_and_reported(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("applied", "ok", review=["x.png"], review_text="Name: Test"), dry=False)
    assert ("marked", JOB["job_id"]) in sent
    kind, text = next(s for s in sent if s[0] == "review")
    assert text.startswith("✅ Applied (Greenhouse): Acme — Data Engineer")
    assert state["tried"][JOB["job_id"]]["status"] == "applied"
    assert list(state["days"].values())[0]["applied"] == 1


def test_dry_runs_keep_their_own_list(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("dry_run", "filled"), dry=True)
    assert JOB["job_id"] in state["dry_tried"] and "tried" not in state
    assert not any(s[0] == "marked" for s in sent)


def test_a_closed_job_is_recorded_quietly(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("closed", "gone"), dry=False)
    assert state["tried"][JOB["job_id"]]["status"] == "closed"
    assert sent == []


def test_a_waiting_job_is_asked_and_not_tried(sent, monkeypatch) -> None:
    import src.autoapply.questions as q

    monkeypatch.setattr(q, "ask", lambda asks, job: ["q1"])
    state: dict = {}
    runner.report(state, JOB, Outcome("waiting", "1 question", questions=["Notice period?"],
                                      asks=[{"question": "Notice period?"}]), dry=False)
    assert state["waiting"][JOB["job_id"]]["questions"] == ["q1"]
    assert "tried" not in state
    assert sent[0][1].startswith("⏳ Not applied yet (Greenhouse)")


def test_failures_say_how_many_tries_are_left(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("error", "no Submit button found"), dry=False)
    assert "Tried 1 of 3; it will try again." in sent[-1][1]


def test_the_ats_edge_is_its_own(monkeypatch) -> None:
    """Its profile and ports, never the LinkedIn Edge's; LinkedIn's settings are untouched."""
    monkeypatch.setattr(edge, "_OVERRIDE", None)
    monkeypatch.setattr(edge, "HOME", edge.HOME)
    linkedin_port = int(edge._cfg().cdp_port)
    runner.use_ats_edge()
    assert int(edge._cfg().cdp_port) == int(runner.cfg().cdp_port) != linkedin_port
    assert edge._cfg().edge_profile != runner.settings.autoapply.edge_profile
    assert int(edge._cfg().cdp_relay_port) != int(runner.settings.autoapply.cdp_relay_port)
    assert edge.HOME == "about:blank"
