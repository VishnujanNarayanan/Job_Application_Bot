"""Before a run touches the database: is it there? (#201)

On the GitHub runner there is no mirror to fall back to. When Neon doesn't
answer, a run stops before its first query and exits 0 (cron-job.org disables
a job that keeps failing), and Telegram hears about it ONCE per outage: a
marker in data/cache (kept between runs by the workflows' run cache) says the
alert went out. The first run that reaches the database again removes the
marker and says so.

On the laptop, a run whose sessions can fall back to the mirror
(src.state.db.Router) goes ahead.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

MARKER = Path(__file__).resolve().parents[2] / "data" / "cache" / "db_down.json"


def _probe() -> None:
    from src.state.db import engine

    with engine.connect() as c:
        c.exec_driver_sql("SELECT 1")


def preflight(log, *, probe=None, send=None, marker: Path | None = None, can_fall_back=None) -> bool:
    """True: go ahead. False: the database is unreachable; the caller exits 0.

    Only a Neon DATABASE_URL is checked (like the transfer guard): a local
    database, or a test's, runs exactly as before.
    """
    if probe is None:
        import os

        from src.state.neon_budget import is_neon

        if not is_neon(os.environ.get("DATABASE_URL", "")):
            return True
    marker = marker or MARKER
    if send is None:
        from src.notifications import send_status as send
    if can_fall_back is None:
        def can_fall_back(reason):
            from src.state.db import router

            return router.force_fallback(reason)
    try:
        (probe or _probe)()
    except Exception as exc:  # noqa: BLE001
        error = (str(exc).splitlines() or [""])[0][:300]
        if can_fall_back(f"unreachable: {error}"):
            log.warning("db_unreachable_using_mirror", error=error)
            return True
        log.error("db_unreachable", error=error, alerted_before=marker.exists())
        if not marker.exists():
            send(f"🛑 The database is unreachable: {error[:200]}\n"
                 "Runs stop before touching it and exit cleanly; one message when it answers again.")
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({"since": datetime.now(timezone.utc).isoformat(), "error": error}))
        return False
    if marker.exists():
        try:
            since = json.loads(marker.read_text()).get("since", "?")
        except Exception:  # noqa: BLE001
            since = "?"
        send(f"✅ The database answers again (unreachable since {since[:16]}).")
        marker.unlink(missing_ok=True)
        log.info("db_reachable_again", since=since)
    return True
