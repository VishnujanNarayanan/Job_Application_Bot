"""#97 — the hourly ATS poll (src/scraper/ats_poller.py). Network and Neon are faked."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.scraper import ats
from src.scraper import ats_poller as poller
from src.state.models import AtsPosting

NOW = datetime(2026, 10, 16, 6, 0, tzinfo=timezone.utc)


class FakeGet:
    """Answers queued (status, body[, etag]) and records the URLs and
    headers asked with."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.urls = []
        self.headers = []

    def __call__(self, url, timeout=None, headers=None):
        self.urls.append(url)
        self.headers.append(headers)
        status, body, *etag = self.answers.pop(0)
        return SimpleNamespace(status_code=status, text=body, headers={"ETag": etag[0]} if etag else {})


def _lane(*answers, delay=0.0):
    sleeps = []
    get = FakeGet(*answers)
    return poller.Lane("lever", delay, sleep=sleeps.append, get=get), get, sleeps


# --- pacing --------------------------------------------------------------------------

def test_a_429_pauses_the_lane_then_retries():
    lane, get, sleeps = _lane((429, ""), (200, "[]"))
    assert lane.get("u") == (200, "[]")
    assert sleeps[0] == 120
    assert get.urls == ["u", "u"]


def test_a_429_slows_the_lane_to_one_request_a_second():
    lane, _get, _sleeps = _lane((429, ""), (200, "[]"), delay=0.5)
    lane.get("u")
    assert lane.delay == poller.SAFE_DELAY == 1.0


def test_the_third_429_stops_the_lane():
    lane, _get, sleeps = _lane((429, ""), (429, ""), (429, ""))
    with pytest.raises(poller.LaneStopped):
        lane.get("u")
    assert [s for s in sleeps if s >= 120] == [120, 600]


def test_requests_are_spaced_by_the_delay():
    lane, _get, sleeps = _lane((200, "[]"), (200, "[]"), delay=1.0)
    lane.get("a")
    lane.get("b")
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 1.0


# --- one board -----------------------------------------------------------------------

def _board(ats_name="lever", board_id="acme", polled_at=None, poll_error=None, etag=None, tier=None):
    return poller.Board(ats_name, board_id, "Acme", "acme", polled_at, poll_error=poll_error, etag=etag,
                        tier=tier)


def test_a_failing_board_is_reported_not_raised():
    lane, *_ = _lane((503, "busy"))
    res = poller.fetch_board(lane, _board())
    assert res.error == "HTTP 503" and res.postings == []
    lane, *_ = _lane((200, "<html>moved</html>"))
    assert "not JSON" in poller.fetch_board(lane, _board()).error


def _sr_page(ids, total):
    return json.dumps({"totalFound": total, "content": [
        {"id": i, "name": f"Job {i}", "location": {"country": "in", "remote": False, "fullLocation": "Pune, India"}}
        for i in ids]})


def test_smartrecruiters_pages_through_india_jobs():
    lane, get, _ = _lane((200, _sr_page(range(100), 150)), (200, _sr_page(range(100, 150), 150)))
    res = poller.fetch_board(lane, _board("smartrecruiters"))
    assert len(res.postings) == 150 and res.complete
    assert all("country=in" in u for u in get.urls)
    assert "offset=100" in get.urls[1]


def test_smartrecruiters_page_cap_marks_the_list_incomplete():
    lane, *_ = _lane((200, _sr_page(range(100), 500)))
    res = poller.fetch_board(lane, _board("smartrecruiters"), sr_max_pages=1)
    assert not res.complete  # so nothing is marked closed from a partial list


# --- bookkeeping ---------------------------------------------------------------------

def _posting(pid="1", title="Backend Engineer", location="Bengaluru", remote=None, posted=None, level=None):
    return ats.Posting(ats="lever", board_id="acme", posting_id=pid, title=title, location=location,
                       remote=remote, posted_at=posted, level=level, description="JD")


def test_a_portal_job_with_the_same_company_and_title_is_a_duplicate():
    portal = [("linkedin-li-1", "Acme Technologies Pvt Ltd", "Backend Engineer (Python)"),
              ("linkedin-li-2", "Other Co", "Backend Engineer")]
    assert poller.portal_duplicate(portal, "acme", "Backend Engineer") == "linkedin-li-1"
    assert poller.portal_duplicate(portal, "acme", "Frontend Engineer") is None


# --- recording (Ledger, in memory) ---------------------------------------------------------

def _known(*pids, closed=None, skipped=None, first=None, posted=None):
    return {pid: poller.Known(first or NOW - timedelta(days=3), skipped, closed, posted) for pid in pids}


