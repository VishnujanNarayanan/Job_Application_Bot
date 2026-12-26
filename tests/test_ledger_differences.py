"""Ledger.load asks the database for differences only: a run read every posting a changed
board ever listed, 87 % of its transfer (24-26 December 2026)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.scraper import ats
from src.scraper import ats_poller as poller

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=20)


class Db:
    """ats_postings in memory, answering Ledger.load's two statements as the SQL does."""

    def __init__(self, rows):
        self.rows = rows  # {(ats, board, posting): Known}
        self.sent_back = []
        self.new = []  # sent back as places in the list only

    def execute(self, stmt, params):
        sql = str(stmt)
        if sql == poller._NEW_SQL:
            places = [str(i) for i, k in enumerate(zip(params["a"], params["b"], params["c"]), 1) if k not in self.rows]
            self.new += [params["c"][int(i) - 1] for i in places]
            return [(",".join(places) or None,)]
        boards = set(zip(params["ba"], params["bb"]))
        mine = {k: v for k, v in self.rows.items() if k[:2] in boards}
        if sql == poller._SEEN_BEFORE_SQL:
            out = {}
            for k, v in mine.items():
                out.setdefault(k[:2], []).append(v.first_seen_at if v.skipped is None else None)
            return [(*b, max((t for t in ts if t), default=None)) for b, ts in out.items()]
        assert sql == poller._DIFF_SQL
        listed = set(zip(params["a"], params["b"], params["c"]))
        out = [(*k, v.first_seen_at, v.skipped, v.closed_at, v.posted_at, v.status) for k, v in mine.items()
                if v.status == poller.PENDING or (v.closed_at is None) != (k in listed)]
        self.sent_back += out
        return out


def _p(pid, board="acme"):
    return ats.Posting("lever", board, pid, "Data Engineer", "Pune", posted_at=NOW - timedelta(hours=2))


def _run(rows, listed, *, board=None, error=None, classify=lambda _p: None):
    board = board or poller.Board("lever", "acme", polled_at=NOW - timedelta(hours=1))
    db, res, stats = Db(rows), poller.BoardResult(board, [_p(i, board.board_id) for i in listed], error=error), poller.PollStats()
    ledger = poller.Ledger.load(db, [res], NOW)
    sent = [] if error else ledger.record(res, classify, baseline_hours=24, stats=stats, stale_hours=48)
    ledger.schedule(res, stats)
    return db, ledger, [p.posting_id for p in sent], stats


def test_only_the_differences_come_back_and_all_is_recorded():
    rows = {("lever", "acme", f"same{i}"): poller.Known(OLD, "baseline", None, OLD) for i in range(50)}
    rows |= {("lever", "acme", f"past{i}"): poller.Known(OLD, "baseline", OLD, OLD) for i in range(50)}
    rows["lever", "acme", "left"] = poller.Known(OLD, "baseline", None, OLD)
    rows["lever", "acme", "back"] = poller.Known(OLD, "baseline", OLD, OLD)
    rows["lever", "acme", "waiting"] = poller.Known(OLD, None, None, OLD, poller.PENDING)
    listed = [f"same{i}" for i in range(50)] + ["back", "waiting", "new"]
    db, ledger, sent, stats = _run(rows, listed)
    assert sorted(r[2] for r in db.sent_back) == ["back", "left", "waiting"] and db.new == ["new"]
    assert sent == ["waiting", "new"]
    assert [r["posting_id"] for r in ledger.inserts] == ["new"]
    assert {k[2] for k in ledger.seen} == set(listed) - {"new"}
    assert [k[2] for k in ledger.closed] == ["left"]
    # collect() reads these two for the postings sent on (#180).
    assert ledger.known["lever", "acme"]["waiting"].first_seen_at == OLD
    assert ledger.known["lever", "acme"]["new"].first_seen_at == NOW
    assert poller.LISTED.closed_at is None  # shared, so never changed in place


def test_a_listed_posting_that_no_longer_counts_is_closed():
    rows = {("lever", "acme", "x"): poller.Known(OLD, "baseline", None, OLD)}
    _db, ledger, sent, _stats = _run(rows, ["x"], classify=lambda _p: poller.DROP)
    assert sent == [] and [k[2] for k in ledger.closed] == ["x"]
    assert poller.LISTED.closed_at is None


def test_a_board_whose_postings_all_closed_is_not_a_first_poll():
    rows = {("lever", "acme", "x"): poller.Known(OLD, "baseline", OLD, OLD)}
    old = [ats.Posting("lever", "acme", "n", "Data Engineer", "Pune", posted_at=NOW - timedelta(days=5))]
    res = poller.BoardResult(poller.Board("lever", "acme", polled_at=NOW - timedelta(hours=1)), old)
    ledger = poller.Ledger.load(Db(rows), [res], NOW)
    stats = poller.PollStats()
    assert ledger.record(res, lambda _p: None, baseline_hours=24, stats=stats) == old and stats.baseline == 0


def test_a_board_that_sent_a_job_this_week_stays_hot():
    rows = {("lever", "acme", "x"): poller.Known(NOW - timedelta(days=3), None, NOW, OLD, poller.DONE)}
    db, ledger, _sent, _stats = _run(rows, ["y"], classify=lambda _p: "role:off-focus")
    assert ledger.boards[0]["tier"] == "hot" and db.sent_back == [] and db.new == ["y"]


def test_an_emptied_list_is_held_and_a_failed_board_asks_for_nothing():
    rows = {("lever", "acme", "x"): poller.Known(OLD, "baseline", None, OLD)}
    _db, ledger, _sent, stats = _run(rows, [])
    assert stats.held_empty == 1 and ledger.closed == []
    db, ledger, _sent, _stats = _run(rows, [], error="HTTP 503")
    assert db.sent_back == [] and ledger.boards[0]["error"] == "HTTP 503"
