"""Easy Apply bot (src/autoapply/run.py): when it runs and when it holds back."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.autoapply import run

IST = ZoneInfo("Asia/Kolkata")


@pytest.mark.parametrize("when,expected", [
    (datetime(2026, 11, 30, 9, 0, tzinfo=IST), True),     # Monday 09:00
    (datetime(2026, 11, 30, 22, 59, tzinfo=IST), True),   # late, so the day's 30 are reached (2026-12-18)
    (datetime(2026, 11, 30, 23, 0, tzinfo=IST), False),   # 23:00 is outside
    (datetime(2026, 11, 30, 8, 59, tzinfo=IST), False),
    (datetime(2026, 11, 28, 11, 0, tzinfo=IST), True),    # Saturday: every day, the operator's call
    (datetime(2026, 11, 29, 20, 0, tzinfo=IST), True),    # Sunday evening: 9-23
])
def test_working_hours(when, expected) -> None:
    assert run.in_window(when) is expected


def test_wsl_path() -> None:
    from src.autoapply.edge import wsl_path
    assert wsl_path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe") == \
        "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "STATE", tmp_path / "state.json")
    return tmp_path / "state.json"


def _cfg(monkeypatch, **over):
    keys = ("enabled", "dry_run", "search_term", "title_must_contain", "run_pipeline_first", "per_run",
            "max_per_day", "every_minutes", "days", "hours", "timezone", "max_match_age_hours")
    base = {k: getattr(run.settings.autoapply, k) for k in keys}
    base.update(over)

    class C(dict):
        __getattr__ = dict.__getitem__

    monkeypatch.setattr(run, "cfg", lambda: C(base))


def test_off_switch_and_window_hold_it_back(state_file, monkeypatch) -> None:
    _cfg(monkeypatch, enabled=False, dry_run=False)
    assert run.run_once() == {"ran": False, "why": "autoapply.enabled is false"}
    _cfg(monkeypatch, enabled=True, dry_run=False)
    monkeypatch.setattr(run, "in_window", lambda at=None: False)
    assert run.run_once()["why"] == "outside working hours"


def test_daily_cap(state_file, monkeypatch) -> None:
    _cfg(monkeypatch, enabled=True, dry_run=False, max_per_day=20)
    monkeypatch.setattr(run, "in_window", lambda at=None: True)
    day = run.now_local().strftime("%Y-%m-%d")
    run.save_state({"tried": {}, "days": {day: {"applied": 20}}})
    assert run.run_once()["why"] == "daily cap reached"


def test_linkedin_id() -> None:
    assert run.linkedin_id("linkedin-li-4495075579", "") == "4495075579"
    assert run.linkedin_id("x", "https://www.linkedin.com/jobs/view/4493891384/") == "4493891384"


def test_only_the_bot_asks_linkedin_for_easy_apply(monkeypatch) -> None:
    import types

    from src.scraper import jobspy_wrapper

    calls = []

    def fake_scrape_jobs(**kw):
        calls.append(kw)
        return None

    for group, ea in ((["linkedin"], True), (["naukri"], True), (["linkedin"], False)):
        jobspy_wrapper._scrape_with_retry(fake_scrape_jobs, site_group=group, search_term="data engineer",
                                          country="india", location="India", results_wanted=5, hours_old=1,
                                          fetch_description=False, proxies=None, max_retries=1,
                                          backoff_base_seconds=0, easy_apply=ea)
    assert [c.get("easy_apply") for c in calls] == [True, None, None]

    seen = {}
    monkeypatch.setattr(run.subprocess, "run", lambda args, **kw: seen.setdefault("args", args))
    run.run_pipeline()
    assert "--easy-apply" in seen["args"] and "--hours-old" in seen["args"]


def test_whole_number_years_round_up() -> None:
    """The operator's call: 1.5 years where only whole numbers are allowed is 2."""
    from src.autofill.matcher import _computed

    f = {"label": "How many years of work experience do you have? (Only Whole Numbers Allowed)", "type": "text"}
    from datetime import date

    ans, action = _computed("years_experience", f, {"years_experience": 1.5}, {}, date(2026, 11, 28))
    assert (ans.text, action) == ("2", "fill")