def _classify(p):
    where = ats.place(p)
    if where == "elsewhere":
        return poller.DROP
    return "title" if "Intern" in p.title else None


def _record(board, postings, known=None, complete=True):
    ledger = poller.Ledger(NOW, {(board.ats, board.board_id): known} if known is not None else {})
    stats = poller.PollStats()
    sent = ledger.record(poller.BoardResult(board, postings, complete), _classify, baseline_hours=24, stats=stats)
    return ledger, [p.posting_id for p in sent], stats


def test_first_poll_sends_only_the_last_day_and_records_the_rest():
    ledger, sent, stats = _record(_board(), [
        _posting("new", posted=NOW - timedelta(hours=3)),
        _posting("old", posted=NOW - timedelta(days=9)),
        _posting("undated"),
        _posting("berlin", location="Berlin"),
    ])
    assert sent == ["new"]
    assert stats.baseline == 2
    assert {r["posting_id"]: r["skipped"] for r in ledger.inserts} == {"new": None, "old": "baseline", "undated": "baseline"}


def test_later_polls_send_everything_new_and_close_what_left_the_feed():
    ledger, sent, stats = _record(_board(polled_at=NOW - timedelta(hours=1)), [
        _posting("a"), _posting("b", posted=NOW - timedelta(days=9)), _posting("i", title="Data Intern")],
        known=_known("a", "gone"))
    assert sent == ["b"]  # old date, but the board has been polled before: it is new to us
    assert stats.closed == 1 and stats.skipped == {"title": 1}
    assert ledger.seen == [("lever", "acme", "a")]
    assert ledger.closed == [("lever", "acme", "gone")]


def test_a_partial_list_closes_nothing():
    ledger, _sent, stats = _record(_board(polled_at=NOW), [_posting("a")], known=_known("gone"), complete=False)
    assert stats.closed == 0 and ledger.closed == []


def test_a_posting_back_in_the_feed_is_reopened():
    ledger, sent, _stats = _record(_board(polled_at=NOW), [_posting("a")],
                                   known=_known("a", closed=NOW - timedelta(hours=2)))
    assert sent == [] and ledger.seen == [("lever", "acme", "a")]  # the seen update clears closed_at


# --- tiers ---------------------------------------------------------------------------

def _tier(board, postings=(), known=None, error=None):
    ledger = poller.Ledger(NOW, {(board.ats, board.board_id): known or {}})
    ledger.schedule(poller.BoardResult(board, list(postings), error=error))
    return ledger.boards[-1]


def test_a_board_that_sent_a_job_this_week_is_hot_and_due_within_the_hour():
    row = _tier(_board(polled_at=NOW), known=_known("p1", first=NOW - timedelta(days=2)))
    assert row["tier"] == "hot" and row["due"] == NOW + timedelta(minutes=50)


def test_a_board_whose_only_recent_postings_were_skipped_is_not_hot():
    row = _tier(_board(polled_at=NOW), known=_known("p1", skipped="role:nontech", first=NOW - timedelta(days=1)))
    assert row["tier"] == "quiet"


def test_the_measurement_seeds_the_first_tier():
    assert _tier(poller.Board("lever", "acme", fits_7d=3))["tier"] == "hot"


def test_a_board_posting_other_jobs_is_active_and_a_silent_one_quiet():
    assert _tier(_board(polled_at=NOW), [_posting(posted=NOW - timedelta(days=2))])["tier"] == "active"
    row = _tier(_board(polled_at=NOW), [_posting(posted=NOW - timedelta(days=40))])
    assert row["tier"] == "quiet" and row["due"] == NOW + timedelta(hours=12, minutes=-10)


def test_a_failed_board_keeps_its_tier_and_is_retried_next_run():
    row = _tier(_board(), error="HTTP 503")
    assert row["error"] == "HTTP 503" and row["tier"] is None  # COALESCE keeps the stored tier
    assert row["due"] == NOW + timedelta(hours=1)
    assert row["stop"] is False


# --- what a response may change (comment on #97) -------------------------------------------

def test_a_gone_board_is_retried_after_a_day_and_stopped_after_three():
    row = _tier(_board(), error="HTTP 404")
    assert row["error"] == "HTTP 404 (gone x1)" and row["due"] == NOW + timedelta(hours=24)
    assert row["stop"] is False
    row = _tier(_board(poll_error="HTTP 404 (gone x2)"), error="HTTP 404")
    assert row["error"] == "HTTP 404 (gone x3, polling stopped)" and row["stop"] is True


