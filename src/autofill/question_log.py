"""Every question a form asked, with its answer: which job, what was put in, and who answered it.

A local SQLite file, data/logs/form_questions.db (gitignored: it holds the operator's answers). One row
per question of an application, not one per pass over the page. ``python -m tools.form_questions`` reads it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import structlog

log = structlog.get_logger(__name__)

PATH = Path(__file__).resolve().parents[2] / "data" / "logs" / "form_questions.db"
#: Never written down: a password, and an upload, which is no question.
_ID_NUMBER = re.compile(r"\b(aadha?a?r|pan (card|number|no)|national id\w*|passport (number|no)|ssn|social security|tax id|driving licen[cs]e (number|no))\b|^\W*pan\W*$", re.I)
_LEFT_OUT = ("password", "file", "hidden", "uploadbutton", "dropzone")

_TABLE = """CREATE TABLE IF NOT EXISTS questions (
  form TEXT NOT NULL,            -- the job's id, else the page's address
  question TEXT NOT NULL,
  options TEXT NOT NULL,         -- JSON list, all of them
  above TEXT NOT NULL,           -- the question just above it: what "If yes, ..." is about
  site TEXT, company TEXT, role TEXT, url TEXT, type TEXT, required INTEGER, bot INTEGER,
  answer TEXT,                   -- JSON; NULL: nobody had one
  source TEXT, action TEXT,      -- which rule, saved answer or AI; fill / review / unknown / skip
  sent TEXT,                     -- JSON: what the submitted form held, where it was reported
  first_seen TEXT, last_seen TEXT, times INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (form, question, options, above))"""

_PUT = """INSERT INTO questions (form, question, options, above, site, company, role, url, type, required, bot,
  answer, source, action, first_seen, last_seen, times)
VALUES (:form, :question, :options, :above, :site, :company, :role, :url, :type, :required, :bot,
  :answer, :source, :action, :at, :at, :times)
ON CONFLICT DO UPDATE SET last_seen = max(last_seen, excluded.last_seen), first_seen = min(first_seen, excluded.first_seen),
  times = times + excluded.times, company = coalesce(excluded.company, company), role = coalesce(excluded.role, role),
  required = max(required, excluded.required),
  source = CASE WHEN excluded.answer IS NULL AND answer IS NOT NULL THEN source ELSE excluded.source END,
  action = CASE WHEN excluded.answer IS NULL AND answer IS NOT NULL THEN action ELSE excluded.action END,
  answer = coalesce(excluded.answer, answer)"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute(_TABLE)
    return db


def _json(value: Any) -> str | None:
    return None if value in (None, "", []) else json.dumps(value, ensure_ascii=False)


def _kept(question: str, value: Any) -> Any:
    """An identity number is never written down here, only that one was given."""
    return "(ID number, not kept)" if _ID_NUMBER.search(question) and re.search(r"\d{4}", str(value)) else value


def form_of(job_id: str | None, url: str) -> str:
    at = urlsplit(url or "")
    return job_id or f"{at.netloc}{at.path}"


def rows_of(fields: list[dict[str, Any]], decisions: list[dict[str, Any]], url: str, *, job_id: str | None = None,
            job: dict[str, Any] | None = None, site: str = "", bot: bool = False, at: str = "", times: int = 1) -> list[dict[str, Any]]:
    by_ref = {f.get("ref"): f for f in fields}
    at = at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    out = []
    for d in decisions:
        f = by_ref.get(d.get("ref")) or {}
        question = (d.get("question") or f.get("label") or "").strip()
        if not question or f.get("type") in _LEFT_OUT or d.get("reason") == "page machinery":
            continue
        above = [str(x) for x in f.get("before") or [] if x]
        out.append({"form": form_of(job_id, url), "question": question, "options": json.dumps([str(o) for o in f.get("options") or []], ensure_ascii=False),
                    "above": above[-1] if above else "", "site": site, "company": (job or {}).get("company"), "role": (job or {}).get("role"),
                    "url": (url or "")[:500], "type": f.get("type") or "text", "required": int(bool(f.get("required"))), "bot": int(bot),
                    "answer": _json(_kept(question, d.get("value"))), "source": d.get("source"), "action": d.get("action"), "at": at, "times": times})
    return out


def put(rows: list[dict[str, Any]], path: Path | None = None) -> None:
    if rows:
        with closing(connect(path)) as db, db:
            db.executemany(_PUT, rows)


def record(fields: list[dict[str, Any]], decisions: list[dict[str, Any]], url: str, **about: Any) -> None:
    """Never costs the form its answers: a full disk or a locked file is logged, no more."""
    try:
        put(rows_of(fields, decisions, url, **about))
    except Exception as exc:  # noqa: BLE001
        log.warning("question_log_failed", error=str(exc)[:200])


def yes_above(job_id: str, question: str) -> str | None:
    """The question just above this one on this job's form, if it was answered Yes."""
    try:
        with closing(connect()) as db:
            got = db.execute("""SELECT up.question, up.answer FROM questions q JOIN questions up ON up.form = q.form AND up.question = q.above
                WHERE q.form = ? AND q.question = ? ORDER BY up.last_seen DESC LIMIT 1""", (job_id, question)).fetchone()
        return got["question"] if got and str(json.loads(got["answer"] or "null")).strip().lower() in ("yes", "true") else None
    except Exception as exc:  # noqa: BLE001
        log.warning("question_log_failed", error=str(exc)[:200])
        return None


def record_sent(fields: list[dict[str, Any]], url: str, job_id: str | None = None) -> None:
    """What the submitted form held: the operator's own answer where a form was finished by hand."""
    try:
        with closing(connect()) as db, db:
            db.executemany("UPDATE questions SET sent = ? WHERE form = ? AND question = ?",
                           [(_json(_kept(str(f.get("question") or ""), f.get("value"))), form_of(job_id, url), (f.get("question") or "").strip())
                            for f in fields if f.get("type") not in _LEFT_OUT])
    except Exception as exc:  # noqa: BLE001
        log.warning("question_log_failed", error=str(exc)[:200])
