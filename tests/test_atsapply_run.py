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
    # An outcome edits the match message (#323): (kind, fallback message, status line).
    monkeypatch.setattr(li, "tell", lambda job_id, status, fallback, **kw: out.append(("tell", fallback, status, kw)))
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
    _, text, status, kw = next(s for s in sent if s[0] == "tell")
    assert text.startswith("✅ Applied (Greenhouse): Acme — Data Engineer")
    assert status.startswith("✅ Applied by Job Bot (Greenhouse), ")
    assert kw["shots"] == ["x.png"] and kw["review_text"] == "Name: Test"
    assert state["tried"][JOB["job_id"]]["status"] == "applied"
    assert list(state["days"].values())[0]["applied"] == 1


def test_the_match_message_counts_todays_applications_in_all_and_on_this_site(sent) -> None:
    """The edited message had lost the day's count (operator, 2026-12-25)."""
    today, old = datetime.now().astimezone(), datetime.now().astimezone() - timedelta(days=2)
    done = lambda site, at, status="applied": {"status": status, "site": site, "last": at.isoformat(), "attempts": 1}  # noqa: E731
    state = {"days": {f"{today:%Y-%m-%d}": {"applied": 3}},
             "tried": {"g1": done(JOB["site"], today), "w1": done("ats:workday", today), "w2": done("ats:workday", today),
                       "g2": done(JOB["site"], old), "g3": done(JOB["site"], today, "skipped")}}
    runner.report(state, JOB, Outcome("applied", "ok"), dry=False)
    _, text, status, _ = next(s for s in sent if s[0] == "tell")
    assert status.splitlines()[1] == "Applied today: 4 on all ATSs, 2 on Greenhouse"
    assert "Applied today: 4 on all ATSs, 2 on Greenhouse" in text


def test_a_practice_run_that_stops_tells_and_asks_nobody(sent, monkeypatch) -> None:
    """Its questions went to Telegram and its jobs into the waiting list (2026-12-25)."""
    from src.autoapply import questions
    monkeypatch.setattr(questions, "ask", lambda *a, **k: pytest.fail("a practice run asked the operator"))
    for status in ("waiting", "login", "error"):
        state: dict = {}
        out = Outcome(status, "stopped", questions=["Which team?"], asks=[{"question": "Which team?", "options": ["A", "B"]}])
        runner.report(state, JOB, out, dry=True)
        assert sent == [] and "waiting" not in state and "tried" not in state
        assert state["dry_tried"][JOB["job_id"]]["asks"][0]["question"] == "Which team?"


def test_dry_runs_keep_their_own_list(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("dry_run", "filled"), dry=True)
    assert JOB["job_id"] in state["dry_tried"] and "tried" not in state
    assert not any(s[0] == "marked" for s in sent)


def test_a_closed_job_is_recorded_quietly(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("closed", "gone"), dry=False)
    assert state["tried"][JOB["job_id"]]["status"] == "closed"
    assert sent == [("tell", None, "🚫 Closed: Greenhouse says the job is no longer open", {})]  # no new message


def test_a_waiting_job_is_asked_and_not_tried(sent, monkeypatch) -> None:
    import src.autoapply.questions as q

    monkeypatch.setattr(q, "ask", lambda asks, job: ["q1"])
    monkeypatch.setattr(q, "unanswered", lambda ids: list(ids))  # nothing could answer it
    state: dict = {}
    runner.report(state, JOB, Outcome("waiting", "1 question", questions=["Notice period?"],
                                      asks=[{"question": "Notice period?"}]), dry=False)
    assert state["waiting"][JOB["job_id"]]["questions"] == ["q1"]
    assert "tried" not in state
    assert sent[0][1].startswith("⚠️ Not applied yet (Greenhouse)")
    assert sent[0][2] == "❓ Job Bot (Greenhouse) is waiting on your answer on the questions bot:\n• Notice period?"


def test_a_job_whose_questions_were_answered_on_the_spot_sends_no_alert(sent, monkeypatch) -> None:
    import src.autoapply.questions as q

    monkeypatch.setattr(q, "ask", lambda asks, job: ["q1"])
    monkeypatch.setattr(q, "unanswered", lambda ids: [])  # the AI answered it
    state: dict = {}
    runner.report(state, JOB, Outcome("waiting", "1 question", questions=["Notice period?"],
                                      asks=[{"question": "Notice period?"}]), dry=False)
    assert state["waiting"][JOB["job_id"]]["questions"] == ["q1"]  # picked up as ready on the next pass
    assert sent == []


