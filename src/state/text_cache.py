"""Job descriptions kept on the runner between runs (#201).

A stored job's description almost never changes, but checks such as the ATS
sibling lookup read the same earlier matches' descriptions run after run
(10 MB of text across 30 days of matches). Callers ask the database for each
text's md5 (32 bytes) and this module sends only the texts it does not hold,
or holds in another version, so an unchanged description crosses the network
once. The file lives in ``data/cache`` (gitignored; kept between polls by the
Actions cache) and drops entries unused for ``KEEP_DAYS``.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
CACHE_PATH = _ROOT / "data" / "cache" / "jd_texts.json"
KEEP_DAYS = 45


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("text_cache_unreadable", path=str(path), error=str(exc))
        return {}


def jd_texts(session, wanted: dict[str, str | None], *, path: Path | None = None,
             now: float | None = None) -> dict[str, str | None]:
    """{job_id: jd_text} for ``wanted`` ({job_id: md5 of its jd_text, or None
    for no text}). Reads from the database only the ids whose text is missing
    from the cache or differs from it."""
    from sqlalchemy import text

    if not wanted:
        return {}
    path = path or CACHE_PATH
    now = now or time.time()
    cache = _load(path)
    out: dict[str, str | None] = {}
    fetch = []
    for job_id, md5 in wanted.items():
        if md5 is None:
            out[job_id] = None
            continue
        hit = cache.get(job_id)
        if hit and hit.get("md5") == md5:
            out[job_id] = hit["text"]
            hit["used"] = now
        else:
            fetch.append(job_id)
    if fetch:
        for job_id, jd in session.execute(text(
                "SELECT job_id, jd_text FROM all_jobs WHERE job_id = ANY(CAST(:ids AS text[]))"),
                {"ids": fetch}).all():
            out[job_id] = jd
            if jd is not None:
                cache[job_id] = {"md5": _md5(jd), "text": jd, "used": now}
    log.info("text_cache", asked=len(wanted), fetched=len(fetch))
    oldest = now - KEEP_DAYS * 86400
    cache = {k: v for k, v in cache.items() if v.get("used", 0) >= oldest}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache))
        tmp.replace(path)
    except OSError as exc:
        log.warning("text_cache_unwritable", path=str(path), error=str(exc))
    return out