def test_a_gone_board_closes_nothing():
    # A failed fetch never reaches record(): only the schedule is written.
    ledger = poller.Ledger(NOW, {("lever", "acme"): _known("a", "b")})
    stats = poller.PollStats()
    ledger.schedule(poller.BoardResult(_board(poll_error="HTTP 404 (gone x2)"), error="HTTP 404"), stats)
    assert ledger.closed == [] and stats.gone_stopped == 1


def test_a_board_that_answers_again_starts_counting_afresh():
    assert _board(poll_error="HTTP 503").gone_count == 0
    assert _tier(_board(poll_error="HTTP 404 (gone x2)"))["error"] is None


def test_a_sudden_empty_list_is_held_open_once():
    board = _board(polled_at=NOW - timedelta(hours=1))
    ledger, sent, stats = _record(board, [], known=_known("a", "b"))
    assert sent == [] and ledger.closed == [] and stats.closed == 0 and stats.held_empty == 1
    res = poller.BoardResult(board, [])
    ledger.record(res, _classify, baseline_hours=24, stats=stats)
    ledger.schedule(res)
    assert ledger.boards[-1]["error"] == poller.EMPTY_ONCE
    assert ledger.boards[-1]["due"] == NOW + timedelta(hours=1)


def test_a_second_empty_list_closes_the_postings():
    board = _board(polled_at=NOW - timedelta(hours=1), poll_error=poller.EMPTY_ONCE)
    ledger, _sent, stats = _record(board, [], known=_known("a", "b"))
    assert stats.closed == 2 and stats.held_empty == 0


def test_an_empty_board_with_nothing_open_is_not_held():
    ledger, _sent, stats = _record(_board(polled_at=NOW), [], known=_known("a", closed=NOW - timedelta(days=1)))
    assert stats.held_empty == 0


@pytest.mark.parametrize("name,answer,ok", [
    ("lever", (404, '{"ok":false}'), True),
    ("greenhouse", (404, "{}"), True),
    ("ashby", (404, "Not Found"), True),
    ("lever", (429, ""), False),
    ("lever", (403, ""), False),
    ("lever", (200, "[]"), False),
    ("smartrecruiters", (200, '{"offset":0,"limit":100,"totalFound":0,"content":[]}'), True),
    ("smartrecruiters", (200, '{"totalFound":3,"content":[{}]}'), False),
    ("smartrecruiters", (429, ""), False),
])
def test_the_canary_expects_the_usual_no_such_board_answer(name, answer, ok):
    sleeps = []
    lane = poller.Lane(name, 0.0, sleep=sleeps.append, get=FakeGet(answer))
    assert poller.canary_ok(lane) is ok
    assert 120 not in sleeps  # a 429 at the canary is not waited out


def test_an_ats_whose_canary_fails_is_skipped_and_its_boards_stay_due():
    lanes = {"lever": poller.Lane("lever", 0.0, sleep=lambda _s: None, get=FakeGet((429, "")))}
    stats = poller.PollStats()
    assert poller.fetch_lists([_board()], lanes, budget_s=60, stats=stats) == []
    assert stats.atses_skipped == ["lever"]


def test_a_healthy_canary_lets_the_boards_be_polled():
    lanes = {"lever": poller.Lane("lever", 0.0, sleep=lambda _s: None, get=FakeGet((404, ""), (200, "[]")))}
    results = poller.fetch_lists([_board()], lanes, budget_s=60)
    assert len(results) == 1 and results[0].error is None


# --- writing -------------------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.calls = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params))


def test_a_whole_poll_is_written_in_a_few_bulk_statements():
    boards = [poller.Board("lever", f"b{i}", polled_at=NOW - timedelta(hours=1)) for i in range(300)]
    ledger = poller.Ledger(NOW, {(b.ats, b.board_id): _known("old", "gone") for b in boards})
    stats = poller.PollStats()
    for b in boards:
        res = poller.BoardResult(b, [ats.Posting("lever", b.board_id, "old", "Backend Engineer", "Pune"),
                                     ats.Posting("lever", b.board_id, "new", "Backend Engineer", "Pune")])
        ledger.record(res, _classify, baseline_hours=24, stats=stats)
        ledger.schedule(res)
    session = _Recorder()
    statements = ledger.flush(session)
    # 300 inserts, 300 seen, 300 closed, 300 boards: one statement each kind.
    assert statements == 4 == len(session.calls)
    assert len(session.calls[1][1]["a"]) == 300  # the seen update carries every key
    assert "unnest" in session.calls[3][0] and "COALESCE(u.tier" in session.calls[3][0]
    assert "poll = x.poll AND NOT u.stop" in session.calls[3][0]