def test_failures_say_how_many_tries_are_left(sent) -> None:
    state: dict = {}
    runner.report(state, JOB, Outcome("error", "no Submit button found"), dry=False)
    assert "Tried 1 of 3; it will try again." in sent[-1][1]
    assert sent[-1][2] == "⏳ Job Bot (Greenhouse) will try again (tried 1 of 3): no Submit button found"
    for _ in range(2):
        runner.report(state, JOB, Outcome("error", "no Submit button found"), dry=False)
    assert sent[-1][2] == "✋ Apply by hand: Job Bot (Greenhouse) couldn't: no Submit button found"


def test_each_ats_has_its_own_edge(monkeypatch) -> None:
    """One Edge per ATS (#290): its own profile and ports, never LinkedIn's or another site's
    (two Playwright connections to one Edge froze its pages). LinkedIn's settings are untouched."""
    monkeypatch.setattr(edge, "_OVERRIDE", None)
    monkeypatch.setattr(edge, "HOME", edge.HOME)
    li = runner.settings.autoapply
    seen_ports, seen_profiles = {int(li.cdp_port), int(li.cdp_relay_port)}, {li.edge_profile}
    for kind in runner.LABELS:
        runner.use_ats_edge(kind)
        c = edge._cfg()
        ports = {int(c.cdp_port), int(c.cdp_relay_port)}
        assert not ports & seen_ports, kind
        assert c.edge_profile not in seen_profiles and c.edge_profile.endswith("-" + kind)
        # Edge.restart() stops the processes whose command line holds the profile's name:
        # no site's name may hold another's.
        assert not any(c.edge_profile.rsplit("\\", 1)[-1] in p for p in seen_profiles)
        seen_ports |= ports
        seen_profiles.add(c.edge_profile)
    assert int(edge._cfg().cdp_port) != int(li.cdp_port) and edge.HOME == "about:blank"
    assert int(runner.site_conf("greenhouse").cdp_port) == int(runner.cfg().cdp_port)   # first site keeps the base ports


def test_a_site_worker_takes_only_its_own_jobs_one_at_a_time(sent, monkeypatch) -> None:
    """A Lever worker never opens a Greenhouse job; its jobs go one after another, picked
    afresh each time, and each record is kept in the shared state."""
    import threading
    from contextlib import contextmanager

    import src.atsapply.apply as ats_apply
    import src.autoapply.run as li

    jobs = [dict(JOB, job_id=f"greenhouse-acme-{i}") for i in (1, 2)] + \
           [dict(JOB, job_id=f"lever-acme-{i}", site="ats:lever") for i in (1, 2)]
    opened: list[str] = []

    class Tab:
        def on(self, *_a) -> None:
            pass

        def goto(self, *_a, **_k) -> None:
            pass

    class Context:
        pages: list = []

        def on(self, *_a) -> None:
            pass

    @contextmanager
    def attached():
        yield Context()

    def apply(page, job, *, dry_run, log):
        opened.append(job["job_id"])
        return Outcome("applied", "ok")

    def ready(ids):
        out = {}
        for i in ids:
            out[i] = threading.Event()
            out[i].set()
        return out

    monkeypatch.setattr(edge, "_OVERRIDE", None)
    monkeypatch.setattr(edge, "HOME", edge.HOME)
    monkeypatch.setattr(edge, "attached", attached)
    monkeypatch.setattr(edge, "healthy", lambda context: True)
    monkeypatch.setattr(edge, "new_tab", lambda context: Tab())
    monkeypatch.setattr(edge, "minimize", lambda page: None)
    monkeypatch.setattr(ats_apply, "apply", apply)
    monkeypatch.setattr(li, "prefetch_resumes", ready)
    monkeypatch.setattr(runner, "candidates", lambda tried, waiting, now=None:
                        [j for j in jobs if j["job_id"] not in tried and j["job_id"] not in waiting])

    done = runner.run_site("lever", dry=False)
    assert opened == ["lever-acme-1", "lever-acme-2"]
    assert [d["status"] for d in done] == ["applied", "applied"]
    assert int(edge._cfg().cdp_port) == int(runner.site_conf("lever").cdp_port)   # Lever's own Edge
    assert set(runner.load_state()["tried"]) == {"lever-acme-1", "lever-acme-2"}


