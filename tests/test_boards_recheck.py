"""#162: boards that are not polled are read again, and switched on when they hire in India by now."""
import json

from src.scraper import ats_poller
from tools import boards_recheck as rc


class Db:
    def __init__(self, rows=()):
        self.rows, self.sent, self.commits = rows, [], 0

    def execute(self, stmt, params):
        self.sent.append((str(stmt), params))
        return self.rows

    def commit(self):
        self.commits += 1


def _row(board, **kw):
    return {"ats": "lever", "board": board, "error": None, "ts": "2026-12-26T10:00:00+00:00", "jobs": 3,
            "india": 0, "remote_open": 0, "remote_locked": 0, "posted_7d": 1, **kw}


def test_only_unpolled_boards_the_poller_reads_over_plain_requests():
    db = Db([("lever", "a"), ("ashby", "b"), ("lever", "c")])
    assert rc.candidates(db, list(rc.ATSES)) == {"lever": ["a", "c"], "ashby": ["b"]}
    sql, params = db.sent[0]
    assert "NOT poll" in sql and "checked_at NULLS FIRST" in sql
    assert not {"workday", "oracle"} & set(params["atses"])


def test_what_is_written():
    db = Db()
    rows = [_row("india", india=2), _row("remote", remote_open=1), _row("abroad"), _row("none", jobs=0),
            {"ats": "lever", "board": "gone", "error": "HTTP 404", "ts": "2026-12-26T10:00:00+00:00", "jobs": 0},
            {"ats": "lever", "board": "slow", "error": "HTTP 503", "ts": "2026-12-26T10:00:00+00:00", "jobs": 0}]
    assert rc.apply(db, rows) == 2 and db.commits == 1
    sent = {r["board"]: r for r in json.loads(db.sent[0][1]["rows"])}
    assert {b: (r.get("state"), r["poll"]) for b, r in sent.items()} == {
        "india": ("active_india", True), "remote": ("active_remote", True), "abroad": ("active_other", False),
        "none": ("empty", False), "gone": (None, False)}


def test_a_refusal_or_an_odd_board_does_not_lose_the_rest(monkeypatch, tmp_path):
    def one(lane, a, board):
        if board == "odd":
            raise KeyError("jobs")
        if board == "refused":
            raise ats_poller.LaneStopped("429")
        return _row(board, ats=a)

    monkeypatch.setattr(rc, "measure_one", one)
    monkeypatch.setattr(ats_poller, "canary_ok", lambda lane: lane.name != "keka")
    out = tmp_path / "r.jsonl"
    rc.measure({"lever": ["odd", "a", "refused", "never"], "ashby": ["b"], "keka": ["k"]}, out, minutes=1)
    rows = {r["board"]: r for r in rc.load(out)}
    assert set(rows) == {"odd", "a", "b"} and rows["odd"]["error"].startswith("KeyError")