# --- order within a run (#110) ----------------------------------------------------------

def _row(board_id, tier=None, fits=None, due=None):
    return SimpleNamespace(ats="lever", board_id=board_id, board_name=None, company=None, company_key=None,
                           polled_at=None if tier is None else NOW, fits_7d=fits, target_posted_7d=None,
                           tier=tier, next_poll_at=due, poll_error=None, etag=None)


class _Rows:
    def __init__(self, rows):
        self.rows, self.stmts = rows, []

    def execute(self, stmt):
        self.stmts.append(stmt)
        return self.rows


def test_hot_boards_are_polled_first_then_new_then_active_then_quiet():
    rows = [_row("quiet1", "quiet"), _row("active1", "active"), _row("new1"), _row("hot1", "hot"),
            _row("seeded", fits=2), _row("quiet2", "quiet"), _row("hot2", "hot")]
    session = _Rows(rows)
    order = [b.board_id for b in poller.due_boards(session, NOW, ["lever"])]
    assert order == ["hot1", "seeded", "hot2", "new1", "active1", "quiet1", "quiet2"]
    # #201: only the columns a Board needs, never the wide ones.
    cols = {c.name for c in session.stmts[0].selected_columns}
    assert "locations" not in cols and "jobs_url" not in cols and {"etag", "list_fp", "tier"} <= cols


# --- the JobSpy side of the dedupe --------------------------------------------------------

def test_a_linkedin_listing_of_a_job_the_ats_found_is_a_duplicate():
    index = {"acme": [("greenhouse-acme-1", "Backend Engineer (Python)"), ("greenhouse-acme-2", "Data Analyst")]}
    assert poller.ats_copy(index, "Acme Technologies Pvt Ltd", "Backend Engineer") == "greenhouse-acme-1"
    assert poller.ats_copy(index, "Acme", "Frontend Engineer") is None
    assert poller.ats_copy(index, "Other Co", "Backend Engineer") is None
    assert poller.ats_copy({}, "Acme", "Backend Engineer") is None


# --- conditional polls (#112) ----------------------------------------------------------

def test_a_board_with_an_etag_is_asked_if_none_match_and_a_304_is_unchanged():
    lane, get, _ = _lane((304, ""))
    res = poller.fetch_board(lane, _board(etag='W/"v1"'))
    assert get.headers == [{"If-None-Match": 'W/"v1"'}]
    assert res.not_modified and res.error is None and res.postings == []


def test_a_200_keeps_the_new_etag_and_a_first_poll_sends_none():
    lane, get, _ = _lane((200, "[]", 'W/"v2"'))
    res = poller.fetch_board(lane, _board())
    assert get.headers == [None] and res.etag == 'W/"v2"' and not res.not_modified


def test_only_a_one_page_smartrecruiters_board_keeps_an_etag():
    lane, *_ = _lane((200, _sr_page(range(10), 10), 'W/"one"'))
    assert poller.fetch_board(lane, _board("smartrecruiters")).etag == 'W/"one"'
    lane, get, _ = _lane((200, _sr_page(range(100), 150), 'W/"p1"'), (200, _sr_page(range(100, 150), 150), 'W/"p2"'))
    assert poller.fetch_board(lane, _board("smartrecruiters")).etag is None


def test_a_304_records_and_closes_nothing_and_keeps_the_etag():
    board = _board(polled_at=NOW - timedelta(hours=1), etag='W/"v1"')
    ledger = poller.Ledger(NOW, {("lever", "acme"): _known("a", "b")})
    stats = poller.PollStats()
    res = poller.BoardResult(board, [], not_modified=True)
    assert ledger.record(res, _classify, baseline_hours=24, stats=stats) == []
    ledger.schedule(res)
    assert ledger.closed == [] and ledger.inserts == [] and ledger.seen == []
    assert stats.not_modified == 1 and stats.held_empty == 0
    assert ledger.boards[-1]["etag"] == 'W/"v1"' and ledger.boards[-1]["error"] is None


def test_a_304_board_is_tiered_from_its_open_postings():
    board = _board(polled_at=NOW - timedelta(hours=3), etag='W/"v1"', tier="active")
    ledger = poller.Ledger(NOW, {("lever", "acme"): _known("a", skipped="baseline", posted=NOW - timedelta(days=2))})
    ledger.schedule(poller.BoardResult(board, [], not_modified=True))
    assert ledger.boards[-1]["tier"] == "active"
    ledger = poller.Ledger(NOW, {("lever", "acme"): _known("a", skipped="baseline", posted=NOW - timedelta(days=40))})
    ledger.schedule(poller.BoardResult(board, [], not_modified=True))
    assert ledger.boards[-1]["tier"] == "quiet"