def test_failed_jobs_are_retried_three_times_within_a_day() -> None:
    now = datetime(2026, 11, 29, 14, 0, tzinfo=IST)
    tried = {
        "linkedin-li-1111111111": {"status": "skipped", "at": "2026-11-29T13:07:00+05:30", "attempts": 1, "role": "DE", "company": "A"},
        "linkedin-li-2222222222": {"status": "error", "at": "2026-11-29T13:07:00+05:30", "attempts": 3},       # used up
        "linkedin-li-3333333333": {"status": "error", "at": "2026-11-28T09:00:00+05:30", "attempts": 1},       # over a day
        "linkedin-li-4444444444": {"status": "applied", "at": "2026-11-29T13:07:00+05:30", "attempts": 1},
        "linkedin-li-5555555555": {"status": "not_easy_apply", "at": "2026-11-29T13:07:00+05:30"},
    }
    out = run.retry_failed(tried, now)
    assert [j["job_id"] for j in out] == ["linkedin-li-1111111111"]
    assert out[0]["url"] == "https://www.linkedin.com/jobs/view/1111111111/" and out[0]["company"] == "A"


def test_fresh_and_backlog_runs_take_turns(monkeypatch) -> None:
    """[fresh, backlog] every 30 min: the last-hour run every hour, the any-age run between."""
    _cfg(monkeypatch, schedule=["fresh", "backlog"], every_minutes=30)
    slot = 1800
    assert [run.mode_now(k * slot + 5) for k in range(4)] == ["fresh", "backlog", "fresh", "backlog"]
    _cfg(monkeypatch, schedule=["fresh"], every_minutes=30)
    assert {run.mode_now(k * slot + 5) for k in range(4)} == {"fresh"}


def test_the_backlog_search_has_no_time_limit() -> None:
    from src.autoapply.discover import search_url

    assert "f_TPR" not in search_url("data engineer", "India", None)
    assert "f_TPR=r3600" in search_url("data engineer", "India", 3600) and "f_AL=true" in search_url("x", None, None)


def test_a_pause_holds_every_run_until_it_ends(state_file, monkeypatch) -> None:
    _cfg(monkeypatch, enabled=True, dry_run=False, max_per_day=50)
    monkeypatch.setattr(run, "in_window", lambda at=None: True)
    monkeypatch.setattr(run, "notify", lambda text: None)
    later = run.now_local() + timedelta(hours=2)
    run.pause(run.load_state(), "LinkedIn answered 429 to the job search", later)
    assert run.run_once()["why"].startswith("paused (LinkedIn rate limit) until")


def test_linkedin_limit_messages_are_recognised() -> None:
    from src.autoapply.linkedin import _LIMIT

    for t in ["You reached today’s Easy Apply limit", "We limit Easy Apply submissions to help ensure",
              "Save this job and continue applying tomorrow."]:
        assert _LIMIT.search(t), t
    # A form's own wording never pauses the bot (SWITS, 30 Nov 2026).
    for t in ["There is no limit on salary negotiation", "If the upload fails, try again later",
              "Too many applications? Shortlisted candidates hear within a week"]:
        assert not _LIMIT.search(t), t


def test_a_refused_search_page_is_a_rate_limit() -> None:
    import pytest

    from src.autoapply.discover import RateLimited, _check

    for status in (429, 999, 503):
        with pytest.raises(RateLimited):
            _check(type("R", (), {"status": status})())
    _check(type("R", (), {"status": 200})())


def test_the_backlog_yields_at_the_next_hourly_slot(monkeypatch) -> None:
    _cfg(monkeypatch, schedule=["fresh", "backlog"], every_minutes=30)
    slot = 1800
    # In a backlog slot (odd), the next fresh start is the following slot boundary.
    assert run.next_fresh_start(1 * slot + 60) == 2 * slot
    # In a fresh slot, the next fresh start is two slots on (one hour).
    assert run.next_fresh_start(2 * slot + 60) == 4 * slot
    _cfg(monkeypatch, schedule=["backlog"], every_minutes=30)
    assert run.next_fresh_start(60) is None


