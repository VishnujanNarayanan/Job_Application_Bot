"""Neon transfer guard (#201 §4): read the month's usage from Neon's API,
warn near the cap, stop runs before their first query at stop_pct."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.state import neon_budget as nb

NEON = "postgresql://u:p@ep-weathered-tooth-ao73hegc-pooler.c-2.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
GIB = 1024 ** 3
START = datetime(2026, 12, 1, tzinfo=timezone.utc)
END = datetime(2027, 1, 1, tzinfo=timezone.utc)
CFG = {"neon_budget": {"limit_bytes": 5 * GIB, "warn_pct": 70, "stop_pct": 90, "notify_before_hour": 9}}


class _Log:
    def __init__(self):
        self.events = []

    def __getattr__(self, level):
        return lambda event, **kw: self.events.append((level, event, kw))


def _api(used, *, projects=("proj-1",), endpoints=None):
    """A fake requests.get for the three Neon endpoints used."""
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(url)
        assert headers["Authorization"] == "Bearer key"
        if url.endswith("/projects"):
            body = {"projects": [{"id": p} for p in projects]}
        elif url.endswith("/endpoints"):
            pid = url.split("/")[-2]
            body = {"endpoints": [{"id": e} for e in (endpoints or {}).get(pid, [])]}
        else:
            body = {"project": {"id": url.split("/")[-1], "data_transfer_bytes": used,
                                "consumption_period_start": START.isoformat().replace("+00:00", "Z"),
                                "consumption_period_end": END.isoformat().replace("+00:00", "Z")}}
        return SimpleNamespace(json=lambda: body, raise_for_status=lambda: None)

    get.calls = calls
    return get


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("NEON_API_KEY", "key")
    monkeypatch.delenv("NEON_PROJECT_ID", raising=False)


def _check(used, *, hour_ist=7, day=10, **kw):
    now = datetime(2026, 12, day, hour_ist, 0, tzinfo=nb.IST)
    sent, log = [], _Log()
    verdict, usage = nb.check(CFG, log=log, now=now, send=sent.append, get=kw.pop("get", _api(used)),
                              database_url=kw.pop("url", NEON))
    return verdict, usage, sent, log


def test_only_neon_urls_are_checked():
    assert nb.is_neon(NEON)
    assert not nb.is_neon("postgresql://postgres:x@localhost:5432/postgres")
    verdict, usage, sent, _log = _check(0, url="postgresql://postgres:x@localhost:5432/postgres")
    assert (verdict, usage, sent) == (nb.NOT_NEON, None, [])


def test_low_usage_is_ok_and_logged():
    verdict, usage, sent, log = _check(GIB, day=20)   # 20% at two thirds of the month
    assert verdict == nb.OK and sent == []
    assert usage.used == GIB and log.events[-1][1] == "neon_budget_ok"


def test_warns_at_warn_pct_once_a_day():
    verdict, _u, sent, _l = _check(int(3.6 * GIB), day=28)
    assert verdict == nb.WARN and len(sent) == 1 and "72%" in sent[0]
    verdict, _u, sent, _l = _check(int(3.6 * GIB), day=28, hour_ist=13)   # later runs: log only
    assert verdict == nb.WARN and sent == []


def test_warns_when_the_pace_would_pass_the_allowance():
    # 2 GiB by the 10th: 40%, but on pace for ~6.9 GiB by the reset.
    verdict, usage, sent, log = _check(2 * GIB, day=10)
    assert verdict == nb.WARN and "on pace for" in sent[0]
    assert usage.projected(datetime(2026, 12, 10, 1, 30, tzinfo=timezone.utc)) > 5 * GIB


def test_stops_at_stop_pct():
    verdict, _u, sent, log = _check(int(4.6 * GIB))
    assert verdict == nb.STOP and "stopped" in sent[0]
    assert log.events[-1][:2] == ("error", "neon_budget_stop")


def test_no_key_or_a_failing_api_lets_the_run_go_ahead(monkeypatch):
    def broken(*_a, **_k):
        raise ConnectionError("down")

    verdict, _u, sent, log = _check(0, get=broken)
    assert verdict == nb.UNKNOWN and sent == [] and log.events[-1][1] == "neon_budget_unknown"
    monkeypatch.delenv("NEON_API_KEY")
    verdict, *_ = _check(0)
    assert verdict == nb.UNKNOWN


def test_the_project_is_found_by_the_urls_endpoint_when_the_key_sees_several():
    get = _api(0, projects=("other", "mine"), endpoints={"other": ["ep-x"], "mine": ["ep-weathered-tooth-ao73hegc"]})
    assert nb.project_id("key", NEON, get=get) == "mine"


def test_neon_project_id_skips_discovery(monkeypatch):
    monkeypatch.setenv("NEON_PROJECT_ID", "fixed")
    get = _api(0)
    nb.fetch_usage("key", NEON, limit=5 * GIB, get=get)
    assert get.calls == [f"{nb.API}/projects/fixed"]


def test_run_transfer_is_logged_as_the_difference(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", NEON)
    log = _Log()
    nb.log_run_transfer(nb.Usage(1_000_000_000, 5 * GIB), log=log, get=_api(1_012_500_000))
    assert log.events == [("info", "neon_run_transfer", {"run_mb": 12.5, "used_mb": 1012.5, "pct": 18.9})]