def test_a_us_clearance_job_is_recognised_and_plain_us_work_rights_are_not() -> None:
    """#290: a role needing a US clearance is skipped; ordinary work-rights questions are asked."""
    from src.atsapply.apply import US_CLEARANCE

    assert US_CLEARANCE.search("Applicants may be subject to a U.S. Government security investigation")
    assert US_CLEARANCE.search("Do you have a Department of Defense (DOD) Recognized Security Clearance?")
    assert US_CLEARANCE.search("Must be a U.S. citizen with an active Secret clearance")
    assert not US_CLEARANCE.search("Are you legally authorized to work in the United States?")
    assert not US_CLEARANCE.search("Will you require visa sponsorship?")


def test_a_failed_job_waiting_on_an_answer_is_not_retried(monkeypatch) -> None:
    """ashby-silver (#290): failed once, then waiting on a question, it was retried every pass
    all night, asked again each time, and its site's other jobs never got a turn."""
    from src.autoapply import questions

    now = datetime.now().astimezone()
    tried = {"a": {"status": "error", "attempts": 1, "at": (now - timedelta(hours=2)).isoformat()},
             "b": {"status": "error", "attempts": 1, "at": (now - timedelta(hours=2)).isoformat()}}
    state = {"tried": tried, "waiting": {"a": {"job": {"job_id": "a"}, "questions": ["q1"]},
                                         "b": {"job": {"job_id": "b"}, "questions": ["q2"]}}}
    monkeypatch.setattr(questions, "unanswered", lambda ids: [i for i in ids if i == "q1"])
    monkeypatch.setattr(runner, "one_job", lambda i: {"job_id": i})
    monkeypatch.setattr(runner, "candidates", lambda tried, waiting: [])
    assert [j["job_id"] for j in runner.queue(state, dry=False)] == ["b"]  # a waits; b's answer is in


@pytest.mark.parametrize("text", [
    "This job ad has expired Find more job offers at https://jobs.smartrecruiters.com",  # SmartRecruiters, 2026-12-14
    "This position has been filled", "The job has expired", "This posting is closed",
])
def test_a_closed_job_page_is_read_as_closed(text: str) -> None:
    from src.atsapply import sites
    assert sites.CLOSED.search(text)


def test_an_open_form_is_not_closed() -> None:
    from src.atsapply import sites
    assert not sites.CLOSED.search("Apply for this job. Upload your resume. Job advert: Data Engineer")


def test_an_empty_queue_opens_no_edge(monkeypatch) -> None:
    # Idle sites kept an Edge each open all day (operator, 2026-12-16: the laptop heated up).
    from src.atsapply import run as runner
    from src.autoapply import edge

    opened = []
    monkeypatch.setattr(edge, "attached", lambda: opened.append(1))
    assert runner._work(lambda: [], dry=True) == []
    assert opened == []


def test_a_refusal_naming_a_new_required_field_is_not_a_used_try(sent) -> None:
    state: dict = {}
    for n in range(3):
        runner.report(state, JOB, Outcome("skipped", "the site refused the form",
                                          questions=[f"Now required: Question {n}?"]), dry=False)
    rec = state["tried"][JOB["job_id"]]
    assert rec["attempts"] == 0 and rec["refusals"] == 3
    assert "it will try again with it" in sent[-1][1]
    assert sent[-1][2].startswith("⏳ Job Bot (Greenhouse) will try again: the site named a required field")
    # the same field refused again: no progress, a try is used
    runner.report(state, JOB, Outcome("skipped", "the site refused the form", questions=["Now required: Question 2?"]), dry=False)
    assert state["tried"][JOB["job_id"]]["attempts"] == 1


def test_refusals_stop_counting_as_progress_after_the_ceiling(sent) -> None:
    state: dict = {}
    for n in range(runner.MAX_REFUSALS + 2):
        runner.report(state, JOB, Outcome("skipped", "the site refused the form",
                                          questions=[f"Now required: Q{n}?"]), dry=False)
    rec = state["tried"][JOB["job_id"]]
    assert rec["refusals"] == runner.MAX_REFUSALS and rec["attempts"] == 2