@pytest.mark.parametrize("res", [
    poller.BoardResult(_board(etag='W/"old"'), error="HTTP 503", etag=None),
    poller.BoardResult(_board(etag='W/"old"'), held_empty=True, etag='W/"empty"'),
])
def test_a_failed_or_held_empty_poll_keeps_the_old_etag(res):
    ledger = poller.Ledger(NOW, {})
    ledger.schedule(res)
    assert ledger.boards[-1]["etag"] == 'W/"old"'


def test_a_full_read_stores_the_new_etag():
    ledger = poller.Ledger(NOW, {})
    ledger.schedule(poller.BoardResult(_board(etag='W/"old"'), [], etag='W/"new"'))
    assert ledger.boards[-1]["etag"] == 'W/"new"'


def test_the_lane_counts_the_characters_it_reads():
    lane, *_ = _lane((200, "[]"), (304, ""))
    lane.get("a")
    lane.fetch("b", etag="x")
    assert lane.bytes == 2 and lane.requests == 2


# --- pending / done status (stranded postings) --------------------------------------

def test_a_sent_posting_is_recorded_pending_and_a_skipped_one_has_no_status():
    ledger, sent, _stats = _record(_board(polled_at=NOW - timedelta(hours=1)), [
        _posting("a"), _posting("i", title="Data Intern")], known=_known("old"))
    assert sent == ["a"]
    status = {r["posting_id"]: r["status"] for r in ledger.inserts}
    assert status == {"a": poller.PENDING, "i": None}


def test_a_posting_left_pending_by_an_earlier_run_is_sent_again():
    known = {"a": poller.Known(NOW - timedelta(hours=2), None, None, None, poller.PENDING),
             "b": poller.Known(NOW - timedelta(hours=2), None, None, None, poller.DONE)}
    ledger, sent, stats = _record(_board(polled_at=NOW - timedelta(hours=1)),
                                  [_posting("a"), _posting("b")], known=known)
    assert sent == ["a"], "only the stranded one; a DONE posting is in all_jobs already"
    assert stats.requeued == 1
    assert ledger.inserts == [], "it keeps its row and first_seen_at"


def test_a_stranded_posting_is_sent_again_even_on_a_board_otherwise_unknown():
    """The baseline (first poll, older than a day) must not swallow it."""
    known = {"a": poller.Known(NOW - timedelta(days=3), None, None, None, poller.PENDING)}
    _ledger, sent, stats = _record(_board(), [_posting("a", posted=NOW - timedelta(days=9))], known=known)
    assert sent == ["a"] and stats.requeued == 1 and stats.baseline == 0


def test_a_stranded_posting_now_filtered_out_is_not_sent_again():
    known = {"i": poller.Known(NOW - timedelta(hours=2), None, None, None, poller.PENDING)}
    _ledger, sent, stats = _record(_board(polled_at=NOW), [_posting("i", title="Data Intern")], known=known)
    assert sent == [] and stats.requeued == 0


def test_the_poll_line_mentions_re_sent_postings():
    from src.notifications import ats_poll_done_text

    stats = poller.PollStats(new=5, boards=10, requeued=3)
    assert "3 re-sent from an interrupted run" in ats_poll_done_text(stats)