def test_a_waiting_backlog_queue_resumes_instead_of_searching_again(state_file, monkeypatch) -> None:
    _cfg(monkeypatch, enabled=True, dry_run=False, max_per_day=50, run_pipeline_first=True, per_run=0,
         schedule=["fresh", "backlog"])
    monkeypatch.setattr(run, "in_window", lambda at=None: True)
    queue = [{"job_id": "linkedin-li-1111111111", "url": "u1", "role": "DE", "company": "A"},
             {"job_id": "linkedin-li-2222222222", "url": "u2", "role": "DE", "company": "B"}]
    run.save_state({"tried": {}, "backlog_queue": queue})
    seen = {}

    def stop(*a, **kw):  # the run gets as far as choosing its jobs
        seen["mode"] = kw.get("mode")
        raise SystemExit

    monkeypatch.setattr(run, "find_jobs", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("searched")))
    import src.autoapply.edge as edge

    monkeypatch.setattr(edge, "attached", lambda: (_ for _ in ()).throw(SystemExit))
    try:
        run.run_once(mode="backlog")
    except SystemExit:
        pass
    # it never searched; the queue is still there for the real resume
    assert run.load_state()["backlog_queue"] == queue


def test_linkedins_todays_limit_dialog_is_recognised() -> None:
    """The dialog LinkedIn showed on 29 Nov 2026 after ~33 Easy Apply submissions."""
    from src.autoapply.linkedin import _LIMIT

    text = ("You reached today’s Easy Apply limit Great effort applying today. We limit Easy Apply submissions to "
            "help ensure each application gets the right attention. Save this job and continue applying tomorrow.")
    assert _LIMIT.search(text)


def test_questions_are_not_read_as_errors() -> None:
    """VenPep, 30 Nov 2026: 'Please enter your notice period in days*' is a question."""
    import re

    from src.autoapply import linkedin

    src = __import__("inspect").getsource(linkedin._problems)
    pattern = re.search(r"if \(/(\^.*?\$)/i", src).group(1).replace("\\\\", "\\")
    rx = re.compile(pattern.replace("(?:", "(?:"), re.I)
    for q in ["Please enter your notice period in days*", "Please select your total years of professional experience:*",
              "Please enter your LinkedIn profile URL"]:
        assert not rx.search(q), q
    for e in ["This field is required", "Invalid input", "Please enter a valid answer", "Please select an option"]:
        assert rx.search(e), e


def test_offline_and_closed_browser_errors_are_not_the_jobs_fault() -> None:
    """2026-12-03: a one-hour outage used up all three tries of 24 matched jobs."""
    for detail in ('Page.goto: net::ERR_NAME_NOT_RESOLVED at https://www.linkedin.com/jobs/view/4497123811/',
                   "Page.goto: net::ERR_INTERNET_DISCONNECTED at https://www.linkedin.com/jobs/view/1/",
                   "Page.goto: Target page, context or browser has been closed",
                   "Page.query_selector: Target page, context or browser has been closed"):
        assert run.not_the_jobs_fault(detail), detail
    for detail in ("LinkedIn rejected every form of an answer", "no Easy Apply button", "", None):
        assert not run.not_the_jobs_fault(detail), detail


def _job(n: int, hours_ago: float, score: float = 0.8, now=None) -> dict:
    from datetime import timezone

    now = now or datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    return {"job_id": f"linkedin-li-{n}", "url": f"u{n}", "role": "DE", "company": "C", "score": score,
            "posted": (now - timedelta(hours=hours_ago)).isoformat()}


def test_the_fresh_queue_is_newest_first_and_drops_old_tried_and_waiting_jobs() -> None:
    """2026-12-18: 30 fresh applications a day, the newest posting first; none older than 6 hours."""
    from datetime import timezone

    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    queue = [_job(1, 3.0), _job(2, 7.0), _job(3, 0.5, score=0.7)]    # 2 is too old now
    new = [_job(4, 0.2), _job(5, 0.5, score=0.9), _job(1, 3.0), _job(6, 1.0)]
    out = run.merge_fresh_queue(queue, new, skip={"linkedin-li-6"}, now=now, hours=6)
    # newest first; the same minute: the better score first; no duplicate, none old, none tried
    assert [j["job_id"] for j in out] == ["linkedin-li-4", "linkedin-li-5", "linkedin-li-3", "linkedin-li-1"]


