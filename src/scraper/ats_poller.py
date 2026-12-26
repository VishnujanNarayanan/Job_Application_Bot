"""Layer 2 — fetching ATS job boards on a schedule (#97).

Transport and bookkeeping only; what to keep is decided by the caller
(``src.ats_pipeline``):

- :func:`due_boards`: boards marked ``poll`` whose ``next_poll_at`` has come,
  oldest first.
- :func:`fetch_lists` / :func:`fetch_details`: one paced lane per ATS.
- :class:`Ledger`: ``ats_postings`` bookkeeping (seen, closed, first-poll
  baseline) and each board's tier and next poll time, in memory, written in
  bulk.

Pacing (hard rule #4): one lane per ATS, one request at a time, ``delay``
seconds apart (0.5 s, #111). A 429 slows that lane to one request a second
for the rest of the run and pauses it for 2 minutes, a second one for 10, and
a third stops it for the run. Lanes run in parallel, so no ATS sees more than
two requests a second. A lane stops starting boards once its time budget is
spent; the boards not reached stay due and go first next run.

What a response may change: only a 200 with the expected JSON marks postings
closed. A 304 (the board's ETag sent as If-None-Match, #112) means the list is
unchanged: nothing is recorded or closed, and the board is scheduled by its
tier as after a 200. 429 / 403 / 5xx / anything else changes nothing and the board is
retried in an hour. A 404 / 410 means the board is gone: retried after a day,
and after three in a row it stops being polled (``poll_error`` says why, for
a human to check); its postings are not closed. A board that suddenly lists
nothing is held open once and closed only if it is still empty next poll.
Each run starts with a canary per ATS (a board that cannot exist): anything
but the usual "no such board" answer means the ATS is throttling us, and it
is skipped for the run.

Tiers: ``hot`` (a posting sent on in the last 7 days, or the measurement saw
fitting jobs), ``active`` (anything posted in the last 7 days), ``quiet``
(nothing). Each tier has its own interval (``ats_poll.tier_hours``, and
``tier_hours_by_ats`` for an ATS with its own). Workday's lists are read by
several machines before the run (:mod:`src.scraper.shared_lists`).
"""

from __future__ import annotations

import hashlib

import difflib
import re
import threading
import time
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import structlog

from src.scraper import ats

log = structlog.get_logger(__name__)

UA = "Mozilla/5.0 (job-application-bot; personal use)"
PAUSES = (120, 600)  # seconds after the 1st and 2nd 429; the 3rd stops the lane
# A browser lane (ats_poll.browser) is throttled now and then, not blocked (runner probe,
# 2026-12-21: 3 scattered 429s in 23 requests stopped it after 7 boards under PAUSES). It waits
# a little and asks again, and stops only when that many 429s come in a row (operator, 2026-12-22).
BROWSER_PAUSE_S = 30
BROWSER_STOP_AFTER = 3
SAFE_DELAY = 1.0  # a lane's delay after any 429
TIMEOUT = 40
TIER_HOURS = {"hot": 1.0, "active": 3.0, "quiet": 12.0}
# A board whose fetch failed is retried after this long.
RETRY_HOURS = 1.0
# 404 / 410: the board is gone. Retried after GONE_HOURS; polling stops after
# GONE_LIMIT in a row.
# Workday answers 422 for a tenant that does not exist (checked 2026-11-02).
GONE = ("HTTP 404", "HTTP 410", "HTTP 422")
GONE_HOURS = 24.0
GONE_LIMIT = 3
# poll_error of a board held open after it suddenly listed nothing.
EMPTY_ONCE = "empty list (held open once)"
# A board id no ATS can have, asked for at the start of each run.
CANARY = "zzqx-no-such-board-7f3k"
# Oracle's canary is a real site: Oracle's own careers site.
ORACLE_CANARY = "eeho.fa.us2.oraclecloud.com/CX_45001"
WORKDAY_CANARY_RETRY_S = 30  # wait before asking the Workday canary a second time after a 429
# The browser lane's Workday canary: a real, stable board (Workday's own careers site).
WORKDAY_REAL_CANARY = "workday/wd5/Workday"


class LaneStopped(Exception):
    """Too many 429s: this ATS is left alone for the rest of the run."""


class Lane:
    """One ATS's paced HTTP client."""

    def __init__(self, name: str, delay: float, sleep=time.sleep, get=None, post=None):
        self.name = name
        self.delay = delay
        self.sleep = sleep
        self.requests = 0
        # Characters of response body read, to show what 304s save (#112).
        self.bytes = 0
        self.throttled = 0
        self.streak = 0  # 429s in a row; any other answer resets it
        # The last answer's status (-1: network error), for the canary's log line (#381).
        self.last_status: int | None = None
        self._last = 0.0
        # One lane only, never split across hosts (``ats_poll.slow``: Workday, 2026-12-18).
        self.single = False
        # Requests made from a real browser page (``ats_poll.browser``, #343/#381).
        self.browser = False
        # Workday: each board's India filter from an earlier run, and the ones found in this one
        # (src/scraper/shared_lists.py). A known filter saves the board its first request.
        self.filters: dict[str, dict] = {}
        self.new_filters: dict[str, dict] = {}
        if get is None or post is None:
            session = requests.Session()
            session.headers["User-Agent"] = UA
            get = get or session.get
            post = post or session.post
        self._get = get
        # Workday's job search is a POST with a JSON body (#103).
        self._post = post

    def get(self, url: str, *, patient: bool = True) -> tuple[int, str]:
        """(status, body); status -1 on a network error. ``patient=False``
        returns a 429 instead of pausing and retrying."""
        status, body, _etag = self.fetch(url, patient=patient)
        return status, body

    def fetch(self, url: str, *, patient: bool = True, etag: str | None = None,
              body: dict | None = None) -> tuple[int, str, str | None]:
        """:meth:`get`, plus the response's ETag. ``etag`` is sent as
        If-None-Match: a 304 with an empty body means nothing changed.
        ``body`` makes it a JSON POST (Workday), paced and retried the same."""
        extra = {"headers": {"If-None-Match": etag}} if etag else {}
        send = self._get
        if body is not None:
            send = self._post
            extra = {"json": body, "headers": {"Accept": "application/json"}}
        while True:
            wait = self._last + self.delay - time.monotonic()
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            try:
                r = send(url, timeout=TIMEOUT, **extra)
                status, body = r.status_code, r.text
            except requests.RequestException:
                self.last_status = -1
                return -1, "", None
            self.last_status = status
            self.bytes += len(body)
            if status != 429:
                self.streak = 0
                return status, body, (getattr(r, "headers", None) or {}).get("ETag")
            self.throttled += 1
            self.streak += 1
            self.delay = max(self.delay, SAFE_DELAY)
            if not patient:
                return status, body, None
            if self.browser:
                if self.streak >= BROWSER_STOP_AFTER:
                    raise LaneStopped(self.name)
                log.warning("ats_throttled", ats=self.name, pause_s=BROWSER_PAUSE_S, in_a_row=self.streak)
                self.sleep(BROWSER_PAUSE_S)
                continue
            if self.throttled > len(PAUSES):
                raise LaneStopped(self.name)
            log.warning("ats_throttled", ats=self.name, pause_s=PAUSES[self.throttled - 1])
            self.sleep(PAUSES[self.throttled - 1])


@dataclass(frozen=True)
class Board:
    """What the poll needs of an ``ats_boards`` row, as plain values: the
    fetch threads must not touch ORM objects, which load lazily through the
    session."""
    ats: str
    board_id: str
    name: str | None = None
    company_key: str | None = None
    polled_at: datetime | None = None
    # Seeds for the first tier, from the measurement.
    fits_7d: int | None = None
    target_posted_7d: int | None = None
    tier: str | None = None
    # The last poll's error: counts 404s in a row, and marks a board held
    # open after an empty list.
    poll_error: str | None = None
    # The list's ETag from the last poll, sent as If-None-Match (#112).
    etag: str | None = None
    # Fingerprint of the last complete list's posting ids (0019).
    list_fp: str | None = None

    @classmethod
    def of(cls, row) -> "Board":
        return cls(row.ats, row.board_id, row.board_name or row.company, row.company_key,
                   row.polled_at, row.fits_7d, row.target_posted_7d, row.tier, row.poll_error,
                   row.etag, getattr(row, "list_fp", None))

    @property
    def gone_count(self) -> int:
        """404 / 410s in a row so far, read from ``poll_error``."""
        e = self.poll_error or ""
        if not e.startswith(GONE):
            return 0
        match = re.search(r"gone x(\d+)", e)
        return int(match.group(1)) if match else 1

    @property
    def priority(self) -> str:
        """The tier it is polled in: a board never polled is hot when the
        measurement saw fitting jobs on it, else "new"."""
        if self.tier:
            return self.tier
        return "hot" if (self.fits_7d or 0) > 0 or (self.target_posted_7d or 0) > 0 else "new"


