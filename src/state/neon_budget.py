"""Neon network transfer guard (#201 §4).

The free plan allows 5 GiB of transfer a month. It ran out on 2026-11-06
(5.62 GB in six days) and every connection failed for four weeks. Before a run
touches the database it reads the month's usage from Neon's API, which costs
no database transfer:

* at ``warn_pct``, or when the month's pace would pass the allowance before it
  resets, a Telegram warning;
* at ``stop_pct``, the run stops before its first query.

Telegram lines go out at most once a day (from runs started before
``notify_before_hour`` IST), so a stopped poll doesn't post every two hours
until the reset. Everything is logged on every run.

Only runs whose ``DATABASE_URL`` is a Neon host are checked. When the API key
is missing or the API fails, the run goes ahead (a monitoring outage must not
stop the bot) and says so in the log.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

API = "https://console.neon.tech/api/v2"
IST = timezone(timedelta(hours=5, minutes=30))

OK, WARN, STOP, UNKNOWN, NOT_NEON = "ok", "warn", "stop", "unknown", "not_neon"


@dataclass
class Usage:
    used: int
    limit: int
    period_start: datetime | None = None
    period_end: datetime | None = None

    @property
    def pct(self) -> float:
        return 100.0 * self.used / self.limit if self.limit else 0.0

    def projected(self, now: datetime) -> int | None:
        """Bytes by the period's end at the pace so far, or None if unknown
        (or under a day in, when the pace means little)."""
        if not (self.period_start and self.period_end):
            return None
        done = (now - self.period_start).total_seconds()
        if done < 86400:
            return None
        return int(self.used * (self.period_end - self.period_start).total_seconds() / done)


def is_neon(database_url: str | None) -> bool:
    host = urlparse(database_url or "").hostname or ""
    return host.endswith(".neon.tech")


def _when(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _endpoint_id(database_url: str) -> str:
    """``ep-weathered-tooth-ao73hegc`` from a Neon host (pooler or not)."""
    host = urlparse(database_url).hostname or ""
    return host.split(".")[0].removesuffix("-pooler")


def project_id(api_key: str, database_url: str, *, get) -> str:
    """NEON_PROJECT_ID, else the key's project that owns the URL's endpoint."""
    if os.environ.get("NEON_PROJECT_ID"):
        return os.environ["NEON_PROJECT_ID"]
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    r = get(f"{API}/projects", headers=headers, timeout=15)
    r.raise_for_status()
    projects = r.json().get("projects") or []
    if len(projects) == 1:
        return projects[0]["id"]
    ep = _endpoint_id(database_url)
    for p in projects:
        r = get(f"{API}/projects/{p['id']}/endpoints", headers=headers, timeout=15)
        r.raise_for_status()
        if any(e.get("id") == ep for e in r.json().get("endpoints") or []):
            return p["id"]
    raise LookupError(f"no Neon project owns endpoint {ep}; set NEON_PROJECT_ID")


def fetch_usage(api_key: str, database_url: str, *, limit: int, get=None) -> Usage:
    """This billing period's transfer, from the project's details."""
    if get is None:
        import requests
        get = requests.get
    pid = project_id(api_key, database_url, get=get)
    r = get(f"{API}/projects/{pid}", headers={"Authorization": f"Bearer {api_key}",
                                               "Accept": "application/json"}, timeout=15)
    r.raise_for_status()
    p = r.json()["project"]
    return Usage(int(p.get("data_transfer_bytes") or 0), limit,
                 _when(p.get("consumption_period_start")), _when(p.get("consumption_period_end")))


def _mb(n: int | None) -> str:
    return "?" if n is None else f"{n / 1e6:,.0f} MB"


def check(cfg, *, log, now: datetime | None = None, send=None, get=None,
          database_url: str | None = None) -> tuple[str, Usage | None]:
    """The run's verdict: OK / WARN (go ahead) or STOP (don't touch the
    database), UNKNOWN (no key or the API failed: go ahead), NOT_NEON."""
    now = now or datetime.now(timezone.utc)
    database_url = database_url if database_url is not None else os.environ.get("DATABASE_URL", "")
    if not is_neon(database_url):
        return NOT_NEON, None
    b = cfg.get("neon_budget") or {}
    limit = int(b.get("limit_bytes", 5 * 1024 ** 3))
    notify = now.astimezone(IST).hour < int(b.get("notify_before_hour", 9))
    if send is None:
        from src.notifications import send_status as send

    key = os.environ.get("NEON_API_KEY", "").strip()
    if not key:
        log.warning("neon_budget_unknown", reason="NEON_API_KEY not set")
        return UNKNOWN, None
    try:
        usage = fetch_usage(key, database_url, limit=limit, get=get)
    except Exception as exc:  # noqa: BLE001 - monitoring must not stop the run
        log.warning("neon_budget_unknown", reason=f"{type(exc).__name__}: {exc}"[:300])
        return UNKNOWN, None

    projected = usage.projected(now)
    resets = usage.period_end.astimezone(IST).strftime("%d %b") if usage.period_end else "?"
    fields = dict(used_mb=round(usage.used / 1e6, 1), pct=round(usage.pct, 1),
                  projected_mb=None if projected is None else round(projected / 1e6),
                  limit_mb=round(limit / 1e6), resets=resets)
    if usage.pct >= float(b.get("stop_pct", 90)):
        log.error("neon_budget_stop", **fields)
        if notify:
            send(f"🛑 Neon transfer at {usage.pct:.0f}% ({_mb(usage.used)} of {_mb(limit)}). "
                 f"Runs on Neon are stopped until it resets on {resets}.")
        return STOP, usage
    over_pace = projected is not None and projected >= limit
    if usage.pct >= float(b.get("warn_pct", 70)) or over_pace:
        log.warning("neon_budget_warn", **fields)
        if notify:
            send(f"⚠️ Neon transfer at {usage.pct:.0f}% ({_mb(usage.used)} of {_mb(limit)}); "
                 f"on pace for {_mb(projected)} by {resets}. Runs stop at "
                 f"{float(b.get('stop_pct', 90)):.0f}%.")
        return WARN, usage
    log.info("neon_budget_ok", **fields)
    return OK, usage


def log_run_transfer(before: Usage | None, *, log, get=None) -> None:
    """Log this run's transfer: usage now minus usage at the start (other
    clients in between count too, so it is an upper bound)."""
    key = os.environ.get("NEON_API_KEY", "").strip()
    if before is None or not key:
        return
    try:
        after = fetch_usage(key, os.environ.get("DATABASE_URL", ""), limit=before.limit, get=get)
    except Exception as exc:  # noqa: BLE001
        log.warning("neon_run_transfer_unknown", reason=f"{type(exc).__name__}: {exc}"[:300])
        return
    log.info("neon_run_transfer", run_mb=round((after.used - before.used) / 1e6, 2),
             used_mb=round(after.used / 1e6, 1), pct=round(after.pct, 1))
