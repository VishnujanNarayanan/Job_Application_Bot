"""Old adverts leave the database only once a copy of each reads back (operator, 2026-12-26)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.state import advert_archive as aa
from src.state.backup import DirStore

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone.utc)


class Conn:
    """Answers with ``rows`` and keeps what it was asked."""

    def __init__(self, rows=()):
        self.rows, self.asked = list(rows), []

    def execute(self, stmt, params):
        self.asked.append((str(stmt), params))
        return SimpleNamespace(rowcount=len(params.get("ids", []))) if "UPDATE" in str(stmt) else self.rows


def test_only_an_identical_mirror_text_is_taken():
    mirror = Conn([("same", "text é"), ("other", "older version"), ("empty", None)])
    wanted = {"same": aa._md5("text é"), "other": aa._md5("newer version"), "empty": aa._md5("x"), "absent": aa._md5("y")}
    assert aa.texts_from(mirror, wanted) == {"same": "text é"}


def test_the_archive_reads_back_from_both_places(tmp_path):
    texts = {"b": "line one\nline two\u2028three", "a": "é \"quoted\""}
    path = aa.archive(texts, now=NOW, store=DirStore(tmp_path / "s3"), folder=tmp_path / "laptop")
    assert aa._parse(path.read_bytes()) == texts
    assert aa._parse((tmp_path / "s3" / path.name).read_bytes()) == texts


def test_a_copy_that_did_not_arrive_stops_everything(tmp_path):
    class Lost(DirStore):
        def get_bytes(self, _key):
            return None

    with pytest.raises(RuntimeError, match="nothing was cleared"):
        aa.archive({"a": "text"}, now=NOW, store=Lost(tmp_path / "s3"), folder=tmp_path / "laptop")


def test_clearing_checks_every_condition_again():
    conn = Conn()
    assert aa.clear(conn, {"a": "one", "b": "two"}, now=NOW) == 2
    sql, params = conn.asked[0]
    for part in ("not_applied", "NOT EXISTS (SELECT 1 FROM applied", "md5(all_jobs.jd_text) = u.md5", "scraped_at < :before"):
        assert part in sql
    assert params["before"] == NOW - timedelta(days=14)
    assert params["md5s"] == [aa._md5("one"), aa._md5("two")]


def test_jobs_still_being_retried_are_out_of_reach():
    with pytest.raises(ValueError):
        aa.old_adverts(Conn(), now=NOW, days=2)