@dataclass
class BoardResult:
    board: Board
    postings: list = field(default_factory=list)
    # False when the list was cut short (SmartRecruiters page cap), so
    # absence from it does not mean closed.
    complete: bool = True
    error: str | None = None
    # Listed nothing although postings were open: held open this once.
    held_empty: bool = False
    # 304: the list is as it was at the last poll, so there is nothing to
    # record or close (#112). ``etag`` is the new list's, to send next time.
    not_modified: bool = False
    etag: str | None = None

    @property
    def fp(self) -> str | None:
        """The list's fingerprint: a hash of its posting ids, or None when the
        list was not read in full."""
        if not self.complete or self.error or self.not_modified:
            return None
        ids = sorted({p.posting_id for p in self.postings})
        return hashlib.sha1("\n".join(ids).encode()).hexdigest()

    @property
    def unchanged(self) -> bool:
        """The list is the one recorded last time: a 304, or a complete list
        whose fingerprint matches the board's."""
        if self.not_modified:
            return True
        return bool(self.board.list_fp) and self.fp == self.board.list_fp


# --- Fetching ------------------------------------------------------------------------

#: Polling order within a run (#110): hot boards always go first, so a run
#: that hits its time budget still reaches them; then boards never polled,
#: then active, then quiet. Within a tier, the longest overdue first.
PRIORITY = {"hot": 0, "new": 1, "active": 2, "quiet": 3}


def due_boards(session, now: datetime, atses, *, pending: bool = False) -> list[Board]:
    """Boards to poll now, hot first, then by how long they have been due.
    ``pending``: also boards with a posting still waiting to be sent on, which
    :func:`requeue_pending` makes due only once the run itself starts."""
    from sqlalchemy import or_, select, tuple_

    from src.state.models import AtsBoard, AtsPosting

    due = [AtsBoard.next_poll_at.is_(None), AtsBoard.next_poll_at <= now]
    if pending:
        due.append(tuple_(AtsBoard.ats, AtsBoard.board_id).in_(
            select(AtsPosting.ats, AtsPosting.board_id).where(AtsPosting.status == PENDING)))

    # Only the columns Board.of reads: whole rows were ~2.5 MB of transfer a
    # run, two thirds of it locations and jobs_url, which polling never uses.
    rows = session.execute(
        select(AtsBoard.ats, AtsBoard.board_id, AtsBoard.board_name, AtsBoard.company, AtsBoard.company_key,
               AtsBoard.polled_at, AtsBoard.fits_7d, AtsBoard.target_posted_7d, AtsBoard.tier,
               AtsBoard.poll_error, AtsBoard.etag, AtsBoard.list_fp)
        .where(AtsBoard.poll.is_(True), AtsBoard.ats.in_(list(atses)))
        .where(or_(*due))
        .order_by(AtsBoard.next_poll_at.asc().nullsfirst(), AtsBoard.polled_at.asc().nullsfirst())
    )
    boards = [Board.of(r) for r in rows]
    # Stable sort: the overdue order from the query is kept within a tier.
    return sorted(boards, key=lambda b: PRIORITY[b.priority])


