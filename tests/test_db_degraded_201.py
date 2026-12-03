"""Degraded mode, the outbox replay and the runner's one alert (#201).

Unit tests use fakes. The end-to-end test runs against two throwaway Postgres
databases (SNAPSHOT_TEST_SOURCE_URL plays Neon, SNAPSHOT_TEST_TARGET_URL the
mirror; both migrated to head) and is skipped without them. Nothing here
touches Neon, S3 or Telegram.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from src.state import db_health, outbox
from src.state.db import Router

NEON = "postgresql://u:p@ep-x-pooler.c-2.aws.neon.tech/neondb"


class _Log:
    def __init__(self):
        self.events = []

    def __getattr__(self, level):
        return lambda event, **kw: self.events.append((level, event, kw))


class _Clock:
    t = 0.0

    def __call__(self):
        return self.t


def _router(*, up=True, budget=True, pending=0, env=None, cfg=None, fallback_ok=True):
    state = SimpleNamespace(up=up, budget=budget, pending=pending, made=0)

    def probe():
        if not state.up:
            raise RuntimeError("connection refused\nmore")

    def make():
        state.made += 1
        if not fallback_ok:
            raise RuntimeError("the mirror is not seeded")
        return "MIRROR"

    clock = _Clock()
    r = Router("NEON", cfg=cfg or {"enabled": True, "recheck_seconds": 300, "budget_recheck_seconds": 1800},
               env=env if env is not None else {"DATABASE_URL": NEON, "MIRROR_DATABASE_URL": "postgresql://l/m"},
               probe=probe, budget_ok=lambda: state.budget, make_fallback=make,
               pending=lambda eng: state.pending, clock=clock, log=_Log())
    return r, state, clock


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("env,cfg", [
    ({"DATABASE_URL": "postgresql://ci:ci@localhost:1/ci", "MIRROR_DATABASE_URL": "x"}, None),   # not Neon
    ({"DATABASE_URL": NEON}, None),                                                                # no mirror
    ({"DATABASE_URL": NEON, "MIRROR_DATABASE_URL": "x", "GITHUB_ACTIONS": "true"}, None),        # the runner
    ({"DATABASE_URL": NEON, "MIRROR_DATABASE_URL": "x"}, {"enabled": False}),                    # switched off
])
def test_router_does_nothing_unless_every_condition_holds(env, cfg):
    r, state, _ = _router(up=False, env=env, cfg=cfg)
    assert not r.active and r.engine() == "NEON" and state.made == 0


def test_router_stays_on_neon_and_rechecks_rarely():
    r, state, clock = _router()
    assert r.engine() == "NEON"
    state.up = False
    clock.t = 100
    assert r.engine() == "NEON"          # not rechecked yet: Neon is healthy
    r.mark_down("connection refused")    # a session failed to connect
    assert r.engine() == "MIRROR" and r.mode == "fallback"
    assert any(e[1] == "db_fallback" for e in r._log.events)


def test_router_falls_back_on_budget_stop_and_comes_back_only_when_pushed():
    r, state, clock = _router(budget=False)
    assert r.engine() == "MIRROR"
    state.budget, state.pending = True, 4
    clock.t = 301
    assert r.engine() == "MIRROR"        # Neon is back but 4 writes are not on it yet
    state.pending = 0
    clock.t = 602
    assert r.engine() == "NEON" and r.mode == "primary"


def test_router_keeps_neon_when_the_mirror_is_not_ready():
    r, state, _ = _router(up=False, fallback_ok=False)
    assert r.engine() == "NEON"
    assert any(e[1] == "db_fallback_unavailable" for e in r._log.events)


def test_force_fallback():
    r, _state, _ = _router()
    assert r.force_fallback("neon_budget_stop") and r.engine() == "MIRROR"
    off, _s, _c = _router(env={"DATABASE_URL": NEON})
    assert not off.force_fallback("x")


# ---------------------------------------------------------------------------
# The three-way merge
# ---------------------------------------------------------------------------


def _f(cols=("k", "a", "b"), serial=False):
    return outbox._Full("t", ("k",), cols, {c: "TEXT" for c in cols}, (), serial, None)


def test_merge_takes_local_changes_where_neon_did_not_change():
    f = _f()
    assert outbox.plan_row(f, True, ["1", "x", "y"], ["1", "X", "y"], ["1", "x", "y"]) == \
        ("update", {"a": ("X", "x")})
    assert outbox.plan_row(f, True, ["1", "x", "y"], ["1", "X", "y"], ["1", "x", "Y"]) == \
        ("update", {"a": ("X", "x")})                       # different columns: both kept
    assert outbox.plan_row(f, True, ["1", "x", "y"], ["1", "x", "y"], ["1", "x", "Y"]) == ("none", None)


def test_merge_never_overwrites_a_newer_neon_change():
    f = _f()
    action, detail = outbox.plan_row(f, True, ["1", "x", "y"], ["1", "X", "B"], ["1", "Z", "y"])
    assert action == "conflict" and detail[0] == "changed on both" and detail[1] == ["a"]
    assert detail[2] == {"b": ("B", "y")}                   # the column only the mirror changed still goes
    assert outbox.plan_row(f, True, ["1", "x", "y"], ["1", "X", "y"], None)[1][0] == "deleted on Neon"


def test_merge_inserts_and_deletes_conservatively():
    f = _f()
    assert outbox.plan_row(f, False, None, ["1", "a", "b"], None) == ("insert", None)
    assert outbox.plan_row(f, False, None, ["1", "a", "b"], ["1", "a", "b"]) == ("none", None)
    assert outbox.plan_row(f, False, None, ["1", "a", "b"], ["1", "A", "b"])[0] == "conflict"
    assert outbox.plan_row(_f(serial=True), False, None, ["1", "a", "b"], ["1", "z", "z"]) == ("insert", None)
    assert outbox.plan_row(f, True, ["1", "a", "b"], None, ["1", "a", "b"]) == ("delete", None)
    assert outbox.plan_row(f, True, ["1", "a", "b"], None, ["1", "a", "B"])[0] == "conflict"
    assert outbox.plan_row(f, False, None, None, None) == ("none", None)


# ---------------------------------------------------------------------------
# The runner: one alert per outage
# ---------------------------------------------------------------------------


def test_runner_alerts_once_per_outage_and_once_when_back(tmp_path):
    sent, marker, log = [], tmp_path / "db_down.json", _Log()

    def down():
        raise RuntimeError("could not connect: quota exceeded")

    for _ in range(3):
        assert db_health.preflight(log, probe=down, send=sent.append, marker=marker,
                                   can_fall_back=lambda r: False) is False
    assert len(sent) == 1 and "unreachable" in sent[0] and marker.exists()
    assert db_health.preflight(log, probe=lambda: None, send=sent.append, marker=marker) is True
    assert len(sent) == 2 and "answers again" in sent[1] and not marker.exists()
    assert db_health.preflight(log, probe=lambda: None, send=sent.append, marker=marker) is True
    assert len(sent) == 2


def test_laptop_run_goes_ahead_on_the_mirror(tmp_path):
    sent = []

    def down():
        raise RuntimeError("down")

    assert db_health.preflight(_Log(), probe=down, send=sent.append, marker=tmp_path / "m",
                               can_fall_back=lambda r: True) is True
    assert sent == []


def test_preflight_ignores_a_local_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://ci:ci@localhost:1/ci")
    assert db_health.preflight(_Log(), send=lambda m: pytest.fail("sent")) is True


# ---------------------------------------------------------------------------
# The refresh command
# ---------------------------------------------------------------------------


def test_sync_skips_quietly_without_a_mirror(monkeypatch, capsys):
    from src.cli import mirror as cli

    monkeypatch.delenv("MIRROR_DATABASE_URL", raising=False)
    assert cli.main(["sync"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and "skipped" in out[0] and "MIRROR_DATABASE_URL" in out[0]


def test_refresh_script_is_detached_and_locked():
    text = open(os.path.join(os.path.dirname(__file__), "..", "scripts", "mirror-refresh.sh")).read()
    assert "setsid -f" in text and "flock -n" in text and "src.cli.mirror sync" in text


# ---------------------------------------------------------------------------
# End to end on real Postgres (opt-in)
# ---------------------------------------------------------------------------

SRC_URL = os.environ.get("SNAPSHOT_TEST_SOURCE_URL")
DST_URL = os.environ.get("SNAPSHOT_TEST_TARGET_URL")


@pytest.mark.skipif(not (SRC_URL and DST_URL), reason="needs two throwaway Postgres databases")
def test_end_to_end_degraded_writes_are_recorded_and_merged_into_neon():
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from src.state import mirror
    from src.state.snapshot import PgSide, database_url, resolve_all

    neon, local = create_engine(database_url(SRC_URL)), create_engine(database_url(DST_URL))
    for e in (neon, local):
        with e.begin() as c:
            c.execute(text("DROP TABLE IF EXISTS jobbot_outbox, jobbot_conflicts"))
            c.execute(text("TRUNCATE all_jobs, applied, not_applied, parse_eval, render_cache, "
                           "processing_queue CASCADE"))
    with neon.begin() as c:
        c.execute(text("INSERT INTO all_jobs (job_id, company, role, site, location) VALUES "
                       "('j1', 'Acme', 'SWE', 'linkedin', 'Pune'), ('j2', 'Beta', 'SWE', 'naukri', 'Pune'), "
                       "('j3', 'Gone', 'SWE', 'naukri', NULL)"))
        c.execute(text("INSERT INTO applied (job_id, user_status) VALUES ('j1', 'pending'), ('j2', 'pending')"))
        c.execute(text("INSERT INTO parse_eval (job_id, variant, provider, model, prompt_sent, prompt_chars, "
                       "jd_chars, latency_ms) VALUES ('j1', 'v', 'p', 'm', 'x', 1, 1, 5)"))
    tables = resolve_all(["all_jobs", "applied", "parse_eval"])
    with neon.connect() as s, s.begin(), local.connect() as d, d.begin():
        mirror.pull(tables, PgSide(s), PgSide(d))

    # The laptop falls back: the router opens the mirror with recording on.
    r = Router(neon, cfg={"enabled": True}, env={"DATABASE_URL": NEON, "MIRROR_DATABASE_URL": DST_URL},
               probe=lambda: (_ for _ in ()).throw(RuntimeError("quota")), budget_ok=lambda: True,
               log=_Log())
    eng = r.engine()
    assert r.mode == "fallback" and eng is not neon
    with Session(eng) as s, s.begin():
        s.execute(text("UPDATE applied SET user_status = 'applied', user_status_at = now() WHERE job_id = 'j1'"))
        s.execute(text("UPDATE all_jobs SET location = 'Mumbai', role = 'Backend' WHERE job_id = 'j2'"))
        s.execute(text("INSERT INTO all_jobs (job_id, company, role, site) VALUES ('new', 'Gamma', 'SWE', 'x')"))
        s.execute(text("INSERT INTO applied (job_id, user_status) VALUES ('new', 'pending')"))
        s.execute(text("INSERT INTO parse_eval (job_id, variant, provider, model, prompt_sent, prompt_chars, "
                       "jd_chars, latency_ms) VALUES ('new', 'v', 'p', 'm', 'y', 1, 1, 7)"))
        s.execute(text("DELETE FROM all_jobs WHERE job_id = 'j3'"))
    with local.begin() as c:   # a write outside degraded mode (e.g. mirror pull) is not recorded
        c.execute(text("UPDATE all_jobs SET company = 'Acme Ltd' WHERE job_id = 'j1'"))
        assert outbox.pending(c) == 6
        assert c.execute(text("SELECT max(id) FROM parse_eval")).scalar() > 1   # sequence moved past Neon's ids

    # Meanwhile on Neon: j2's location changed (clash), and a new parse_eval row took id 2.
    with neon.begin() as c:
        c.execute(text("UPDATE all_jobs SET location = 'Remote' WHERE job_id = 'j2'"))
        c.execute(text("INSERT INTO parse_eval (job_id, variant, provider, model, prompt_sent, prompt_chars, "
                       "jd_chars, latency_ms) VALUES ('j2', 'v', 'p', 'm', 'z', 1, 1, 9)"))

    with neon.connect() as rc, local.connect() as lc:
        rt, lt = rc.begin(), lc.begin()
        res = outbox.push(lc, rc)
        rt.commit()
        lt.commit()
    assert (res.inserted, res.deleted, res.conflicts) == (3, 1, 1)
    with neon.connect() as c:
        assert c.execute(text("SELECT user_status FROM applied WHERE job_id='j1'")).scalar() == "applied"
        loc, role = c.execute(text("SELECT location, role FROM all_jobs WHERE job_id='j2'")).one()
        assert (loc, role) == ("Remote", "Backend")          # Neon's newer change kept; the other column merged
        assert c.execute(text("SELECT count(*) FROM all_jobs WHERE job_id IN ('new', 'j3')")).scalar() == 1
        assert c.execute(text("SELECT count(*) FROM parse_eval")).scalar() == 3   # nothing overwritten
        assert c.execute(text("SELECT company FROM all_jobs WHERE job_id='j1'")).scalar() == "Acme"
    with local.connect() as c:
        assert outbox.pending(c) == 0
        assert c.execute(text("SELECT kind FROM jobbot_conflicts")).scalar() == "changed on both"

    # A second push is a no-op; the router goes back to Neon once it answers.
    with neon.connect() as rc, local.connect() as lc, rc.begin(), lc.begin():
        assert outbox.push(lc, rc).total == 0
    r._probe, r._next = (lambda: None), 0.0
    assert r.engine() is neon and r.mode == "primary"
    r.fallback.dispose()