def test_a_queued_fresh_run_that_stops_for_the_next_search_searches_again_at_once(monkeypatch) -> None:
    from src.cli import autoapply as cli

    calls = []
    results = iter([{"ran": True, "mode": "fresh", "yielded": True},
                    {"ran": True, "mode": "fresh", "yielded": True},
                    {"ran": True, "mode": "fresh", "yielded": False}])
    monkeypatch.setattr(cli.runner, "run_once", lambda **kw: calls.append(kw) or next(results))
    monkeypatch.setattr(cli.runner, "load_state", lambda: {})
    monkeypatch.setattr(cli.rhythm, "enabled", lambda c: True)
    monkeypatch.setattr(cli, "_wait_seconds", lambda: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        cli._loop()
    assert len(calls) == 3   # two yields: two searches straight after, then the normal gap


def test_a_date_only_posting_counts_from_when_it_was_first_seen() -> None:
    from datetime import timezone

    day = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
    seen = datetime(2026, 12, 18, 7, 23, tzinfo=timezone.utc)
    assert run.posted_time(day, seen, seen + timedelta(minutes=2)) == seen     # LinkedIn: a date only
    exact = datetime(2026, 12, 18, 6, 50, tzinfo=timezone.utc)
    assert run.posted_time(exact, seen, seen) == exact                         # a real time is kept


def test_a_job_that_waits_for_an_answer_is_not_retried_until_it_has_one(monkeypatch) -> None:
    """2026-12-26: two jobs that failed first and then waited were tried on every run, 5-6 times a day."""
    from src.autoapply import questions

    monkeypatch.setattr(questions, "unanswered", lambda ids: [i for i in ids if i == "open"])
    waiting = {"held": {"job": {"job_id": "held"}, "questions": ["open"]},
               "failed-then-answered": {"job": {"job_id": "failed-then-answered"}, "questions": ["done"]},
               "answered": {"job": {"job_id": "answered"}, "questions": ["done"]},
               "sent": {"job": {"job_id": "sent"}, "questions": ["done"]}}
    tried = {"held": {"status": "skipped"}, "failed-then-answered": {"status": "error"}, "sent": {"status": "applied"}}
    ready, leave = run.answered_waiting(waiting, tried)
    assert [j["job_id"] for j in ready] == ["failed-then-answered", "answered"]
    assert leave == {"held", "failed-then-answered", "answered"}  # never twice in one run


def test_one_application_per_advert(monkeypatch) -> None:
    """One company's advert under new ids and titles was applied to eight times (#434)."""
    prints = {"a": ("acme", "1"), "b": ("acme", "1"), "c": ("beta", "1"), "d": ("acme", "2"), "e": ("acme", "3"), "old": ("acme", "2")}
    monkeypatch.setattr(run, "advert_prints", lambda ids: {i: prints[i] for i in ids if i in prints})
    jobs = [{"job_id": j} for j in ("a", "b", "c", "d", "e", "no-text")]
    now = run.now_local()
    tried = {"old": {"status": "applied", "at": (now - timedelta(days=3)).isoformat()},
             "e2": {"status": "applied"}}  # one record holds no time
    assert [j["job_id"] for j in run.without_repeats(jobs, tried)] == ["a", "c", "e", "no-text"]
    tried["old"]["at"] = (now - timedelta(days=40)).isoformat()
    assert "d" in [j["job_id"] for j in run.without_repeats(jobs, tried)]

    def broken(ids):
        raise OSError("no database")
    monkeypatch.setattr(run, "advert_prints", broken)
    assert run.without_repeats(jobs, tried) == jobs


def test_a_job_another_run_matched_is_taken_when_a_fresh_search_shows_it(monkeypatch, tmp_path) -> None:
    import json

    asked = {}

    def fake(tried, since=None, ids=None):
        asked["ids"] = ids
        return [{"job_id": "linkedin-li-2", "posted": "2026-01-01T00:00:00+00:00"}]
    monkeypatch.setattr(run, "candidates", fake)
    found = tmp_path / "found.json"
    found.write_text(json.dumps([{"id": "li-1"}, {"id": "li-2"}]))
    jobs = run.matched_before({}, found, {"linkedin-li-1"})
    assert asked["ids"] == {"linkedin-li-2"} and [j["job_id"] for j in jobs] == ["linkedin-li-2"]
    assert jobs[0]["posted"] > "2026-12"  # not dropped from the queue for its first date
    asked.clear()
    assert run.matched_before({}, found, {"linkedin-li-1", "linkedin-li-2"}) == [] and not asked