def fetch_board(lane: Lane, board: Board, *, sr_max_pages: int = 30) -> BoardResult:
    """One board's postings. Never raises except LaneStopped."""
    res = BoardResult(board)
    try:
        if board.ats == "workday":
            return _fetch_workday(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "eightfold":
            return _fetch_eightfold(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "oracle":
            return _fetch_oracle(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "amazon":
            return _fetch_amazon(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "goldman":
            return _fetch_goldman(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "apple":
            return _fetch_apple(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "phenom":
            return _fetch_phenom(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "avature":
            return _fetch_avature(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "successfactors":
            return _fetch_successfactors(lane, board, res, max_pages=sr_max_pages)
        if board.ats == "keka":
            return _fetch_keka(lane, board, res)
        if board.ats == "smartrecruiters":
            # India through the country filter, all pages. SmartRecruiters
            # boards can hold thousands of jobs, most of them elsewhere.
            # Only a board that fits on one page keeps an ETag: a change on a
            # later page would not show in the first page's.
            offset = 0
            for page in range(sr_max_pages):
                status, body, etag = lane.fetch(ats.list_url(board.ats, board.board_id, country="in", offset=offset),
                                                etag=board.etag if page == 0 else None)
                if status == 304 and page == 0 and board.etag:
                    res.not_modified = True
                    return res
                if status != 200:
                    res.error = f"HTTP {status}"
                    return res
                res.postings += ats.parse_list(board.ats, board.board_id, body)
                offset += ats.SR_PAGE
                if offset >= ats.sr_total(body):
                    res.etag = etag if page == 0 else None
                    break
            else:
                res.complete = False
        else:
            status, body, etag = lane.fetch(ats.list_url(board.ats, board.board_id), etag=board.etag)
            if status == 304 and board.etag:
                res.not_modified = True
                return res
            # A BambooHR company that left redirects to bamboohr.com's home page.
            if board.ats == "bamboohr" and status == 200 and not body.lstrip().startswith("{"):
                status = 404
            if status != 200:
                res.error = f"HTTP {status}"
                return res
            res.postings = ats.parse_list(board.ats, board.board_id, body)
            res.etag = etag
    except LaneStopped:
        raise
    except Exception as exc:  # noqa: BLE001 - one board must not stop the run
        res.error = f"{type(exc).__name__}: {exc}"[:300]
    return res


def _fetch_workday(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Workday (#103): an unfiltered first page for the India facet ids, then
    the India-filtered pages. No India facet = no India postings (a complete,
    empty list). POSTs carry no ETag, so every poll reads the list.

    A filter known from an earlier run (``lane.filters``) saves the first
    page. It is believed only when it lists something: an error or an empty
    list reads the board from the start, so an old filter closes no job."""
    import json

    url = ats.list_url("workday", board.board_id)
    known = (lane.filters.get(board.board_id) or {}).get("facets")
    if known:
        _workday_pages(lane, board, res, url, known, max_pages)
        if res.postings and not res.error:
            return res
        res.postings, res.error, res.complete = [], None, True
    status, body, _ = lane.fetch(url, body=ats.workday_search())
    if status != 200:
        res.error = f"HTTP {status}"
        return res
    data = json.loads(body)
    facets = ats.workday_india_facets(data)
    if not facets:
        return res
    if ats.workday_india_facets(data, country_only=True):
        lane.new_filters[board.board_id] = {"facets": facets, "at": datetime.now(timezone.utc).isoformat()}
    return _workday_pages(lane, board, res, url, facets, max_pages)


def _workday_pages(lane: Lane, board: Board, res: BoardResult, url: str, facets: dict, max_pages: int) -> BoardResult:
    """The India-filtered pages of a Workday board, into ``res``."""
    import json

    offset, total = 0, None
    for _page in range(max_pages):
        status, body, _ = lane.fetch(url, body=ats.workday_search(offset, facets))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        data = json.loads(body)
        # Later pages often report total 0: the first one's count stands.
        total = total if total is not None else int(data.get("total") or 0)
        page = ats.parse_list("workday", board.board_id, body)
        res.postings += page
        offset += ats.WORKDAY_PAGE
        if offset >= total or not page:
            break
    else:
        res.complete = False
    return res


def _fetch_oracle(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Oracle HCM (#160): one call for the India location id, then the
    India-filtered pages of 25. No India facet = no India postings."""
    import json

    status, body, _ = lane.fetch(ats.oracle_search_url(board.board_id, limit=1))
    if status != 200:
        res.error = f"HTTP {status}"
        return res
    india = ats.oracle_india_location(json.loads(body))
    if india is None:
        return res
    offset, total = 0, None
    for _page in range(max_pages):
        status, body, _ = lane.fetch(ats.oracle_search_url(board.board_id, offset=offset, location_id=india))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        data = json.loads(body)
        total = total if total is not None else ats.oracle_total(data)
        page = ats.parse_list("oracle", board.board_id, body)
        res.postings += page
        offset += ats.ORACLE_PAGE
        if offset >= total or not page:
            break
    else:
        res.complete = False
    return res


def _fetch_goldman(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Goldman Sachs (#161): India-filtered GraphQL pages until totalCount."""
    import json

    total = None
    for page in range(max_pages):
        status, body, _ = lane.fetch(ats.list_url("goldman", board.board_id), body=ats.goldman_search(page))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        data = json.loads(body)
        total = total if total is not None else ats.goldman_total(data)
        rows = ats.parse_list("goldman", board.board_id, body)
        res.postings += rows
        if not rows or len(res.postings) >= total:
            break
    else:
        res.complete = False
    return res


def _fetch_apple(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Apple (#361): every India page. A role in two cities is two rows: one posting, both places."""
    by_id: dict[str, ats.Posting] = {}
    read, total = 0, None
    for page in range(max_pages):
        status, body = lane.get(ats.list_url("apple", board.board_id, offset=page * ats.APPLE_PAGE))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        total = total if total is not None else ats.apple_total(body)
        rows = ats.parse_list("apple", board.board_id, body)
        read += len(rows)
        for p in rows:
            seen = by_id.setdefault(p.posting_id, p)
            if seen is not p and p.location not in seen.location.split(" / "):
                seen.location += f" / {p.location}"
        if not rows or read >= total:
            break
    else:
        res.complete = False
    res.postings = list(by_id.values())
    return res


def _fetch_phenom(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Phenom (#160): every India page (the search ignores date order)."""
    import json

    offset, total = 0, None
    for _page in range(max_pages):
        status, body, _ = lane.fetch(ats.list_url("phenom", board.board_id), body=ats.phenom_search(board.board_id, offset))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        data = json.loads(body)
        total = total if total is not None else ats.phenom_total(data)
        page = ats.parse_list("phenom", board.board_id, body)
        res.postings += page
        offset += len(page)
        if not page or offset >= total:
            break
    else:
        res.complete = False
    return res


def _fetch_avature(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Avature (#160): the search pages, newest first, 10 a page; India by the
    location text in each result. Pages are capped, so never complete."""
    seen: set[str] = set()
    for page in range(max_pages):
        status, body, _ = lane.fetch(ats.list_url("avature", board.board_id, offset=page * ats.AVATURE_PAGE))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        rows = [p for p in ats.parse_list("avature", board.board_id, body) if p.posting_id not in seen]
        if not rows:
            break
        seen.update(p.posting_id for p in rows)
        res.postings += [p for p in rows if ats.place(p) != "elsewhere"]
    res.complete = False
    return res


def _fetch_successfactors(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """SuccessFactors career site (#160): the JSON search newest first, until
    postings are older than a week or the page cap. Wipro alone lists 5,454
    India jobs, so the full list is never read; the list is therefore never
    complete (nothing is closed from it)."""
    import json

    oldest = datetime.now(timezone.utc) - timedelta(days=7)
    for page in range(max_pages):
        status, body, _ = lane.fetch(ats.list_url("successfactors", board.board_id), body=ats.sf_search_body(page))
        if status == 401 and page == 0:   # a classic site: the JSON search is off (#371)
            return _fetch_sf_classic(lane, board, res, max_pages=max_pages)
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        rows = ats.parse_list("successfactors", board.board_id, body)
        res.postings += [p for p in rows if p.country == "IN" or ats.place(p) != "elsewhere"]
        dated = [p.posted_at for p in rows if p.posted_at]
        # Newest first: once a page reaches postings older than a week, stop.
        if not rows or (dated and min(dated) < oldest) or (page + 1) * ats.SF_PAGE >= ats.sf_total(json.loads(body)):
            break
    res.complete = False
    return res


SF_CLASSIC_UNDATED_PAGES = 8   # a site with no dates (EY): its newest 200 India jobs


def _fetch_sf_classic(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """A classic SuccessFactors career site (#371): the HTML search for India,
    newest first, until postings are older than a week, the total, or the page
    cap (8 pages when the site shows no dates). Never complete, like the JSON one."""
    oldest = datetime.now(timezone.utc) - timedelta(days=7)
    start = 0
    for page in range(max_pages):
        status, body = lane.get(ats.sf_classic_url(board.board_id, start))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        rows = ats.parse_sf_classic(board.board_id, body)
        if page == 0 and not rows and "jobTitle-link" not in body and "data-row" not in body:
            res.error = "not a SuccessFactors search page"
            return res
        res.postings += [p for p in rows if p.country == "IN" or ats.place(p) != "elsewhere"]
        dated = [p.posted_at for p in rows if p.posted_at]
        start += len(rows)
        if (not rows or (dated and min(dated) < oldest) or start >= ats.sf_classic_total(body)
                or (not dated and page + 1 >= SF_CLASSIC_UNDATED_PAGES)):
            break
    res.complete = False
    return res


def _fetch_keka(lane: Lane, board: Board, res: BoardResult) -> BoardResult:
    """Keka (#160): the careers page for the org id, then the active jobs.
    A tenant that does not exist redirects to TenantNotFound.html."""
    status, page, _ = lane.fetch(ats.list_url("keka", board.board_id))
    if status != 200:
        res.error = f"HTTP {status}"
        return res
    org = ats.keka_org_id(page)
    if org is None:
        res.error = "HTTP 404"
        return res
    status, body, _ = lane.fetch(ats.keka_jobs_url(board.board_id, org))
    if status != 200:
        res.error = f"HTTP {status}"
        return res
    res.postings = ats.parse_list("keka", board.board_id, body)
    return res


def _fetch_amazon(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Amazon's own site (#161): India, 100 a page until ``hits``."""
    import json

    offset, total = 0, None
    for _page in range(max_pages):
        status, body, _ = lane.fetch(ats.list_url("amazon", board.board_id, offset=offset))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        data = json.loads(body)
        total = total if total is not None else int(data.get("hits") or 0)
        page = ats.parse_list("amazon", board.board_id, body)
        res.postings += page
        offset += ats.AMAZON_PAGE
        if offset >= total or not page:
            break
    else:
        res.complete = False
    return res


def _fetch_eightfold(lane: Lane, board: Board, res: BoardResult, *, max_pages: int) -> BoardResult:
    """Eightfold (#160): India-filtered pages of 10 until ``count``."""
    import json

    offset, total = 0, None
    for _page in range(max_pages):
        status, body, _ = lane.fetch(ats.list_url("eightfold", board.board_id, offset=offset))
        if status != 200:
            res.error = f"HTTP {status}"
            return res
        data = json.loads(body)
        total = total if total is not None else int(data.get("count") or 0)
        page = ats.parse_list("eightfold", board.board_id, body)
        res.postings += page
        offset += ats.EIGHTFOLD_PAGE
        if offset >= total or not page:
            break
    else:
        res.complete = False
    return res


def fetch_detail(lane: Lane, posting: ats.Posting) -> bool:
    """Add the description from the detail endpoint. False when it failed."""
    url = ats.detail_url(posting)
    if url is None:
        return True
    if posting.ats == "phenom":   # the detail is a POST to the same endpoint
        status, body, _ = lane.fetch(url, body=ats.phenom_detail_body(posting))
    else:
        status, body = lane.get(url)
    if status != 200:
        posting.detail_error = f"http_{status}"
        return False
    try:
        ats.parse_detail(posting, body)
    except (ValueError, AttributeError, TypeError) as exc:
        posting.detail_error = f"parse_error:{type(exc).__name__}"
        return False
    return True


def run_lanes(lanes: dict[str, Lane], work: dict[str, list], fn: Callable, budget_s: float | None,
              budgets: dict[str, float] | None = None) -> list:
    """``fn(lane, item)`` over each ATS's items, one thread per ATS; returns
    ``(item, result)`` pairs. Items a lane did not reach are left out.
    ``budgets``: seconds for an ATS of its own ({"workday": 2400}), else ``budget_s``."""
    out: dict[str, list] = {name: [] for name in work}
    started = time.monotonic()

    def run(name: str) -> None:
        lane = lanes[name]
        limit = (budgets or {}).get(name.split("#", 1)[0], budget_s)
        for item in work[name]:
            if limit is not None and time.monotonic() - started > limit:
                log.info("ats_lane_budget_reached", ats=name, done=len(out[name]), of=len(work[name]))
                break
            try:
                out[name].append((item, fn(lane, item)))
            except LaneStopped:
                log.error("ats_lane_stopped", ats=name, reason="429")
                break

    threads = [threading.Thread(target=run, args=(n,), daemon=True) for n in work]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [pair for name in work for pair in out[name]]


# ATSes whose every company is on its own host (tenant subdomain or pod): their
# boards can be read in parallel lanes, each company always on the same lane,
# so no host sees more than one lane's pace. Greenhouse, Lever, Ashby,
# SmartRecruiters, Workable, Rippling and Amazon answer every company from one
# API host and keep a single lane.
# Recruitee is not here: its tenants are separate hosts, but it rate-limits
# them together (2026-11-03: 429s through two whole runs with 8 lanes).
PER_HOST = frozenset({"workday", "oracle", "keka", "bamboohr", "eightfold",
                      "successfactors", "avature", "phenom"})


def _host_key(item) -> str:
    """The host a board (or posting) is fetched from, as a stable key."""
    if item.ats in ("workday", "oracle", "avature", "phenom"):
        return item.board_id.split("/", 1)[0].lower()
    return item.board_id.lower()


def split_by_host(work: dict[str, list], lanes: dict[str, Lane], *, parallel: int, delay: float) -> dict[str, list]:
    """Spread each PER_HOST ATS's items over up to ``parallel`` lanes
    ("workday#0", ...), keyed by host so one company is never read by two
    lanes at once. Order within a lane is kept (hot boards first). The first
    sweep of 539 Workday and 224 Oracle tenants through one lane each spent
    26 minutes on descriptions alone (2026-11-03)."""
    if parallel <= 1:
        return work
    out: dict[str, list] = {}
    for name, items in work.items():
        if name not in PER_HOST or (name in lanes and lanes[name].single):
            out[name] = items
            continue
        pace = lanes[name].delay if name in lanes else delay
        for item in items:
            key = f"{name}#{zlib.crc32(_host_key(item).encode()) % parallel}"
            out.setdefault(key, []).append(item)
            if key not in lanes:
                lanes[key] = Lane(name, pace)
    return out


def canary_ok(lane: Lane) -> bool:
    """Ask for a board that cannot exist. Greenhouse, Lever and Ashby answer
    404; SmartRecruiters answers 200 with nothing found (checked 2026-10-17).
    Anything else (429, 403, a 200 with jobs, a network error) means the ATS
    is not answering normally."""
    if lane.name == "workday":
        # Through a real browser (ats_poll.browser) a made-up tenant's page is sent to Workday's
        # maintenance page, the same as a real outage (run 2026-12-21): ask a real, stable board
        # instead and expect its job list, as Oracle's canary does.
        real = getattr(lane, "browser", False)
        board = WORKDAY_REAL_CANARY if real else f"{CANARY}/wd5/External"
        status, body, _ = lane.fetch(ats.list_url("workday", board), patient=False, body=ats.workday_search())
        if status == 429:
            # A fresh runner's very first Workday request is often refused, the next ones
            # answered (probes, 2026-12-21): ask once more before skipping Workday for the run.
            lane.sleep(WORKDAY_CANARY_RETRY_S)
            status, body, _ = lane.fetch(ats.list_url("workday", board), patient=False, body=ats.workday_search())
        if real:
            return status == 200 and '"jobPostings"' in body
        return status in (404, 422)
    if lane.name in ("successfactors", "avature", "phenom", "xmlfeed", "goldman", "apple"):
        # Employer-hosted sites: no shared "no such board" answer to ask for.
        return True
    if lane.name == "keka":
        # Redirected to TenantNotFound.html, which names no org (2026-11-02).
        status, body = lane.get(ats.list_url("keka", CANARY), patient=False)
        return status in (200, 404) and ats.keka_org_id(body) is None
    if lane.name == "amazon":
        # One board, no "no such board" answer: the search must just work.
        status, body = lane.get(ats.list_url("amazon", "amazon"), patient=False)
        return status == 200 and '"hits"' in body
    if lane.name == "oracle":
        # A made-up pod gave a different answer on GitHub's runners than here
        # and skipped every Oracle board for a run (2026-11-03): ask a real,
        # stable site instead and expect a normal answer.
        status, body = lane.get(ats.oracle_search_url(ORACLE_CANARY, limit=1), patient=False)
        return status == 200 and '"items"' in body
    status, body = lane.get(ats.list_url(lane.name, CANARY), patient=False)
    if lane.name == "bamboohr":
        # Redirected to bamboohr.com's home page (checked 2026-11-02).
        return status in (404, 200) and not body.lstrip().startswith("{")
    if lane.name == "eightfold":
        # No such subdomain: the connection fails (checked 2026-11-02).
        return status in (-1, 404)
    if lane.name == "smartrecruiters":
        return status == 200 and ats.sr_total(body) == 0 and '"content":[]' in body.replace(" ", "")
    return status == 404


def fetch_lists(boards: list[Board], lanes: dict[str, Lane], *, budget_s: float,
                sr_max_pages: int = 30, delay: float = 1.0, stats=None, parallel: int = 1,
                budgets: dict[str, float] | None = None) -> list[BoardResult]:
    """Each ATS's boards; an ATS whose canary fails is skipped for the run
    (its boards stay due)."""
    by_ats: dict[str, list] = {}
    for b in boards:
        by_ats.setdefault(b.ats, []).append(b)
    for name in list(by_ats):
        lanes.setdefault(name, Lane(name, delay))
        if not canary_ok(lanes[name]):
            log.error("ats_canary_failed", ats=name, boards_left_due=len(by_ats[name]),
                      status=getattr(lanes[name], "last_status", None))
            if stats is not None:
                stats.atses_skipped.append(name)
            del by_ats[name]
    work = split_by_host(by_ats, lanes, parallel=parallel, delay=delay)
    pairs = run_lanes(lanes, work, lambda lane, b: fetch_board(lane, b, sr_max_pages=sr_max_pages), budget_s,
                      budgets=budgets)
    return [res for _b, res in pairs]


def fetch_details(postings: list[ats.Posting], lanes: dict[str, Lane], *, delay: float = 1.0,
                  budget_s: float | None = None, parallel: int = 1) -> dict[str, bool]:
    """job_id -> whether the description was fetched. A posting the lanes did
    not reach within ``budget_s`` is absent (the caller leaves it PENDING, so the
    next run fetches it): the first sweep of big Workday tenants spent 26
    minutes here and the run hit the job's 58-minute limit (2026-11-03)."""
    work: dict[str, list] = {}
    for p in postings:
        work.setdefault(p.ats, []).append(p)
    for name in work:
        lanes.setdefault(name, Lane(name, delay))
    work = split_by_host(work, lanes, parallel=parallel, delay=delay)
    return {p.job_id: ok for p, ok in run_lanes(lanes, work, fetch_detail, budget_s)}


def fetch_names(boards: list[Board], lanes: dict[str, Lane], *, delay: float = 1.0,
                budget_s: float | None = None, parallel: int = 1) -> dict[tuple[str, str], str]:
    """(ats, board_id) -> the company name the board's careers page gives,
    for boards with no name yet (#182). Boards whose page names nobody are
    left out (their postings fall back to the posting's company, then the id)."""
    found: dict[tuple[str, str], str] = {}
    work: dict[str, list] = {}
    for b in boards:
        if b.name:
            continue
        known = ats.known_name(b.ats, b.board_id)   # curated: no request, and it beats the page
        if known:
            found[(b.ats, b.board_id)] = known
        elif ats.name_page_url(b.ats, b.board_id):
            work.setdefault(b.ats, []).append(b)
    if not work:
        return found
    for name in work:
        lanes.setdefault(name, Lane(name, delay))
    work = split_by_host(work, lanes, parallel=parallel, delay=delay)

    def one(lane: Lane, b: Board) -> str | None:
        status, body = lane.get(ats.name_page_url(b.ats, b.board_id))
        return ats.board_page_name(b.ats, body, b.board_id) if status == 200 else None

    found.update({(b.ats, b.board_id): n for b, n in run_lanes(lanes, work, one, budget_s) if n})
    return found


def save_names(session, names: dict[tuple[str, str], str]) -> None:
    """Write found names to ats_boards, with the company key they give, so
    each board's page is read once."""
    from sqlalchemy import update

    from src.state.models import AtsBoard

    for (a, b), name in names.items():
        session.execute(update(AtsBoard).where(AtsBoard.ats == a, AtsBoard.board_id == b)
                        .values(board_name=name, company_key=ats.key(name) or b))


# --- Bookkeeping -------------------------------------------------------------------

#: ``classify(posting)`` returns None to send a posting on, a reason to record
#: it as skipped, or DROP to neither record nor send it.
DROP = "drop"

# ats_postings.status for a posting sent on to the pipeline: PENDING once it
# passes the free filters, DONE once its job is saved to all_jobs (from there
# the backlog guarantees a verdict). A posting still PENDING at the start of a
# later run was stranded by a run that stopped in between; it is sent again.
PENDING = "pending"
DONE = "done"


@dataclass
class PollStats:
    boards: int = 0
    failed: int = 0
    postings: int = 0
    new: int = 0
    baseline: int = 0
    closed: int = 0
    skipped: dict = field(default_factory=dict)
    duplicates: int = 0
    no_description: int = 0
    requests: int = 0
    gone_stopped: int = 0
    held_empty: int = 0
    # Boards that answered 304 (unchanged), and response characters read.
    not_modified: int = 0
    bytes: int = 0
    atses_skipped: list = field(default_factory=list)
    # PENDING postings from an earlier, interrupted run that were sent again.
    requeued: int = 0
    # New postings whose description the detail budget did not reach (next run).
    details_deferred: int = 0
    # Postings that could not be turned into jobs (logged, retried next run).
    postings_failed: int = 0
    # Later copies of a requisition already seen on another board (#186).
    repeat_requisitions: int = 0
    # Boards last read more than ats_poll.stale_board_hours ago, baselined.
    stale_boards: int = 0
    # PENDING postings retired at the run's start: closed, or older than the
    # backlog window (never sent again).
    retired_pending: int = 0
    # Postings given up on after ats_poll.detail_max_tries failed fetches (#202).
    gave_up: int = 0

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


@dataclass
class Known:
    """One ``ats_postings`` row, as much of it as the bookkeeping needs."""
    first_seen_at: datetime
    skipped: str | None
    closed_at: datetime | None
    posted_at: datetime | None = None
    status: str | None = None


#: A posting a changed list names that is recorded, open and not waiting to be sent: the database
#: doesn't send such rows, and nothing here needs more of them than that.
LISTED = Known(datetime.min.replace(tzinfo=timezone.utc), "listed", None)


class Ledger:
    """Bookkeeping for one poll, in memory, written in a few bulk statements.

    It used to be several Neon round trips per board (load its postings,
    insert, flush, load the board row, a tier query): the first full sweep
    (2,695 boards, 2026-10-16) spent 21 minutes writing after a 20-minute list
    phase (#109). Now the known postings of every fetched board are loaded in
    one query (:meth:`load`), :meth:`record` and :meth:`schedule` only work
    in memory, and :meth:`flush` writes inserts, seen/closed updates and the
    boards' schedules in bulk.
    """

    def __init__(self, now: datetime, known: dict | None = None, tier_hours: dict | None = None,
                 by_ats: dict[str, dict] | None = None):
        self.now = now
        self.known: dict[tuple[str, str], dict[str, Known]] = known or {}
        self.hours = {**TIER_HOURS, **(tier_hours or {})}
        # An ATS with intervals of its own (``ats_poll.tier_hours_by_ats``).
        self.hours_by_ats = {name: {**self.hours, **own} for name, own in (by_ats or {}).items()}
        # Boards whose list is unchanged: only their PENDING rows are in
        # ``known``; ``summary`` holds (newest unskipped first_seen_at, newest
        # open posted_at) for the tier.
        self.unchanged: set[tuple[str, str]] = set()
        self.summary: dict[tuple[str, str], tuple] = {}
        # Boards whose list changed and that have postings recorded: the newest unskipped
        # first_seen_at. ``known`` then holds only what differs, and LISTED for the rest.
        self.last_sent: dict[tuple[str, str], datetime | None] = {}
        self.inserts: list[dict] = []
        self.seen: list[tuple[str, str, str]] = []
        self.closed: list[tuple[str, str, str]] = []
        self.boards: list[dict] = []
        self._sent: set[tuple[str, str]] = set()

    @classmethod
    def load(cls, session, items: list, now: datetime, tier_hours: dict | None = None,
             by_ats: dict[str, dict] | None = None) -> "Ledger":
        """Load what :meth:`record` needs. ``items`` are the fetched :class:`BoardResult`.

        A board whose list is unchanged (a 304, or the same fingerprint as its
        last complete list) needs only its PENDING rows and two dates for its
        tier, not every posting it ever listed: re-reading those every poll was
        most of the database's network transfer (0019).

        A board whose list changed sends its listed ids to the database, which
        answers with the differences only (:data:`_DIFF_SQL`). Reading every
        posting those boards ever listed was 87 % of a run's transfer, ~11 MB
        a run whether or not a job was new (24-26 December 2026). The listed ids
        the answer does not mention are known and open (:data:`LISTED`)."""
        from sqlalchemy import func, select, text, tuple_

        from src.state.models import AtsPosting

        same = {(r.board.ats, r.board.board_id) for r in items if r.unchanged}
        known: dict[tuple[str, str], dict[str, Known]] = {(r.board.ats, r.board.board_id): {} for r in items}
        cols = (AtsPosting.ats, AtsPosting.board_id, AtsPosting.posting_id, AtsPosting.first_seen_at,
                AtsPosting.skipped, AtsPosting.closed_at, AtsPosting.posted_at, AtsPosting.status)
        # A failed board is only rescheduled: nothing of it is recorded.
        changed = {(r.board.ats, r.board.board_id): {p.posting_id for p in r.postings}
                   for r in items if not r.unchanged and not r.error}
        seen_before: dict[tuple[str, str], datetime | None] = {}
        full = sorted(changed)
        for i in range(0, len(full), 500):
            chunk = full[i:i + 500]
            boards = {"ba": [k[0] for k in chunk], "bb": [k[1] for k in chunk]}
            for a, b, last_sent in session.execute(text(_SEEN_BEFORE_SQL), boards):
                seen_before[(a, b)] = last_sent
            # A board with nothing recorded has no differences to ask for.
            listed = [(a, b, pid) for a, b in chunk if (a, b) in seen_before for pid in sorted(changed[(a, b)])]
            ids = {"a": [x[0] for x in listed], "b": [x[1] for x in listed], "c": [x[2] for x in listed]}
            unknown = {listed[int(n) - 1] for (n,) in session.execute(text(_NEW_SQL), ids)
                       for n in (n or "").split(",") if n}
            for a, b, pid, first, skipped, closed, posted, status in session.execute(text(_DIFF_SQL), {**boards, **ids}):
                known[(a, b)][pid] = Known(first, skipped, closed, posted, status)
            for a, b, pid in listed:
                if (a, b, pid) not in unknown:
                    known[(a, b)].setdefault(pid, LISTED)
        keys = sorted(same)
        summary = {}
        for i in range(0, len(keys), 1000):
            chunk = keys[i:i + 1000]
            where = tuple_(AtsPosting.ats, AtsPosting.board_id).in_(chunk)
            for a, b, pid, first, skipped, closed, posted, status in session.execute(
                    select(*cols).where(where, AtsPosting.status == PENDING)):
                known[(a, b)][pid] = Known(first, skipped, closed, posted, status)
            for a, b, sent, posted in session.execute(
                    select(AtsPosting.ats, AtsPosting.board_id,
                           func.max(AtsPosting.first_seen_at).filter(AtsPosting.skipped.is_(None)),
                           func.max(AtsPosting.posted_at).filter(AtsPosting.closed_at.is_(None)))
                    .where(where).group_by(AtsPosting.ats, AtsPosting.board_id)):
                summary[(a, b)] = (sent, posted)
        ledger = cls(now, known, tier_hours, by_ats)
        ledger.unchanged, ledger.summary = same, summary
        ledger.last_sent = seen_before
        return ledger

    def record(self, res: BoardResult, classify: Callable, *, baseline_hours: float,
               stats: PollStats, stale_hours: float | None = None) -> list[ats.Posting]:
        """New postings to send on (not skipped, not a first poll's
        baseline); queues what to write.

        A board last read more than ``stale_hours`` ago is baselined like a
        first poll: after an outage (Neon locked for four weeks, #203) its
        unseen postings are weeks deep, and only the last ``baseline_hours``
        of them are worth sending on."""
        board, now = res.board, self.now
        known = self.known.setdefault((board.ats, board.board_id), {})
        if res.not_modified:
            stats.not_modified += 1
            return []
        if (board.ats, board.board_id) in self.unchanged:
            return self._record_unchanged(res, classify, known, stats)
        if (not res.postings and board.poll_error != EMPTY_ONCE
                and any(k.closed_at is None for k in known.values())):
            # Could be a glitch or quiet throttling: close nothing until a
            # second poll also lists nothing.
            res.held_empty = True
            stats.held_empty += 1
            log.warning("ats_board_empty_held", ats=board.ats, board=board.board_id,
                        open=sum(k.closed_at is None for k in known.values()))
            return []
        first_poll = board.polled_at is None or not (known or (board.ats, board.board_id) in self.last_sent)
        if (not first_poll and stale_hours and board.polled_at is not None
                and now - board.polled_at > timedelta(hours=stale_hours)):
            first_poll = True
            stats.stale_boards += 1
        send, kept = [], set()
        for p in res.postings:
            # A list can name one posting twice (a paged search reshuffling
            # between pages: HCLTech, 2026-11-04). Handle it once, or a
            # stranded PENDING posting is re-sent once per copy and the second
            # insert of its job fails the run.
            if p.posting_id in kept:
                continue
            reason = classify(p)
            if reason == DROP:
                continue
            kept.add(p.posting_id)
            if p.posting_id in known:
                self.seen.append((p.ats, p.board_id, p.posting_id))
                row = known[p.posting_id]
                # Sent on by an EARLIER run that stopped before saving it to
                # all_jobs: send it again. Its first_seen_at is kept, so the
                # first-poll baseline can't drop it.
                if row.status == PENDING and row.first_seen_at < now and reason is None:
                    stats.requeued += 1
                    send.append(p)
                    self._sent.add((board.ats, board.board_id))
                continue
            if reason:
                stats.skip(reason)
            elif first_poll and not (p.posted_at and now - p.posted_at <= timedelta(hours=baseline_hours)):
                reason = "baseline"
                stats.baseline += 1
            status = PENDING if reason is None else None
            self.inserts.append(dict(
                ats=p.ats, board_id=p.board_id, posting_id=p.posting_id, job_id=p.job_id,
                title=p.title[:500], location=(p.location or "")[:500], place=ats.place(p),
                posted_at=p.posted_at, first_seen_at=now, last_seen_at=now, skipped=reason,
                status=status))
            known[p.posting_id] = Known(now, reason, None, p.posted_at, status)
            if reason is None:
                send.append(p)
                self._sent.add((board.ats, board.board_id))
        if res.complete:
            for pid, row in known.items():
                if pid not in kept and row.closed_at is None:
                    self.closed.append((board.ats, board.board_id, pid))
                    known[pid] = replace(row, closed_at=now)
                    stats.closed += 1
        return send

    def _record_unchanged(self, res: BoardResult, classify: Callable, known: dict, stats) -> list:
        """A list identical to the last one: every posting is already known,
        so stamp them seen and re-send any still PENDING; insert and close
        nothing."""
        board, now = res.board, self.now
        send, kept = [], set()
        for p in res.postings:
            if p.posting_id in kept:
                continue
            reason = classify(p)
            if reason == DROP:
                continue
            kept.add(p.posting_id)
            self.seen.append((p.ats, p.board_id, p.posting_id))
            row = known.get(p.posting_id)
            if row and row.status == PENDING and row.first_seen_at < now and reason is None:
                stats.requeued += 1
                send.append(p)
                self._sent.add((board.ats, board.board_id))
        return send

    def tier(self, res: BoardResult) -> str:
        """hot / active / quiet, from what this board has shown."""
        board, week = res.board, self.now - timedelta(days=7)
        known = self.known.get((board.ats, board.board_id), {})
        key = (board.ats, board.board_id)
        if key in self.unchanged:
            last_sent, last_open = self.summary.get(key, (None, None))
            sent = key in self._sent or bool(last_sent and last_sent >= week)
            if sent:
                return "hot"
            posted = [last_open] if res.not_modified else [p.posted_at for p in res.postings]
            return "active" if any(t and t >= week for t in posted) else "quiet"
        last = self.last_sent.get(key)
        sent = key in self._sent or bool(last and last >= week) or any(
            k.skipped is None and k.first_seen_at >= week for k in known.values())
        if sent or (board.polled_at is None and ((board.fits_7d or 0) > 0 or (board.target_posted_7d or 0) > 0)):
            return "hot"
        # A 304 has no list: the open postings recorded from the last one
        # stand in for it (those it dropped, elsewhere, are not recorded).
        posted = ([k.posted_at for k in known.values() if k.closed_at is None] if res.not_modified
                  else [p.posted_at for p in res.postings])
        if any(t and t >= week for t in posted):
            return "active"
        return "quiet"

    def schedule(self, res: BoardResult, stats: PollStats | None = None) -> None:
        """Queue the board's poll stamp and next due time. A failed board
        keeps its tier and is retried after RETRY_HOURS; a gone one (404 /
        410) after GONE_HOURS, and stops being polled after GONE_LIMIT."""
        error, stop = res.error, False
        if res.error and res.error.startswith(GONE):
            n = res.board.gone_count + 1
            stop = n >= GONE_LIMIT
            error = f"{res.error} (gone x{n}{', polling stopped' if stop else ''})"
            tier, due = None, self.now + timedelta(hours=GONE_HOURS)
            if stop:
                log.warning("ats_board_gone", ats=res.board.ats, board=res.board.board_id, error=res.error)
                if stats is not None:
                    stats.gone_stopped += 1
        elif res.error:
            tier, due = None, self.now + timedelta(hours=RETRY_HOURS)
        elif res.held_empty:
            error, tier, due = EMPTY_ONCE, None, self.now + timedelta(hours=RETRY_HOURS)
        else:
            tier = self.tier(res)
            # A few minutes early, so a board due hourly is not pushed past
            # the next run by the minutes this one took.
            hours = self.hours_by_ats.get(res.board.ats, self.hours)[tier]
            due = self.now + timedelta(hours=float(hours)) - timedelta(minutes=10)
        # A new ETag only from a list read in full; otherwise the old one.
        # An empty list held open keeps the old one, so the next poll reads
        # the list again rather than getting a 304 for the empty one.
        etag = res.board.etag if (res.error or res.held_empty or res.not_modified) else res.etag
        # The fingerprint of a list read in full; otherwise the old one stands.
        fp = None if (res.error or res.held_empty) else res.fp
        self.boards.append(dict(ats=res.board.ats, board_id=res.board.board_id, error=error,
                                tier=tier, due=due, stop=stop, etag=etag, fp=fp))

    def flush(self, session) -> int:
        """Write everything queued; returns the number of statements sent."""
        from sqlalchemy import insert, text

        from src.state.models import AtsPosting

        statements = 0
        for i in range(0, len(self.inserts), 1000):
            session.execute(insert(AtsPosting), self.inserts[i:i + 1000])
            statements += 1
        for keys, sql in ((self.seen, _SEEN_SQL), (self.closed, _CLOSED_SQL)):
            for i in range(0, len(keys), 5000):
                chunk = keys[i:i + 5000]
                session.execute(text(sql), {"now": self.now, "a": [k[0] for k in chunk],
                                            "b": [k[1] for k in chunk], "c": [k[2] for k in chunk]})
                statements += 1
        for i in range(0, len(self.boards), 5000):
            chunk = self.boards[i:i + 5000]
            session.execute(text(_BOARDS_SQL), {
                "now": self.now, "a": [r["ats"] for r in chunk], "b": [r["board_id"] for r in chunk],
                "err": [r["error"] for r in chunk], "tier": [r["tier"] for r in chunk],
                "due": [r["due"] for r in chunk], "stop": [r["stop"] for r in chunk],
                "etag": [r["etag"] for r in chunk], "fp": [r.get("fp") for r in chunk]})
            statements += 1
        self.inserts, self.seen, self.closed, self.boards = [], [], [], []
        return statements


#: Of these boards, the ones with postings recorded, and when one was last sent on.
_SEEN_BEFORE_SQL = (
    "SELECT p.ats, p.board_id, max(p.first_seen_at) FILTER (WHERE p.skipped IS NULL) "
    "FROM unnest(CAST(:ba AS text[]), CAST(:bb AS text[])) AS k(ats, board_id) "
    "JOIN ats_postings p ON p.ats = k.ats AND p.board_id = k.board_id GROUP BY p.ats, p.board_id")
#: The listed postings (a, b, c) that are not recorded, as their places in the lists, in one line of
#: text: jobs outside India are never recorded, so a run has some 40,000, and their ids were 6 of its
#: 7.4 MB (2026-12-26).
_NEW_SQL = (
    "SELECT string_agg(l.n::text, ',') FROM unnest(CAST(:a AS text[]), CAST(:b AS text[]), CAST(:c AS text[])) "
    "WITH ORDINALITY AS l(ats, board_id, posting_id, n) "
    "LEFT JOIN ats_postings p USING (ats, board_id, posting_id) WHERE p.ats IS NULL")
#: The recorded postings of these boards that differ from the lists: waiting to be sent, open but no
#: longer listed, or closed but listed again. Every other listed posting is recorded and open, or new.
_DIFF_SQL = (
    "WITH l AS (SELECT * FROM unnest(CAST(:a AS text[]), CAST(:b AS text[]), CAST(:c AS text[])) "
    "AS l(ats, board_id, posting_id)) "
    "SELECT p.ats, p.board_id, p.posting_id, p.first_seen_at, p.skipped, p.closed_at, p.posted_at, p.status "
    "FROM unnest(CAST(:ba AS text[]), CAST(:bb AS text[])) AS k(ats, board_id) "
    "JOIN ats_postings p ON p.ats = k.ats AND p.board_id = k.board_id "
    "LEFT JOIN l ON l.ats = p.ats AND l.board_id = p.board_id AND l.posting_id = p.posting_id "
    "WHERE p.status = 'pending' OR (p.closed_at IS NULL) <> (l.ats IS NOT NULL)")

_KEYS = ("FROM unnest(CAST(:a AS text[]), CAST(:b AS text[]), CAST(:c AS text[])) AS u(ats, board_id, posting_id) "
         "WHERE p.ats = u.ats AND p.board_id = u.board_id AND p.posting_id = u.posting_id")
_SEEN_SQL = f"UPDATE ats_postings AS p SET last_seen_at = :now, closed_at = NULL {_KEYS}"
_CLOSED_SQL = f"UPDATE ats_postings AS p SET closed_at = :now {_KEYS}"
_BOARDS_SQL = (
    "UPDATE ats_boards AS x SET polled_at = :now, poll_error = u.err, "
    "tier = COALESCE(u.tier, x.tier), next_poll_at = u.due, poll = x.poll AND NOT u.stop, etag = u.etag, "
    "list_fp = COALESCE(u.fp, x.list_fp) "
    "FROM unnest(CAST(:a AS text[]), CAST(:b AS text[]), CAST(:err AS text[]), CAST(:tier AS text[]), "
    "CAST(:due AS timestamptz[]), CAST(:stop AS boolean[]), CAST(:etag AS text[]), CAST(:fp AS text[])) "
    "AS u(ats, board_id, err, tier, due, stop, etag, fp) "
    "WHERE x.ats = u.ats AND x.board_id = u.board_id")


def mark_skipped(session, p: ats.Posting, reason: str) -> None:
    """Record a reason found after the list stage (description, duplicate)."""
    from src.state.models import AtsPosting

    row = session.get(AtsPosting, (p.ats, p.board_id, p.posting_id))
    if row is not None:
        row.skipped = reason
        row.status = None  # skipped, so no longer waiting to be saved


def mark_done(session, job_ids: list[str]) -> int:
    """PENDING -> DONE for postings whose jobs are now saved in all_jobs."""
    from sqlalchemy import text

    if not job_ids:
        return 0
    return session.execute(text(
        "UPDATE ats_postings SET status = :done WHERE status = :pending AND skipped IS NULL "
        "AND job_id = ANY(CAST(:ids AS text[]))"),
        {"done": DONE, "pending": PENDING, "ids": list(job_ids)}).rowcount


def retire_pending(session, *, now: datetime, max_age_days: float) -> int:
    """Stop re-sending PENDING postings that can no longer be sent: ones whose
    posting has closed (no list will name it again) and ones first seen more
    than ``max_age_days`` ago (past the backlog window). Each such row made
    :func:`requeue_pending` clear its board's ETag, so the board was read in
    full on every run, for ever. Returns how many were retired."""
    from sqlalchemy import text

    return session.execute(text(
        "UPDATE ats_postings SET status = NULL, "
        "skipped = CASE WHEN closed_at IS NOT NULL THEN 'closed_pending' ELSE 'stale_pending' END "
        "WHERE status = :pending AND (closed_at IS NOT NULL OR first_seen_at < :oldest) "
        "AND NOT EXISTS (SELECT 1 FROM all_jobs j WHERE j.job_id = ats_postings.job_id)"),
        {"pending": PENDING, "oldest": now - timedelta(days=max_age_days)}).rowcount or 0


def requeue_pending(session) -> int:
    """Make boards with stranded postings due now; returns how many are stranded.

    A posting still PENDING was sent on by an earlier run that stopped before
    saving it to all_jobs (timeout, crash, cancel). Ones whose job did reach
    all_jobs are just marked DONE. For the rest, the board's ETag is cleared and
    it is made due, so this run reads its full list and :meth:`Ledger.record`
    sends them again. Rows are kept, not deleted: a board with no known
    postings would count as a first poll, and the baseline would drop any
    stranded posting older than a day.
    """
    from sqlalchemy import text

    session.execute(text(
        "UPDATE ats_postings p SET status = :done WHERE p.status = :pending "
        "AND EXISTS (SELECT 1 FROM all_jobs j WHERE j.job_id = p.job_id)"), {"done": DONE, "pending": PENDING})
    stranded = session.execute(text(
        "SELECT count(*) FROM ats_postings WHERE status = :pending"), {"pending": PENDING}).scalar() or 0
    if stranded:
        session.execute(text(
            "UPDATE ats_boards b SET etag = NULL, next_poll_at = NULL "
            "FROM (SELECT DISTINCT ats, board_id FROM ats_postings WHERE status = :pending) s "
            "WHERE b.ats = s.ats AND b.board_id = s.board_id"), {"pending": PENDING})
    return int(stranded)


def detail_failed(session, p: ats.Posting, *, counts: bool, max_tries: int) -> bool:
    """A posting sent on this run that could not become a job (no
    description, or it failed to convert). Its row stays PENDING, so the next
    run sends it again (:func:`requeue_pending`), and the board keeps its list
    fingerprint: an unchanged list re-sends its PENDING rows without a full
    read. A failure that ``counts`` (not one the detail budget merely
    deferred) adds a try; at ``max_tries`` the posting is recorded as skipped
    ``no_description`` and never retried (#202: 300-430 postings a run were
    retried for ever, each making its board read in full). Returns True when
    it was given up on."""
    from sqlalchemy import text

    if not counts:
        return False
    row = session.execute(text(
        "UPDATE ats_postings SET detail_tries = detail_tries + 1 "
        "WHERE ats = :a AND board_id = :b AND posting_id = :p RETURNING detail_tries"),
        {"a": p.ats, "b": p.board_id, "p": p.posting_id}).first()
    if row is None or row[0] < max_tries:
        return False
    session.execute(text(
        "UPDATE ats_postings SET status = NULL, skipped = 'no_description' "
        "WHERE ats = :a AND board_id = :b AND posting_id = :p"),
        {"a": p.ats, "b": p.board_id, "p": p.posting_id})
    return True


def prune(session, *, now: datetime | None = None, days: int = 60, skipped_days: int = 7) -> int:
    """Forget postings closed more than ``days`` ago, or ``skipped_days`` for
    postings that were skipped. A skipped posting's row only stops it being
    checked as new; if one reopens after it is forgotten, its filter skips it
    again. Sent-on postings keep the longer window, which the requisition
    dedupe (ats_dedupe.REQUISITION_DAYS) reads."""
    from sqlalchemy import and_, delete, or_

    from src.state.models import AtsPosting

    now = now or datetime.now(timezone.utc)
    result = session.execute(delete(AtsPosting).where(or_(
        AtsPosting.closed_at < now - timedelta(days=days),
        and_(AtsPosting.skipped.isnot(None), AtsPosting.closed_at < now - timedelta(days=skipped_days)))))
    return result.rowcount or 0


def closed_job_ids(session, job_ids: list[str]) -> set[str]:
    """Of ``job_ids``, the ATS jobs whose posting has left its board."""
    from sqlalchemy import select

    from src.state.models import AtsPosting

    if not job_ids:
        return set()
    return set(session.scalars(
        select(AtsPosting.job_id).where(AtsPosting.job_id.in_(job_ids), AtsPosting.skipped.is_(None),
                                        AtsPosting.closed_at.isnot(None))))


# --- Dedupe against LinkedIn / Naukri ---------------------------------------------------

_TITLE_NOISE = re.compile(r"\(.*?\)|\[.*?\]|[^a-z0-9+# ]+")


def _title_key(title: str) -> str:
    return " ".join(_TITLE_NOISE.sub(" ", (title or "").lower()).split())


def portal_duplicate(candidates: list, company_key: str, title: str) -> str | None:
    """The job_id of a LinkedIn/Naukri job that is this posting: same company
    key and near-identical title. ``candidates``: (job_id, company, role)."""
    want = _title_key(title)
    for job_id, company, role in candidates:
        if ats.key(company or "") != company_key:
            continue
        if difflib.SequenceMatcher(None, _title_key(role), want).ratio() >= 0.9:
            return job_id
    return None


#: ats_boards.source for a board learned from a portal job's apply link (#158).
APPLY_LINK = "apply_link"


def learn_boards(session, jobs: list) -> dict[str, int]:
    """Add the ATS boards that portal jobs' apply links name and ats_boards
    lacks. Such a board has just posted a job the portal search found in
    India, so one on a polled ATS gets ``poll = true`` and is due at once; one
    on another ATS (Workday, ...) is recorded for its adapter (#103, #160).
    Existing boards are left alone. Returns counts for the run log."""
    from sqlalchemy import select, tuple_
    from sqlalchemy.dialects.postgresql import insert

    from src.state.models import AtsBoard

    found: dict[tuple[str, str], object] = {}
    for job in jobs:
        hit = ats.board_from_url(getattr(job, "job_url_direct", None))
        if hit and hit not in found:
            found[hit] = job
    stats = {"links": sum(bool(getattr(j, "job_url_direct", None)) for j in jobs),
             "boards": len(found), "new": 0, "new_polled": 0}
    if not found:
        return stats
    known = set(session.execute(
        select(AtsBoard.ats, AtsBoard.board_id)
        .where(tuple_(AtsBoard.ats, AtsBoard.board_id).in_(list(found)))).all())
    rows = []
    for (a, b), job in found.items():
        if (a, b) in known:
            continue
        polled = a in ats.ATSES
        rows.append(dict(
            ats=a, board_id=b, source=APPLY_LINK, company=job.company,
            company_key=ats.key(job.company or "") or b, state="from_apply_link",
            jobs_url=ats.list_url(a, b) if polled else None, poll=polled))
        stats["new_polled"] += polled
    if rows:
        session.execute(insert(AtsBoard).values(rows).on_conflict_do_nothing())
    stats["new"] = len(rows)
    return stats


def coverage(session, jobs: list, *, top: int = 5) -> dict:
    """How many of a portal run's jobs come from a company whose ATS board
    the poll covers (#163): a polled board on a supported ATS that is not an
    empty / no-API guess, matched by company key or named by the job's apply
    link. The uncovered companies with most jobs are listed with the ATS
    their apply link points to, when known, to show what to build next."""
    from sqlalchemy import select

    from src.state.models import AtsBoard

    if not jobs:
        return {"jobs": 0, "covered": 0, "pct": 0, "uncovered": []}
    rows = session.execute(
        select(AtsBoard.ats, AtsBoard.board_id, AtsBoard.company_key)
        .where(AtsBoard.poll.is_(True), AtsBoard.ats.in_(list(ats.ATSES)),
               AtsBoard.state.notin_(("empty", "no_api")))).all()
    keys = {k for _a, _b, k in rows if k}
    boards = {(a, b) for a, b, _k in rows}
    covered, missing, via = 0, Counter(), {}
    for job in jobs:
        link = ats.board_from_url(getattr(job, "job_url_direct", None))
        if (link and link in boards) or ats.key(job.company or "") in keys:
            covered += 1
            continue
        missing[job.company or "?"] += 1
        if link:
            via[job.company or "?"] = link[0]
    return {"jobs": len(jobs), "covered": covered, "pct": round(100 * covered / len(jobs)),
            "uncovered": [(c, n, via.get(c)) for c, n in missing.most_common(top)]}


def portal_jobs(session, now: datetime, days: int) -> list:
    """(job_id, company, role) of LinkedIn/Naukri jobs from the last ``days``."""
    from sqlalchemy import select

    from src.state.models import AllJobs

    return session.execute(
        select(AllJobs.job_id, AllJobs.company, AllJobs.role)
        .where(AllJobs.site.in_(["linkedin", "naukri"]))
        .where(AllJobs.scraped_at >= now - timedelta(days=days))
    ).all()


#: Where :func:`ats_index` keeps its rows between runs (gitignored data/cache).
ATS_INDEX_CACHE = Path(__file__).resolve().parents[2] / "data" / "cache" / "ats_index.json"
#: Re-read this far behind the newest row held: an ATS run commits jobs up to
#: ~2 h after their scraped_at, so a row can appear "in the past".
ATS_INDEX_OVERLAP = timedelta(hours=3)


def ats_index(session, now: datetime, days: int, *, cache: Path | None = ATS_INDEX_CACHE
              ) -> dict[str, list[tuple[str, str]]]:
    """ATS jobs from the last ``days`` by company key: {key: [(job_id, title)]}.
    For the JobSpy run, to spot a LinkedIn/Naukri copy of a job the ATS poll
    already found.

    The rows are kept on disk between runs (#201): ~8,400 rows, 0.9 MB, read
    whole by every JobSpy and Easy Apply run (about 20 a day). Each run now
    reads only rows scraped since the newest it holds (less an overlap), and
    drops ones older than ``days``. ``cache=None`` reads everything."""
    import json

    from sqlalchemy import select

    from src.state.models import AllJobs

    oldest = now - timedelta(days=days)
    held: dict[str, list] = {}
    if cache is not None:
        try:
            held = json.loads(cache.read_text())
        except (OSError, ValueError):
            held = {}
    held = {k: v for k, v in held.items() if datetime.fromisoformat(v[2]) >= oldest}
    since = oldest
    if held:
        since = max(oldest, max(datetime.fromisoformat(v[2]) for v in held.values()) - ATS_INDEX_OVERLAP)
    rows = session.execute(
        select(AllJobs.job_id, AllJobs.company, AllJobs.role, AllJobs.scraped_at)
        .where(AllJobs.site.like("ats:%"), AllJobs.scraped_at >= since)).all()
    for job_id, company, role, scraped in rows:
        held[job_id] = [company, role, scraped.isoformat()]
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(held))
            tmp.replace(cache)
        except OSError as exc:
            log.warning("ats_index_cache_unwritable", error=str(exc))
    log.info("ats_index", held=len(held), read=len(rows))
    index: dict[str, list[tuple[str, str]]] = {}
    for job_id, (company, role, _scraped) in held.items():
        index.setdefault(ats.key(company or ""), []).append((job_id, role))
    return index


def ats_copy(index: dict, company: str | None, title: str | None) -> str | None:
    """The job_id of the ATS job this portal listing duplicates, if any."""
    want = _title_key(title or "")
    for job_id, role in index.get(ats.key(company or ""), []):
        if difflib.SequenceMatcher(None, _title_key(role), want).ratio() >= 0.9:
            return job_id
    return None
