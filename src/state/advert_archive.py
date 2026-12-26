"""Old adverts of jobs that never matched, moved out of the database (operator, 2026-12-26).

The free database holds about 512 MB and was at 550; more than half of it was all_jobs. A job
that was turned down is never scored again, so after ``KEEP_DAYS`` its advert text and embedding
are only weight. The job itself, its score, its parsed skills and the reason it was turned down
stay; a job that matched keeps everything.

The text goes first to a file on the laptop (``data/archive/adverts``) and to S3, both read back
before a single row is cleared. The texts come from the laptop's mirror, so nothing big is read
from Neon: it sends one md5 a job, and a job whose text the mirror lacks or holds in another
version is left as it is. :func:`restore` puts texts back.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text

KEEP_DAYS = 14
_ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = _ROOT / "data" / "archive" / "adverts"
PREFIX = "backups/adverts"
CHUNK = 1000

#: Turned down, never matched, scraped before :before, text still here.
_OLD = ("FROM all_jobs a WHERE a.scraped_at < :before AND a.jd_text IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM not_applied n WHERE n.job_id = a.job_id) "
        "AND NOT EXISTS (SELECT 1 FROM applied p WHERE p.job_id = a.job_id)")


def _md5(value: str) -> str:
    return hashlib.md5(value.encode()).hexdigest()


def old_adverts(conn, *, now: datetime, days: int = KEEP_DAYS) -> dict[str, str]:
    """{job_id: md5 of its text} of what may be cleared."""
    if days < 3:
        raise ValueError("days must be at least 3: jobs a run did not reach are retried for 2")
    return dict(conn.execute(text(f"SELECT a.job_id, md5(a.jd_text) {_OLD}"),
                             {"before": now - timedelta(days=days)}).tuples().all())


def sizes(conn, *, now: datetime, days: int = KEEP_DAYS) -> list[tuple]:
    """(reason, jobs, MB of text and embedding) of what may be cleared."""
    return [tuple(r) for r in conn.execute(text(
        "SELECT (SELECT min(n.reason_category) FROM not_applied n WHERE n.job_id = a.job_id) AS reason, count(*), "
        "round((sum(pg_column_size(a.jd_text)) + coalesce(sum(pg_column_size(a.jd_embedding)), 0)) / 1e6, 1) "
        f"{_OLD} GROUP BY 1 ORDER BY 2 DESC"), {"before": now - timedelta(days=days)})]


def texts_from(mirror, wanted: dict[str, str]) -> dict[str, str]:
    """The mirror's texts for ``wanted``, only those identical to the database's."""
    out, ids = {}, sorted(wanted)
    for i in range(0, len(ids), CHUNK):
        for job_id, value in mirror.execute(
                text("SELECT job_id, jd_text FROM all_jobs WHERE job_id = ANY(CAST(:ids AS text[]))"),
                {"ids": ids[i:i + CHUNK]}):
            if value is not None and _md5(value) == wanted[job_id]:
                out[job_id] = value
    return out


def _parse(data: bytes) -> dict[str, str]:
    return {d["job_id"]: d["jd_text"] for d in map(json.loads, gzip.decompress(data).decode().splitlines())}


def archive(texts: dict[str, str], *, now: datetime, store, folder: Path | None = None) -> Path:
    """Write ``texts`` to a file and to ``store``, and read both back. Raises when either differs."""
    folder = folder or ARCHIVE
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"adverts-{now:%Y%m%dT%H%M%S}.jsonl.gz"
    lines = "".join(json.dumps({"job_id": j, "jd_text": t}) + "\n" for j, t in sorted(texts.items()))
    path.write_bytes(gzip.compress(lines.encode()))
    store.put_file(path.name, path)
    if _parse(path.read_bytes()) != texts:
        raise RuntimeError(f"{path} does not read back as written; nothing was cleared")
    if _parse(store.get_bytes(path.name) or gzip.compress(b"")) != texts:
        raise RuntimeError(f"{store}/{path.name} does not read back as written; nothing was cleared")
    return path


def clear(conn, texts: dict[str, str], *, now: datetime, days: int = KEEP_DAYS) -> int:
    """Clear text and embedding of the archived jobs. Every condition is checked again in the
    statement, with the text's md5: a job that matched or was scraped again since is left."""
    done, ids = 0, sorted(texts)
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i:i + CHUNK]
        done += conn.execute(text(
            "UPDATE all_jobs SET jd_text = NULL, jd_embedding = NULL "
            "FROM unnest(CAST(:ids AS text[]), CAST(:md5s AS text[])) AS u(id, md5) "
            f"WHERE all_jobs.job_id = u.id AND md5(all_jobs.jd_text) = u.md5 AND all_jobs.job_id IN (SELECT a.job_id {_OLD} "
            "AND a.job_id = ANY(CAST(:ids AS text[])))"),
            {"ids": chunk, "md5s": [_md5(texts[j]) for j in chunk], "before": now - timedelta(days=days)}).rowcount
    return done


def restore(conn, files: list[Path]) -> int:
    """Put archived texts back where the database has none (embeddings: src.cli.reembed)."""
    done = 0
    for path in files:
        items = sorted(_parse(path.read_bytes()).items())
        for i in range(0, len(items), CHUNK):
            chunk = items[i:i + CHUNK]
            done += conn.execute(text(
                "UPDATE all_jobs SET jd_text = u.t FROM unnest(CAST(:ids AS text[]), CAST(:texts AS text[])) AS u(id, t) "
                "WHERE all_jobs.job_id = u.id AND all_jobs.jd_text IS NULL"),
                {"ids": [j for j, _t in chunk], "texts": [t for _j, t in chunk]}).rowcount
    return done
