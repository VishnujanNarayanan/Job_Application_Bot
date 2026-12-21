"""Requests made from inside a real browser page (#343, #381).

Workday throttles plain HTTP from GitHub's runners (429 on 14 of 25 boards, 3 s apart), while
the same boards read from real Edge on the same runner answered 23 of 25 (probe, 2026-12-21).
The operator has Workday's written OK for real browser sessions. So a Workday lane can make
its requests here: each one is a ``fetch`` run by the board's own careers page in Edge, which
identifies itself as itself (no stealth, no spoofing).

:class:`BrowserHttp` has the ``get`` / ``post`` shape of a ``requests.Session``, so it slots
into :class:`~src.scraper.ats_poller.Lane`, whose pacing and 429 rules stay as they are.
Playwright's sync API must stay on the thread that started it, and the poller reads each ATS
on its own thread, so one worker thread owns the browser and every call is handed to it.
"""
from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests
import structlog

log = structlog.get_logger()

_FETCH_JS = """async ([u, method, body, headers, ms]) => {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), ms);
    try {
        const r = await fetch(u, {method, headers, body, signal: ctl.signal, credentials: 'include'});
        return [r.status, await r.text(), r.headers.get('ETag')];
    } finally { clearTimeout(timer); }
}"""


@dataclass
class Response:
    """What :class:`~src.scraper.ats_poller.Lane` reads from a response."""
    status_code: int
    text: str
    headers: dict = field(default_factory=dict)


def _origin(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}".lower()


def workday_page(url: str) -> str:
    """The careers page a Workday API call belongs to, for the browser to stand on:
    ``https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/jobs`` ->
    ``https://acme.wd5.myworkdayjobs.com/Careers``; on ``*.myworkdaysite.com``,
    ``/recruiting/<tenant>/<site>``. Any other URL is a page itself."""
    parts = urlsplit(url)
    path = parts.path.split("/")
    if len(path) >= 5 and path[1:3] == ["wday", "cxs"]:
        tenant, site = path[3], path[4]
        origin = f"{parts.scheme}://{parts.netloc}"
        if parts.netloc.endswith("myworkdaysite.com"):
            return f"{origin}/recruiting/{tenant}/{site}"
        return f"{origin}/{site}"
    return url


class BrowserHttp:
    """``get`` / ``post`` run in one real browser page (Edge by default), started on first use."""

    def __init__(self, *, channel: str = "msedge", headless: bool = False, page_for=workday_page,
                 start=None):
        self.channel = channel
        self.headless = headless
        self.page_for = page_for
        # ``start`` builds (page, close) on the worker thread; tests pass a fake.
        self._start = start or self._start_playwright
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # --- requests.Session shape --------------------------------------------------------
    def get(self, url: str, timeout: float = 40, headers: dict | None = None, **_kw) -> Response:
        return self._call("GET", url, None, headers or {}, timeout)

    def post(self, url: str, timeout: float = 40, json=None, headers: dict | None = None, **_kw) -> Response:
        import json as _json

        hdrs = {"Content-Type": "application/json", **(headers or {})}
        return self._call("POST", url, None if json is None else _json.dumps(json), hdrs, timeout)

    def close(self) -> None:
        with self._lock:
            if self._thread is None:
                return
            self._jobs.put(None)
            self._thread.join(timeout=30)
            self._thread = None

    # --- the worker ----------------------------------------------------------------------
    def _call(self, method: str, url: str, body, headers: dict, timeout: float) -> Response:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="browser-http", daemon=True)
                self._thread.start()
        done: queue.Queue = queue.Queue(maxsize=1)
        self._jobs.put((method, url, body, headers, timeout, done))
        ok, value = done.get()
        if not ok:
            raise requests.ConnectionError(value)
        return value

    def _start_playwright(self):
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        browser = pw.chromium.launch(channel=self.channel, headless=self.headless)
        page = browser.new_context(locale="en-US").new_page()
        log.info("browser_http_started", channel=self.channel, headless=self.headless,
                 user_agent=page.evaluate("navigator.userAgent"))

        def close():
            browser.close()
            pw.stop()

        return page, close

    def _work(self) -> None:
        page = close = None
        start_error = None
        try:
            page, close = self._start()
        except Exception as exc:  # noqa: BLE001 - every call then fails as a network error
            start_error = f"browser did not start: {exc}"
            log.error("browser_http_failed", error=str(exc)[:300])
        here = None  # the page the browser stands on
        while True:
            job = self._jobs.get()
            if job is None:
                break
            method, url, body, headers, timeout, done = job
            if start_error:
                done.put((False, start_error))
                continue
            try:
                want = self.page_for(url)
                if want != here:
                    resp = page.goto(want, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                    here = want
                    status = resp.status if resp else 0
                    if status == 429:
                        here = None  # stand on it again next time
                        done.put((True, Response(429, "")))
                        continue
                    landed = page.url
                    if _origin(landed) != _origin(url):
                        # Sent off the site (a tenant that does not exist, a retired board, or
                        # Workday's maintenance page): a fetch from there to the board's host
                        # fails ("Failed to fetch"). No such board, or the site is down.
                        here = None
                        down = "maintenance" in landed.lower()
                        log.info("browser_http_left_site", url=want[:120], landed=landed[:120])
                        done.put((True, Response(503 if down else 404, "")))
                        continue
                    if want == url and method == "GET":
                        done.put((True, Response(status, page.content(), dict(resp.headers) if resp else {})))
                        continue
                status, text, etag = page.evaluate(_FETCH_JS, [url, method, body, headers, int(timeout * 1000)])
                done.put((True, Response(int(status), text or "", {"ETag": etag} if etag else {})))
            except Exception as exc:  # noqa: BLE001 - one failed request is a network error, not a crash
                here = None
                done.put((False, str(exc)[:300]))
        if close:
            try:
                close()
            except Exception:  # noqa: BLE001
                pass
