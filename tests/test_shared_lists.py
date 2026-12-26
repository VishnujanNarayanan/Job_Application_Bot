"""Workday's lists read by several machines (operator, 2026-12-26)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src import ats_pipeline as pipe
from src.scraper import ats, shared_lists
from src.scraper import ats_poller as poller

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
FACETS = {"locationCountry": ["IN1"]}


def _b(name, tier="hot", hours=2.0, site="Ext"):
    return poller.Board("workday", f"{name}/wd5/{site}", tier=tier,
                        polled_at=None if hours is None else NOW - timedelta(hours=hours))


def _posting(board, n=1):
    return ats.Posting("workday", board.board_id, f"JR{n}", "Data Engineer", "Pune", country="IN",
                       posted_at=NOW, url="https://x/1", apply_url="https://x/1")


# --- Shares ------------------------------------------------------------------------------

def test_every_board_is_read_by_exactly_one_machine():
    boards = [_b(f"t{i}") for i in range(200)] + [_b("t0", site="Other")]
    shares = [shared_lists.mine(boards, i, 4) for i in range(4)]
    assert sorted(b.board_id for s in shares for b in s) == sorted(b.board_id for b in boards)
    assert all(len(s) > 25 for s in shares)
    # One company stays on one machine.
    assert sum(any(b.board_id.startswith("t0/") for b in s) for s in shares) == 1
    with pytest.raises(ValueError):
        shared_lists.mine(boards, 4, 4)


def test_busy_boards_and_the_longest_waiting_take_turns():
    busy = [_b(f"h{i}") for i in range(7)]
    others = [_b("a", "active", 5), _b("old", "quiet", 900), _b("q", "quiet", 30), _b("never", None, None)]
    order = [b.board_id.split("/")[0] for b in shared_lists.fair_order(busy + others)]
    assert order == ["h0", "h1", "h2", "never", "old", "h3", "h4", "h5", "q", "a", "h6"]


# --- Files -------------------------------------------------------------------------------

def test_what_a_machine_read_comes_back_the_same(tmp_path):
    a, b, c = _b("a"), _b("b"), _b("c")
    read = [poller.BoardResult(a, [_posting(a)]), poller.BoardResult(b, [], complete=False, error="HTTP 503")]
    shared_lists.save(tmp_path / "p1" / "workday-1.json", "workday", read, skipped=False,
                      filters={a.board_id: {"facets": FACETS, "at": NOW.isoformat()}}, requests=5, chars=9)
    (tmp_path / "workday-2.json").write_text("{broken")
    stats = poller.PollStats()
    results, filters = shared_lists.load(tmp_path, "workday", [a, b, c, poller.Board("lever", "x")], stats)
    got = {r.board.board_id: r for r in results}
    assert set(got) == {a.board_id, b.board_id}          # c stays due
    assert got[a.board_id].board is a and got[a.board_id].postings == read[0].postings
    assert got[a.board_id].fp == read[0].fp
    assert got[b.board_id].error == "HTTP 503" and not got[b.board_id].complete
    assert filters[a.board_id]["facets"] == FACETS
    assert (stats.requests, stats.bytes, stats.atses_skipped) == (5, 9, [])


@pytest.mark.parametrize("files", [0, 2])
def test_workday_counts_as_skipped_when_no_machine_got_through(tmp_path, files):
    for i in range(files):
        shared_lists.save(tmp_path / f"{i}.json", "workday", [], skipped=True)
    stats = poller.PollStats()
    assert shared_lists.load(tmp_path, "workday", [_b("a")], stats)[0] == []
    assert stats.atses_skipped == ["workday"]


# --- The remembered India filter -----------------------------------------------------------

class Resp:
    def __init__(self, data, status=200):
        self.status_code, self.text, self.headers = status, json.dumps(data), {}


COUNTRY = {"facets": [{"facetParameter": "locationCountry", "values": [{"descriptor": "India", "id": "IN1"}]}]}
SITES = {"facets": [{"facetParameter": "locations", "values": [{"descriptor": "India, Pune", "id": "P1"}]}]}
JOB = {"total": 1, "jobPostings": [{"title": "Data Engineer", "externalPath": "/job/Pune/x_JR1",
                                    "bulletFields": ["JR1"], "locationsText": "Pune"}]}


def _lane(first, filtered, known=None):
    sent = []

    def post(_url, json=None, **_kw):
        sent.append(json["appliedFacets"])
        answer = filtered(json["appliedFacets"]) if json["appliedFacets"] else first
        return answer if isinstance(answer, Resp) else Resp(answer)

    lane = poller.Lane("workday", 0, sleep=lambda _s: None, get=None, post=post)
    lane.filters = known or {}
    return lane, sent


def test_a_country_filter_is_remembered_and_saves_the_first_request():
    b = _b("a")
    lane, sent = _lane(COUNTRY, lambda _f: JOB)
    assert [p.posting_id for p in poller.fetch_board(lane, b).postings] == ["JR1"]
    assert sent == [{}, FACETS] and lane.new_filters[b.board_id]["facets"] == FACETS

    lane, sent = _lane(COUNTRY, lambda _f: JOB, known=lane.new_filters)
    assert [p.posting_id for p in poller.fetch_board(lane, b).postings] == ["JR1"]
    assert sent == [FACETS]


def test_a_list_of_cities_is_never_remembered():
    """A new city would be missing from it, and its jobs unseen."""
    lane, _sent = _lane(SITES, lambda _f: JOB)
    assert poller.fetch_board(lane, _b("a")).postings and lane.new_filters == {}


@pytest.mark.parametrize("old", [Resp({}, 400), {"total": 0, "jobPostings": []}])
def test_an_old_filter_that_finds_nothing_reads_the_board_from_the_start(old):
    b = _b("a")
    lane, sent = _lane(COUNTRY, lambda f: JOB if f == FACETS else old,
                       known={b.board_id: {"facets": {"x": ["old"]}}})
    res = poller.fetch_board(lane, b)
    assert [p.posting_id for p in res.postings] == ["JR1"] and res.error is None and res.complete
    assert sent == [{"x": ["old"]}, {}, FACETS]


def test_filters_are_kept_for_a_week(tmp_path):
    path = tmp_path / "f.json"
    now = datetime.now(timezone.utc)
    shared_lists.keep_filters({"old": {"facets": FACETS, "at": (now - timedelta(days=8)).isoformat()}}, path)
    shared_lists.keep_filters({"new": {"facets": FACETS, "at": now.isoformat()}}, path)
    assert set(shared_lists.load_filters(path)) == {"new"}
    path.write_text("[]")
    assert shared_lists.load_filters(path) == {}


# --- Schedule ------------------------------------------------------------------------------

def test_workday_has_intervals_of_its_own():
    from src.config import settings

    own = pipe.tiers_by_ats(settings.get("ats_poll").get("tier_hours_by_ats"))
    ledger = poller.Ledger(NOW, {}, None, own)
    due = {}
    for name in ("workday", "lever"):
        for tier in ("hot", "active", "quiet"):
            ledger.boards.clear()
            ledger.tier = lambda _res, t=tier: t
            ledger.schedule(poller.BoardResult(poller.Board(name, "a/wd5/x", polled_at=NOW)))
            due[name, tier] = (ledger.boards[0]["due"] - NOW + timedelta(minutes=10)) / timedelta(hours=1)
    assert [due["workday", t] for t in ("hot", "active", "quiet")] == [1, 4, 24]
    assert [due["lever", t] for t in ("hot", "active", "quiet")] == [1, 3, 12]


# --- The two halves together ----------------------------------------------------------------

def _cfg():
    return SimpleNamespace(
        filters=SimpleNamespace(get=lambda k, d=None: {"job_type": "fulltime"}.get(k, d)),
        get=lambda k, d=None: {"ats_poll": {"slow": {"workday": 0}}}.get(k, d))


def test_a_machine_reads_its_share_and_the_run_records_it(tmp_path, monkeypatch):
    boards = [_b(f"t{i}") for i in range(12)]
    asked = {}
    monkeypatch.setattr(poller, "due_boards", lambda _s, _n, names, **kw: asked.update(names=names, **kw) or boards)
    monkeypatch.setattr(poller, "canary_ok", lambda _lane: True)
    monkeypatch.setattr(shared_lists, "FILTERS_PATH", tmp_path / "filters.json")
    session = SimpleNamespace(commit=lambda: None)
    for part in range(4):
        lane, _sent = _lane(COUNTRY, lambda _f: JOB)
        pipe.read_share(session, _cfg(), name="workday", part=part, parts=4, out=tmp_path / "lists" / f"{part}.json",
                        lanes={"workday": lane}, now=NOW)
    assert asked == {"names": ["workday"], "pending": True}
    results, filters = shared_lists.load(tmp_path / "lists", "workday", boards)
    assert {r.board.board_id for r in results} == {b.board_id for b in boards} == set(filters)

    # The run: Workday comes from the files and is not read again.
    fetched_here = []
    seen = {}
    monkeypatch.setattr(poller, "fetch_lists", lambda bs, _lanes, **_k: fetched_here.extend(bs) or [])

    class Stop(Exception):
        pass

    def load(_cls, _session, items, *_a, **_k):
        seen["boards"] = [r.board.board_id for r in items]
        raise Stop

    monkeypatch.setattr(poller.Ledger, "load", classmethod(load))
    monkeypatch.setattr(poller, "requeue_pending", lambda *_a: 0)
    monkeypatch.setattr(poller, "retire_pending", lambda *_a, **_k: 0)
    with pytest.raises(Stop):
        pipe.collect(session, _cfg(), now=NOW, lanes={}, lists=tmp_path / "lists")
    assert fetched_here == [] and sorted(seen["boards"]) == sorted(b.board_id for b in boards)
    assert set(shared_lists.load_filters(now=NOW)) == {b.board_id for b in boards}


def test_the_workflow_reads_every_share():
    import re
    from pathlib import Path

    import yaml

    jobs = yaml.safe_load((Path(__file__).parents[1] / ".github/workflows/ats-poll.yml").read_text())["jobs"]
    parts = jobs["workday"]["strategy"]["matrix"]["part"]
    text = " ".join(s.get("run", "") for s in jobs["workday"]["steps"])
    assert re.search(r'--read-share "\$\{\{ matrix.part \}\}/(\d+)"', text)[1] == str(len(parts))
    assert parts == list(range(1, len(parts) + 1)) and jobs["run"]["needs"] == "workday"


@pytest.mark.parametrize("args", [["--read-share", "5/4", "--lists", "x"], ["--read-share", "1/4"]])
def test_a_wrong_share_is_refused(args):
    with pytest.raises(SystemExit):
        pipe.main(args)
