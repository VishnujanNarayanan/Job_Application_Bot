"""Workday through a real browser page (#343, #381): the transport, with a fake page."""
from __future__ import annotations

import threading

import pytest
import requests

from src.scraper import ats, ats_poller
from src.scraper.browser_http import BrowserHttp, Response, workday_page


class FakeResp:
    def __init__(self, status):
        self.status = status
        self.headers = {"etag": "x"}


class FakePage:
    """Records where it stood and what it fetched; answers like Workday."""

    def __init__(self, page_status=200, api=(200, '{"total": 3}', None)):
        self.page_status = page_status
        self.api = api
        self.visits: list[str] = []
        self.fetches: list[tuple] = []
        self.threads: set[str] = set()

    landed: str | None = None  # where a goto ends up; None = where it was sent
    url = ""

    def goto(self, url, **_kw):
        self.threads.add(threading.current_thread().name)
        self.visits.append(url)
        self.url = self.landed or url
        return FakeResp(self.page_status)

    def content(self):
        return "<html>careers</html>"

    def evaluate(self, _js, args):
        self.threads.add(threading.current_thread().name)
        self.fetches.append(tuple(args[:3]))
        return list(self.api)


def _http(page) -> BrowserHttp:
    closed = []
    http = BrowserHttp(start=lambda: (page, lambda: closed.append(True)))
    http.closed = closed
    return http


BOARD = "acme/wd5/AcmeCareers"


def test_workday_page_for_an_api_call():
    assert workday_page("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs") == \
        "https://acme.wd5.myworkdayjobs.com/AcmeCareers"
    assert workday_page("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/job/India/x_JR1") == \
        "https://acme.wd5.myworkdayjobs.com/AcmeCareers"
    assert workday_page("https://wd1.myworkdaysite.com/wday/cxs/wf/WellsFargoJobs/jobs") == \
        "https://wd1.myworkdaysite.com/recruiting/wf/WellsFargoJobs"
    # The poller's own URLs map back to the board's public page.
    assert workday_page(ats.list_url("workday", BOARD)) == ats.workday_public_base(BOARD)
    assert workday_page("https://acme.wd5.myworkdayjobs.com/AcmeCareers") == \
        "https://acme.wd5.myworkdayjobs.com/AcmeCareers"


def test_a_post_is_fetched_from_the_boards_own_page_once_per_board():
    page = FakePage()
    http = _http(page)
    url = ats.list_url("workday", BOARD)
    r1 = http.post(url, timeout=5, json=ats.workday_search())
    r2 = http.post(url, timeout=5, json=ats.workday_search(offset=20))
    http.close()
    assert (r1.status_code, r1.text) == (200, '{"total": 3}')
    assert r2.status_code == 200
    assert page.visits == [ats.workday_public_base(BOARD)]          # stood on the board once
    assert [f[1] for f in page.fetches] == ["POST", "POST"]
    assert '"offset": 20' in page.fetches[1][2]
    assert page.threads == {"browser-http"}                           # one thread owns the browser
    assert http.closed == [True]


def test_a_429_on_the_page_itself_is_a_429_and_nothing_is_fetched():
    page = FakePage(page_status=429)
    http = _http(page)
    r = http.post(ats.list_url("workday", BOARD), timeout=5, json=ats.workday_search())
    http.close()
    assert r.status_code == 429 and page.fetches == []


def test_a_page_get_returns_the_page():
    page = FakePage()
    http = _http(page)
    r = http.get("https://acme.wd5.myworkdayjobs.com/AcmeCareers", timeout=5)
    http.close()
    assert (r.status_code, r.text) == (200, "<html>careers</html>") and page.fetches == []


def test_a_browser_that_does_not_start_fails_as_a_network_error():
    def boom():
        raise RuntimeError("no Edge here")

    http = BrowserHttp(start=boom)
    with pytest.raises(requests.ConnectionError):
        http.get("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs")
    http.close()
    # ...which the lane reads as -1, like any network error.
    lane = ats_poller.Lane("workday", 0.0, sleep=lambda _s: None, get=http.get, post=http.post)
    assert lane.get("https://acme.wd5.myworkdayjobs.com/AcmeCareers", patient=False)[0] == -1
    http.close()