def test_fetch_details_stops_starting_at_its_budget(monkeypatch):
    """Postings not reached in time are left out (fetched next run)."""
    clock = iter([0.0, 0.0, 1.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(poller.time, "monotonic", lambda: next(clock, 100.0))
    calls = []

    def fake_detail(lane, p):
        calls.append(p.posting_id)
        return True

    monkeypatch.setattr(poller, "fetch_detail", fake_detail)
    posts = [ats.Posting(ats="greenhouse", board_id="b", posting_id=str(i), title="t", location="x")
             for i in range(5)]
    lanes = {"greenhouse": poller.Lane("greenhouse", 0.0, sleep=lambda _s: None, get=FakeGet())}
    got = poller.fetch_details(posts, lanes, budget_s=10)
    assert 0 < len(got) < 5 and set(got) == {f"greenhouse-b-{i}" for i in calls}


# --- per-host lanes -----------------------------------------------------------------

def test_split_by_host_spreads_per_host_atses_and_keeps_shared_ones():
    lanes = {}
    boards = [poller.Board("workday", f"t{i}/wd5/Ext") for i in range(40)] + \
             [poller.Board("workday", "t0/wd5/Other")] + \
             [poller.Board("greenhouse", f"g{i}") for i in range(10)]
    work = poller.split_by_host({"workday": boards[:41], "greenhouse": boards[41:]}, lanes,
                                parallel=8, delay=0.5)
    assert work["greenhouse"] == boards[41:]                       # shared API host: one lane
    wd = {k: v for k, v in work.items() if k.startswith("workday#")}
    assert 2 <= len(wd) <= 8 and sum(len(v) for v in wd.values()) == 41
    # One tenant's two sites share a lane, in their original order.
    home = [k for k, v in wd.items() if boards[0] in v][0]
    assert boards[40] in wd[home] and wd[home].index(boards[0]) < wd[home].index(boards[40])
    assert all(lanes[k].name == "workday" and lanes[k].delay == 0.5 for k in wd)


def test_a_slow_ats_keeps_one_lane_at_its_own_pace():
    """Workday back in the poll (2026-12-18): one lane, one request every 3 s, never split."""
    from src.ats_pipeline import slow_lanes

    from src.config import Section

    lanes = {}
    slow_lanes(lanes, Section({"workday": 3}))                      # as config.yaml gives it (not a dict)
    boards = [poller.Board("workday", f"t{i}/wd5/Ext") for i in range(40)] + \
             [poller.Board("oracle", f"o{i}/x") for i in range(20)]
    work = poller.split_by_host({"workday": boards[:40], "oracle": boards[40:]}, lanes, parallel=8, delay=0.5)
    assert work["workday"] == boards[:40] and not any(k.startswith("workday#") for k in work)
    assert lanes["workday"].delay == 3 and lanes["workday"].single
    assert any(k.startswith("oracle#") for k in work)                # the others still spread out


def test_split_by_host_with_one_lane_changes_nothing():
    work = {"workday": [poller.Board("workday", "a/wd1/x")]}
    assert poller.split_by_host(work, {}, parallel=1, delay=0.5) is work


def test_a_posting_listed_twice_is_handled_once():
    """A paged search reshuffling between pages listed one HCLTech posting
    twice; as a stranded PENDING posting it was re-sent per copy and the
    second insert failed the run (2026-11-04)."""
    known = {"a": poller.Known(NOW - timedelta(hours=2), None, None, None, poller.PENDING)}
    ledger, sent, stats = _record(_board(polled_at=NOW - timedelta(hours=1)),
                                  [_posting("a"), _posting("b"), _posting("a"), _posting("b")], known=known)
    assert sorted(sent) == ["a", "b"] and stats.requeued == 1
    assert [r["posting_id"] for r in ledger.inserts] == ["b"]


def test_upsert_scraped_inserts_a_repeated_job_id_once():
    from src.main import _upsert_scraped
    from src.state.models import AllJobs

    class _Session:
        def __init__(self):
            self.added = []

        def scalars(self, _stmt):
            return []

        def add(self, obj):
            self.added.append(obj)

        def flush(self):
            pass

    session = _Session()
    a1 = AllJobs(job_id="ats-x-1", company="A", role="R", site="ats:x", location="old")
    a2 = AllJobs(job_id="ats-x-1", company="A", role="R", site="ats:x", location="new")
    out = _upsert_scraped(session, [a1, a2])
    assert session.added == [a1] and out == [a1, a1] and a1.location == "new"


# --- unchanged lists skip the full load (0019) -----------------------------------------

def _unchanged_ledger(board, postings, pending=(), summary=(None, None)):
    """A ledger as ``Ledger.load`` builds it for a board whose list is unchanged:
    only its PENDING rows are known, plus the tier summary."""
    key = (board.ats, board.board_id)
    known = {pid: poller.Known(NOW - timedelta(hours=2), None, None, None, poller.PENDING) for pid in pending}
    ledger = poller.Ledger(NOW, {key: known})
    ledger.unchanged, ledger.summary = {key}, {key: summary}
    return ledger


def test_the_fingerprint_is_the_lists_posting_ids_and_only_for_a_full_list():
    b = _board()
    full = poller.BoardResult(b, [_posting("2"), _posting("1"), _posting("1")])
    assert full.fp == poller.BoardResult(b, [_posting("1"), _posting("2")]).fp, "order and repeats do not matter"
    assert full.fp != poller.BoardResult(b, [_posting("1")]).fp
    assert poller.BoardResult(b, [_posting("1")], complete=False).fp is None
    assert poller.BoardResult(b, [], error="HTTP 503").fp is None


def test_a_list_matching_the_boards_fingerprint_is_unchanged():
    import dataclasses

    b0 = _board()
    b = dataclasses.replace(b0, list_fp=poller.BoardResult(b0, [_posting("1"), _posting("2")]).fp)
    assert poller.BoardResult(b, [_posting("2"), _posting("1")]).unchanged
    assert not poller.BoardResult(b, [_posting("1"), _posting("3")]).unchanged
    assert poller.BoardResult(b, [], not_modified=True).unchanged


def test_an_unchanged_list_inserts_and_closes_nothing_and_marks_every_posting_seen():
    board = _board(polled_at=NOW - timedelta(hours=1))
    ledger = _unchanged_ledger(board, ["a", "b"])
    stats = poller.PollStats()
    sent = ledger.record(poller.BoardResult(board, [_posting("a"), _posting("b"), _posting("x", location="Berlin")]),
                         _classify, baseline_hours=24, stats=stats)
    assert sent == [] and ledger.inserts == [] and ledger.closed == []
    assert sorted(ledger.seen) == [("lever", "acme", "a"), ("lever", "acme", "b")], "dropped postings are not stamped"


def test_an_unchanged_list_still_resends_a_posting_left_pending():
    board = _board(polled_at=NOW - timedelta(hours=1))
    ledger = _unchanged_ledger(board, ["a", "b"], pending=["b"])
    stats = poller.PollStats()
    sent = ledger.record(poller.BoardResult(board, [_posting("a"), _posting("b")]), _classify,
                         baseline_hours=24, stats=stats)
    assert [p.posting_id for p in sent] == ["b"] and stats.requeued == 1


def test_an_unchanged_boards_tier_comes_from_its_summary():
    board = _board(polled_at=NOW - timedelta(hours=1))
    hot = _unchanged_ledger(board, [], summary=(NOW - timedelta(days=2), None))
    assert hot.tier(poller.BoardResult(board, [_posting("a")])) == "hot"
    quiet = _unchanged_ledger(board, [], summary=(NOW - timedelta(days=30), NOW - timedelta(days=30)))
    assert quiet.tier(poller.BoardResult(board, [], not_modified=True)) == "quiet"
    active = _unchanged_ledger(board, [], summary=(None, NOW - timedelta(days=1)))
    assert active.tier(poller.BoardResult(board, [], not_modified=True)) == "active"


def test_schedule_saves_the_fingerprint_of_a_full_list_and_keeps_the_old_one_otherwise():
    board = _board(polled_at=NOW - timedelta(hours=1))
    ledger = poller.Ledger(NOW, {(board.ats, board.board_id): {}})
    full = poller.BoardResult(board, [_posting("a")])
    ledger.schedule(full)
    ledger.schedule(poller.BoardResult(board, [], error="HTTP 503"))
    ledger.schedule(poller.BoardResult(board, [_posting("a")], complete=False))
    assert [r["fp"] for r in ledger.boards] == [full.fp, None, None], "None keeps the stored one (COALESCE)"


# --- after an outage: stale boards, stranded postings, failed details (#202, #203) ---

def test_a_board_unread_for_longer_than_stale_hours_is_baselined_like_a_first_poll():
    board = _board(polled_at=NOW - timedelta(days=27))
    postings = [_posting("today", posted=NOW - timedelta(hours=3)),
                _posting("lastweek", posted=NOW - timedelta(days=5)),
                _posting("undated")]
    ledger = poller.Ledger(NOW, {(board.ats, board.board_id): _known("old")})
    stats = poller.PollStats()
    sent = ledger.record(poller.BoardResult(board, postings), _classify, baseline_hours=24, stats=stats,
                         stale_hours=48)
    assert [p.posting_id for p in sent] == ["today"]
    assert stats.stale_boards == 1 and stats.baseline == 2


def test_a_board_polled_within_stale_hours_sends_everything_new():
    board = _board(polled_at=NOW - timedelta(hours=30))
    ledger = poller.Ledger(NOW, {(board.ats, board.board_id): _known("old")})
    stats = poller.PollStats()
    sent = ledger.record(poller.BoardResult(board, [_posting("undated")]), _classify, baseline_hours=24,
                         stats=stats, stale_hours=48)
    assert [p.posting_id for p in sent] == ["undated"] and stats.stale_boards == 0


def test_a_stale_boards_stranded_pending_posting_is_still_sent_again():
    board = _board(polled_at=NOW - timedelta(days=3))
    known = {"p": poller.Known(NOW - timedelta(days=3), None, None, None, poller.PENDING)}
    ledger = poller.Ledger(NOW, {(board.ats, board.board_id): known})
    stats = poller.PollStats()
    sent = ledger.record(poller.BoardResult(board, [_posting("p")]), _classify, baseline_hours=24, stats=stats,
                         stale_hours=48)
    assert [p.posting_id for p in sent] == ["p"] and stats.requeued == 1


class _SqlSession:
    """Records text() statements; answers RETURNING with the given tries."""

    def __init__(self, tries=None):
        self.statements, self.tries = [], tries

    def execute(self, stmt, params=None):
        self.statements.append((str(stmt), params))
        tries = self.tries
        return SimpleNamespace(first=lambda: None if tries is None else (tries,), rowcount=4)


def test_a_deferred_detail_is_not_counted_as_a_try():
    session = _SqlSession(tries=1)
    assert poller.detail_failed(session, _posting("7"), counts=False, max_tries=3) is False
    assert session.statements == []  # stays PENDING, untouched


def test_a_failed_detail_counts_and_is_given_up_at_max_tries():
    session = _SqlSession(tries=2)
    assert poller.detail_failed(session, _posting("7"), counts=True, max_tries=3) is False
    assert len(session.statements) == 1 and "detail_tries + 1" in session.statements[0][0]
    session = _SqlSession(tries=3)
    assert poller.detail_failed(session, _posting("7"), counts=True, max_tries=3) is True
    sql, params = session.statements[-1]
    assert "skipped = 'no_description'" in sql and "status = NULL" in sql
    assert params == {"a": "lever", "b": "acme", "p": "7"}


def test_retire_pending_stops_closed_and_old_postings_being_resent():
    session = _SqlSession()
    assert poller.retire_pending(session, now=NOW, max_age_days=2) == 4
    sql, params = session.statements[0]
    assert "closed_at IS NOT NULL OR first_seen_at < :oldest" in sql
    assert params["oldest"] == NOW - timedelta(days=2)


def test_ats_index_reads_only_rows_newer_than_those_it_holds(tmp_path):
    """#201: the JobSpy/Easy Apply runs kept re-reading 30 days of ATS jobs."""
    class _S:
        def __init__(self, rows):
            self.rows, self.since = rows, []

        def execute(self, stmt):
            self.since.append(stmt.compile().params["scraped_at_1"])
            cut = self.since[-1]
            return SimpleNamespace(all=lambda: [r for r in self.rows if r[3] >= cut])

    cache = tmp_path / "ats_index.json"
    old = ("greenhouse-acme-1", "Acme", "Backend Engineer", NOW - timedelta(days=40))
    a = ("greenhouse-acme-2", "Acme Technologies", "Data Analyst", NOW - timedelta(days=2))
    b = ("lever-zeta-3", "Zeta", "SRE", NOW - timedelta(hours=1))
    s = _S([old, a])
    index = poller.ats_index(s, NOW, 30, cache=cache)
    assert index == {"acme": [("greenhouse-acme-2", "Data Analyst")]}
    assert s.since[0] == NOW - timedelta(days=30)
    s.rows.append(b)
    later = NOW + timedelta(hours=2)
    index = poller.ats_index(s, later, 30, cache=cache)
    # Only rows from the newest held (a) less the overlap were read again.
    assert s.since[1] == a[3] - poller.ATS_INDEX_OVERLAP
    assert index == {"acme": [("greenhouse-acme-2", "Data Analyst")], "zeta": [("lever-zeta-3", "SRE")]}
    assert poller.ats_index(_S([a, b]), later, 30, cache=None) == index


def test_prune_forgets_closed_skipped_postings_sooner():
    """#201 storage: skipped postings are 95% of the ledger; once closed they
    go after 7 days, sent-on ones after 60 (the requisition dedupe's window)."""
    from unittest.mock import MagicMock

    from sqlalchemy.dialects import postgresql

    session = MagicMock()
    session.execute.return_value.rowcount = 3
    now = datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert poller.prune(session, now=now, days=60, skipped_days=7) == 3
    stmt = session.execute.call_args[0][0]
    sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "DELETE FROM ats_postings" in sql
    assert "closed_at < '2026-10-04" in sql
    assert "skipped IS NOT NULL AND ats_postings.closed_at < '2026-11-26" in sql


def test_job_id_and_first_seen_indexes_cover_sent_on_postings_only():
    from src.state.models import AtsPosting

    idx = {i.name: i for i in AtsPosting.__table__.indexes}
    for name in ("ix_ats_postings_job_id", "ix_ats_postings_first_seen"):
        assert str(idx[name].dialect_options["postgresql"]["where"]) == "skipped IS NULL"
