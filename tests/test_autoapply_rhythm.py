"""The Easy Apply bot's daily rhythm (#252): no two days alike, nothing missed."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.autoapply import rhythm, run

IST = ZoneInfo("Asia/Kolkata")


class C(dict):
    __getattr__ = dict.__getitem__


RHYTHM = {"enabled": True, "start": ["09:00", "10:30"], "end": ["16:30", "18:00"], "lunch": ["12:30", "14:00"],
          "lunch_minutes": [40, 75], "extra_breaks": [1, 2], "extra_break_minutes": [25, 45],
          "daily_cap": [22, 30], "light_day_chance": 0.1, "day_off_chance": 0.0, "gap_minutes": [20, 45],
          "fresh_every_minutes": [50, 70], "fresh_margin_minutes": 10, "first_fresh_window_minutes": 240,
          "max_fresh_window_minutes": 240, "pause_between_seconds": [60, 300], "score_band": 0.05}


def cfg(**over) -> C:
    return C({"max_per_day": 30, "posted_within_minutes": 60, "rhythm": {**RHYTHM, **over}})


def _m(hm: str) -> int:
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def test_no_two_days_alike_and_every_plan_keeps_to_its_spans() -> None:
    plans = [rhythm.make_plan(date(2026, 12, 1) + timedelta(days=d), cfg(), random.Random(d)) for d in range(14)]
    assert len({(p["start"], p["end"]) for p in plans}) == 14            # different hours every day
    assert len({p["cap"] for p in plans}) > 3                            # different volumes
    for p in plans:
        assert _m("09:00") <= _m(p["start"]) <= _m("10:30") and _m("16:30") <= _m(p["end"]) <= _m("18:00")
        assert 1 <= p["cap"] <= 30                                       # never above max_per_day
        spans = [(_m(a), _m(b)) for a, b in p["breaks"]]
        assert 2 <= len(spans) <= 3 and spans == sorted(spans)
        assert all(b1 < a2 for (_, b1), (a2, _) in zip(spans, spans[1:]))   # breaks don't overlap
        assert any(40 <= b - a <= 75 and _m("12:30") <= a <= _m("14:00") for a, b in spans)  # a lunch


def test_a_light_day_and_a_day_off() -> None:
    light = rhythm.make_plan(date(2026, 12, 1), cfg(light_day_chance=1.0), random.Random(1))
    assert light["kind"] == "light" and light["cap"] <= 18
    off = rhythm.make_plan(date(2026, 12, 1), cfg(day_off_chance=1.0), random.Random(1))
    assert off["kind"] == "off" and not rhythm.allowed(off, datetime(2026, 12, 1, 11, 0, tzinfo=IST))[0]


def test_runs_wait_for_the_start_stop_at_the_end_and_take_breaks() -> None:
    plan = {"kind": "normal", "start": "09:40", "end": "17:10", "breaks": [["13:00", "13:50"]], "cap": 25}
    at = lambda h, m: datetime(2026, 12, 1, h, m, tzinfo=IST)  # noqa: E731
    assert rhythm.allowed(plan, at(9, 30)) == (False, "before today's start (09:40)")
    assert rhythm.allowed(plan, at(10, 0)) == (True, "")
    assert rhythm.allowed(plan, at(13, 20)) == (False, "on a break until 13:50")
    assert rhythm.allowed(plan, at(13, 50))[0]
    assert rhythm.allowed(plan, at(17, 10)) == (False, "after today's end (17:10)")


def test_the_plan_is_drawn_once_a_day_and_kept() -> None:
    state: dict = {}
    now = datetime(2026, 12, 1, 9, 0, tzinfo=IST)
    first = rhythm.todays_plan(state, now, cfg())
    assert rhythm.todays_plan(state, now + timedelta(hours=3), cfg()) == first   # a restart keeps it
    assert rhythm.todays_plan(state, now + timedelta(days=1), cfg())["day"] == "2026-12-02"


def test_the_fresh_search_looks_back_to_the_last_one_so_a_break_misses_nothing() -> None:
    c, now = cfg(), datetime(2026, 12, 1, 14, 0, tzinfo=IST)
    assert rhythm.fresh_due({}, now, c)                                           # none yet today
    assert rhythm.fresh_window_seconds({}, now, c) == 240 * 60                    # the day's first looks far back
    state: dict = {}
    rhythm.fresh_started(state, now - timedelta(minutes=95), c, random.Random(1))  # before a lunch break
    assert 50 <= state["fresh_every"] <= 70 and rhythm.fresh_due(state, now, c)
    assert rhythm.fresh_window_seconds(state, now, c) == (95 + 10) * 60           # back to it, plus a margin
    rhythm.fresh_started(state, now - timedelta(minutes=20), c, random.Random(1))
    assert not rhythm.fresh_due(state, now, c)
    assert rhythm.fresh_window_seconds(state, now, c) == 60 * 60                  # never under the minimum
    assert rhythm.next_fresh_at(state, c) == pytest.approx(
        (now - timedelta(minutes=20) + timedelta(minutes=state["fresh_every"])).timestamp())


def test_close_scores_in_random_order_but_better_bands_first() -> None:
    jobs = [{"job_id": str(i), "score": s} for i, s in enumerate([0.91, 0.92, 0.93, 0.94, 0.71, 0.72])]
    orders = {tuple(j["job_id"] for j in rhythm.shuffle_close_scores(jobs, cfg(), random.Random(k)))
              for k in range(20)}
    assert len(orders) > 1                                         # not the same order every time
    for o in orders:
        assert set(o[:4]) == {"0", "1", "2", "3"} and set(o[4:]) == {"4", "5"}


def test_gaps_and_pauses_are_never_a_grid() -> None:
    rng = random.Random(7)
    gaps = [rhythm.next_gap_seconds(cfg(), rng) for _ in range(50)]
    assert all(20 * 60 <= g <= 45 * 60 for g in gaps) and len({round(g) % 1800 for g in gaps}) > 40
    pauses = [rhythm.pause_between_seconds(cfg(), rng) for _ in range(50)]
    assert all(60 <= p <= 300 for p in pauses)


# ---------------------------------------------------------------------------
# run_once keeps to the plan
# ---------------------------------------------------------------------------

@pytest.fixture
def state_file(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "STATE", tmp_path / "state.json")
    return tmp_path / "state.json"


def _run_cfg(monkeypatch, **over):
    keys = ("enabled", "dry_run", "search_term", "title_must_contain", "run_pipeline_first", "per_run",
            "max_per_day", "every_minutes", "days", "hours", "timezone", "max_match_age_hours")
    base = {k: getattr(run.settings.autoapply, k) for k in keys}
    base.update({"rhythm": dict(RHYTHM), "schedule": ["fresh", "backlog"]}, **over)
    monkeypatch.setattr(run, "cfg", lambda: C(base))


def test_a_run_on_a_break_does_nothing(state_file, monkeypatch) -> None:
    _run_cfg(monkeypatch, enabled=True, dry_run=False)
    monkeypatch.setattr(run, "in_window", lambda at=None: True)
    now = datetime(2026, 12, 7, 14, 0, tzinfo=IST)  # the day's last minute is after its end
    monkeypatch.setattr(run, "now_local", lambda: now)
    day = now.strftime("%Y-%m-%d")
    m = now.hour * 60 + now.minute
    a, b = max(m - 5, 0), min(m + 30, 23 * 60 + 59)   # a break around now, at any hour the test runs
    brk = [f"{a // 60:02d}:{a % 60:02d}", f"{b // 60:02d}:{b % 60:02d}"]
    run.save_state({"tried": {}, "plans": {day: {"day": day, "kind": "normal", "start": "00:00", "end": "23:59",
                                                 "breaks": [brk], "cap": 25}}})
    assert run.run_once()["why"] == f"on a break until {brk[1]}"


def test_the_days_cap_comes_from_the_plan(state_file, monkeypatch) -> None:
    _run_cfg(monkeypatch, enabled=True, dry_run=False, max_per_day=30)
    monkeypatch.setattr(run, "in_window", lambda at=None: True)
    monkeypatch.setattr(run, "now_local", lambda: datetime(2026, 12, 7, 14, 0, tzinfo=IST))
    day = run.now_local().strftime("%Y-%m-%d")
    run.save_state({"tried": {}, "days": {day: {"applied": 23}},
                    "plans": {day: {"day": day, "kind": "normal", "start": "00:00", "end": "23:59",
                                    "breaks": [], "cap": 23}}})
    assert run.run_once()["why"] == "daily cap reached"           # 23 of today's 23, under max_per_day 30


# --- waking when a break or the day's start ends (2026-12-07) ---

PLAN = {"day": "2026-12-07", "kind": "light", "start": "09:47", "end": "17:08",
        "breaks": [["11:14", "11:49"], ["13:55", "15:10"]], "cap": 13}


def at(hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return datetime(2026, 12, 7, h, m, tzinfo=IST)


def test_seconds_until_allowed_on_a_break_is_until_its_end():
    assert rhythm.seconds_until_allowed(PLAN, at("15:00")) == 10 * 60


def test_seconds_until_allowed_before_the_start():
    assert rhythm.seconds_until_allowed(PLAN, at("09:30")) == 17 * 60


def test_seconds_until_allowed_none_while_open_after_end_or_on_a_day_off():
    assert rhythm.seconds_until_allowed(PLAN, at("12:00")) is None
    assert rhythm.seconds_until_allowed(PLAN, at("17:30")) is None
    assert rhythm.seconds_until_allowed({**PLAN, "kind": "off"}, at("10:00")) is None


def test_loop_wakes_a_few_minutes_after_the_break_not_a_full_gap(monkeypatch):
    from src.cli import autoapply as cli
    monkeypatch.setattr(cli.runner, "cfg", lambda: cfg())
    monkeypatch.setattr(cli.runner, "load_state", lambda: {"plans": {"2026-12-07": PLAN}})
    for seed in range(20):
        wait = cli._wait_seconds(at("15:00"), random.Random(seed))
        assert 11 * 60 <= wait <= 15 * 60  # 10 min to 15:10, then 1-5 random minutes
    # Open now: the ordinary 20-45 min gap.
    assert 20 * 60 <= cli._wait_seconds(at("12:00"), random.Random(1)) <= 45 * 60


def test_status_survives_old_records_without_a_time(monkeypatch, capsys):
    from src.cli import autoapply as cli
    monkeypatch.setattr(cli.runner, "cfg", lambda: C({**cfg(), "enabled": True, "dry_run": False}))
    monkeypatch.setattr(cli.runner, "load_state", lambda: {
        "plans": {"2026-12-07": PLAN},
        "tried": {"a": {"status": "applied", "company": "X", "role": "R"},
                  "b": {"status": "skipped", "at": "2026-12-07T10:00:00", "company": "Y", "role": "S"}}})
    monkeypatch.setattr(cli.runner, "now_local", lambda: at("15:00"))
    monkeypatch.setattr(cli.runner, "applied_today", lambda s, d: 0)
    monkeypatch.setattr(cli.runner, "in_window", lambda: True)
    monkeypatch.setattr(cli.edge, "is_running", lambda: False)
    assert cli._status() == 0
    out = capsys.readouterr().out
    assert "Y" in out and "X" in out


def test_the_other_target_roles_take_turns_and_each_looks_back_to_its_own_last_search() -> None:
    """Only "data engineer" was searched, and other kinds of job filled the day (#434)."""
    c = {"fresh_terms": ["devops engineer", "cloud engineer"], "fresh_terms_max_window_minutes": 960, "fresh_margin_minutes": 10}
    now, state = datetime(2026, 12, 1, 10, 0, tzinfo=IST), {}
    assert rhythm.next_term(state, now, c) == ("devops engineer", 240 * 60)
    rhythm.term_searched(state, "devops engineer", now)
    assert rhythm.next_term(state, now + timedelta(hours=1), c)[0] == "cloud engineer"
    rhythm.term_searched(state, "cloud engineer", now + timedelta(hours=1))
    assert rhythm.next_term(state, now + timedelta(hours=2), c) == ("devops engineer", (120 + 10) * 60)
    assert rhythm.next_term(state, now + timedelta(days=3), c) == ("devops engineer", 960 * 60)
    assert rhythm.next_term(state, now, {}) is None