DOWN = "the site is down (Workday service interruption); try later"


def _wd(n: str) -> dict:
    return dict(JOB, job_id=f"workday-{n}", site="ats:workday")


@pytest.fixture(autouse=True)
def _made_up_companies_are_tested_ones(monkeypatch) -> None:
    monkeypatch.setattr(runner.sites, "untested_workday", lambda *a: False)


def test_a_job_whose_page_reads_as_down_gives_way_to_the_others(sent, monkeypatch) -> None:
    monkeypatch.setattr(runner, "candidates", lambda tried, waiting: [j for j in (_wd("a"), _wd("b")) if j["job_id"] not in tried])
    state: dict = {}
    assert not runner.note_down(state, _wd("a"))
    assert [j["job_id"] for j in runner.queue(state, dry=False)] == ["workday-b", "workday-a"]


def test_a_page_down_while_the_site_works_is_a_used_try(sent) -> None:
    state: dict = {}
    assert [runner.note_down(state, _wd("a")) for _ in range(3)] == [False] * 3   # nothing else tried: an outage?
    runner.note_up(state, _wd("b"))                                               # no: b's page opened
    assert runner.note_down(state, _wd("a"))
    runner.note_up(state, _wd("a"))
    assert "workday-a" not in state["down"]


def test_a_long_outage_uses_no_try_until_half_a_day(sent) -> None:
    state: dict = {}
    now = datetime.now().astimezone()
    assert not any(runner.note_down(state, _wd("a"), now=now + timedelta(minutes=5 * i)) for i in range(100))
    assert runner.note_down(state, _wd("a"), now=now + timedelta(hours=13))


def test_the_worker_counts_a_page_that_is_always_down(sent, monkeypatch) -> None:
    """The whole way round: b is applied to, and a ends after its tries instead of blocking the site."""
    from contextlib import contextmanager
    from types import SimpleNamespace as N

    import src.atsapply.apply as ap
    import src.autoapply.run as li

    page = N(on=lambda *a: None, goto=lambda *a, **k: None)

    @contextmanager
    def attached():
        yield N(add_init_script=lambda s: None, on=lambda *a: None, pages=[])

    monkeypatch.setattr(edge, "attached", attached)
    for name, fake in (("healthy", lambda c: True), ("new_tab", lambda c: page), ("minimize", lambda p: None), ("use", lambda *a: None)):
        monkeypatch.setattr(edge, name, fake)
    monkeypatch.setattr(li, "prefetch_resumes", lambda ids: {i: N(wait=lambda timeout: True) for i in ids})
    monkeypatch.setattr(runner, "candidates", lambda tried, waiting: [j for j in (_wd("a"), _wd("b")) if j["job_id"] not in tried])
    monkeypatch.setattr(runner, "one_job", lambda i: _wd(i[-1]))
    seen: list[str] = []

    def apply(page, job, *, dry_run, log):
        seen.append(job["job_id"][-1])
        return Outcome("error", DOWN) if job["job_id"] == "workday-a" else Outcome("applied", "ok")

    monkeypatch.setattr(ap, "apply", apply)
    for _ in range(12):
        runner.run_site("workday", dry=False)
    tried = runner.load_state()["tried"]
    assert tried["workday-b"]["status"] == "applied" and tried["workday-a"]["attempts"] == runner.MAX_ATTEMPTS
    assert seen[:2] == ["a", "b"] and len(seen) < 10


def test_a_bot_check_question_is_named_on_the_message(sent) -> None:
    runner.report({}, JOB, Outcome("captcha", "asks who applies", questions=["Did you use AI for this application?"]), dry=False)
    assert sent[-1][2] == ("✋ Apply by hand: Job Bot (Greenhouse) was stopped by a bot-check question:\n"
                           "• Did you use AI for this application?")
    assert "Stopped by a bot-check question" in sent[-1][1]
    runner.report({}, JOB, Outcome("captcha", "the site shows a CAPTCHA"), dry=False)
    assert sent[-1][2] == "✋ Apply by hand: Greenhouse showed a CAPTCHA"