def test_calls_from_other_threads_are_handed_to_the_browser_thread():
    page = FakePage()
    http = _http(page)
    out = []
    ts = [threading.Thread(target=lambda: out.append(http.post(ats.list_url("workday", BOARD), timeout=5,
                                                                json=ats.workday_search()).status_code))
          for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    http.close()
    assert out == [200, 200, 200] and page.threads == {"browser-http"}


def test_pipeline_puts_the_browser_under_the_listed_lanes_only():
    from src import ats_pipeline

    made = []

    def make():
        h = BrowserHttp(start=lambda: (FakePage(), lambda: None))
        made.append(h)
        return h

    lanes: dict = {}
    ats_pipeline.slow_lanes(lanes, {"workday": 3})
    ats_pipeline.browser_lanes(lanes, ["workday"], make=make)
    lane = lanes["workday"]
    assert lane.delay == 3.0 and lane.single                  # pacing kept
    assert lane._post == made[0].post and lane._get == made[0].get and lane.browser
    assert "greenhouse" not in lanes
    # The lane reads a board through it, paced and 429-checked as before.
    status, body, _etag = lane.fetch(ats.list_url("workday", BOARD), body=ats.workday_search())
    assert status == 200 and '"total"' in body
    made[0].close()


def test_config_reads_workday_through_the_browser():
    from src.config import Settings

    a = Settings().get("ats_poll")
    assert list(a.get("browser")) == ["workday"]
    assert "workday" in list(a.get("atses"))


def test_response_shape():
    r = Response(200, "x", {"ETag": "e"})
    assert r.headers.get("ETag") == "e"


@pytest.mark.parametrize("landed, status", [
    ("https://www.workday.com/en-us/company/careers.html", 404),
    ("https://static.community.workday.com/maintenance-page.html", 503),
])
def test_a_page_sent_off_the_site_answers_no_board_or_down_and_fetches_nothing(landed, status):
    """Run 2026-12-21: the made-up canary tenant's page left the site and the fetch from there
    failed ("Failed to fetch"), so the canary skipped Workday. Maintenance is "down", never gone."""
    page = FakePage()
    page.landed = landed
    http = _http(page)
    r = http.post(ats.list_url("workday", BOARD), timeout=5, json=ats.workday_search())
    http.close()
    assert r.status_code == status and page.fetches == []


def test_the_workday_canary_asks_twice_on_a_first_429():
    from tests.test_workday import _lane

    lane, http = _lane((429, ""), (422, ""))
    assert ats_poller.canary_ok(lane) and len(http.calls) == 2
    lane, http = _lane((429, ""), (429, ""))
    assert not ats_poller.canary_ok(lane) and len(http.calls) == 2


def test_the_browser_lanes_canary_asks_a_real_board_and_wants_its_job_list():
    """Through a browser a made-up tenant lands on Workday's maintenance page, the same as an
    outage (run 2026-12-21), so the browser lane asks Workday's own careers board instead."""
    page = FakePage(api=(200, '{"total": 40, "jobPostings": []}', None))
    http = _http(page)
    lane = ats_poller.Lane("workday", 0.0, sleep=lambda _s: None, get=http.get, post=http.post)
    lane.browser = True
    assert ats_poller.canary_ok(lane)
    assert page.visits == [ats.workday_public_base(ats_poller.WORKDAY_REAL_CANARY)]
    http.close()
    down = FakePage()
    down.landed = "https://community.workday.com/maintenance-page"
    http = _http(down)
    lane = ats_poller.Lane("workday", 0.0, sleep=lambda _s: None, get=http.get, post=http.post)
    lane.browser = True
    assert not ats_poller.canary_ok(lane)
    http.close()


def _browser_lane(*answers):
    from tests.test_workday import FakeHttp

    http = FakeHttp(*answers)
    slept = []
    lane = ats_poller.Lane("workday", 0.0, sleep=slept.append, get=http, post=http)
    lane.browser = True
    return lane, slept


def test_a_browser_lane_goes_on_through_scattered_429s():
    """Runner probe 2026-12-21: 3 scattered 429s in 23 requests stopped the lane after 7 of 30
    boards. The operator (2026-12-22): stop only when Edge is really blocked."""
    lane, slept = _browser_lane((429, ""), (200, "a"), (429, ""), (200, "b"), (429, ""), (429, ""), (200, "c"))
    url = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs"
    assert [lane.get(url)[1] for _ in range(3)] == ["a", "b", "c"]
    assert lane.throttled == 4 and lane.streak == 0
    pauses = [x for x in slept if x >= 5]                 # the lane's 1 s pacing aside
    assert pauses == [ats_poller.BROWSER_PAUSE_S] * 4     # short waits, not 120 s / 600 s


def test_a_browser_lane_stops_on_429s_in_a_row():
    lane, slept = _browser_lane(*[(429, "")] * ats_poller.BROWSER_STOP_AFTER)
    with pytest.raises(ats_poller.LaneStopped):
        lane.get("https://acme.wd5.myworkdayjobs.com/AcmeCareers")
    assert [x for x in slept if x >= 5] == [ats_poller.BROWSER_PAUSE_S] * (ats_poller.BROWSER_STOP_AFTER - 1)


def test_a_plain_lane_keeps_the_old_429_rule():
    from tests.test_workday import FakeHttp

    http = FakeHttp((429, ""), (200, "a"), (429, ""), (200, "b"), (429, ""))
    slept = []
    lane = ats_poller.Lane("greenhouse", 0.0, sleep=slept.append, get=http, post=http)
    assert lane.get("u")[1] == "a" and lane.get("u")[1] == "b"
    with pytest.raises(ats_poller.LaneStopped):
        lane.get("u")
    assert [x for x in slept if x >= 5] == list(ats_poller.PAUSES)


def test_an_ats_can_have_a_list_window_of_its_own():
    """Workday gets 40 minutes (operator, 2026-12-22); the others keep the common window."""
    from src import ats_pipeline
    from src.config import Settings

    assert ats_pipeline.list_budgets(Settings().get("ats_poll").get("time_budget_minutes_by_ats")) == {"workday": 2400.0}
    clock = [0.0]

    def fn(_lane, item):
        clock[0] += 60  # each item takes a minute
        return item

    lanes = {"workday#0": ats_poller.Lane("workday", 0), "greenhouse": ats_poller.Lane("greenhouse", 0)}
    work = {"workday#0": list(range(10)), "greenhouse": list(range(10))}
    import src.scraper.ats_poller as mod
    real = mod.time.monotonic
    mod.time.monotonic = lambda: clock[0]
    try:
        # One lane at a time, so the shared fake clock is only this lane's.
        a = mod.run_lanes(lanes, {"greenhouse": work["greenhouse"]}, fn, 3 * 60, budgets={"workday": 6 * 60})
        clock[0] = 0.0
        b = mod.run_lanes(lanes, {"workday#0": work["workday#0"]}, fn, 3 * 60, budgets={"workday": 6 * 60})
    finally:
        mod.time.monotonic = real
    assert len(a) == 4 and len(b) == 7   # reached while the clock was within each window
