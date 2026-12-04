"""Incremental backup to S3, restore, and the local mirror (#201).

Unit tests run on in-memory fakes and a temporary directory. The end-to-end
test at the bottom runs against two real, throwaway Postgres databases when
SNAPSHOT_TEST_SOURCE_URL and SNAPSHOT_TEST_TARGET_URL are set (both migrated
to head); it is skipped otherwise. Nothing here touches Neon or S3.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from src.state import backup, mirror, snapshot
from src.state.snapshot import Changes, key_of, resolve, spec_for

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _t(name):
    return resolve(spec_for(name))


class FakeDb:
    """A Postgres stand-in: {table: {key: values in t.columns order}}."""

    def __init__(self):
        self.data: dict[str, dict[str, list]] = {}
        self.fetched: list[str] = []
        self.upserted: list[tuple[str, list]] = []
        self.fk_sets: list[tuple[str, list]] = []

    def rows(self, t):
        return self.data.setdefault(t.name, {})

    def put(self, t, **values):
        row = [values.get(c) for c in t.columns]
        self.rows(t)[key_of(values[c] for c in t.pk)] = row

    def _h(self, t, v):
        return hashlib.md5(json.dumps([v[t.columns.index(c)] for c in t.hashed], default=str).encode()).hexdigest()

    def bucket_hashes(self, t):
        return snapshot.bucket_hashes_of(self.row_hashes(t, None), t.digits)

    def row_hashes(self, t, buckets):
        out = {k: self._h(t, v) for k, v in self.rows(t).items()}
        if buckets is None:
            return out
        return {k: h for k, h in out.items() if snapshot.bucket_of(k, t.digits) in buckets}

    def fetch(self, t, keys):
        for k in keys:
            if k in self.rows(t):
                self.fetched.append(k)
                v = self.rows(t)[k]
                yield k, self._h(t, v), list(v)

    def fetch_bytes(self, t, keys):
        return sum(len(json.dumps(self.rows(t)[k], default=str)) for k in keys if k in self.rows(t))

    def count(self, t):
        return len(self.rows(t))

    def upsert(self, t, rows, *, self_fk=True):
        idx = [t.columns.index(c) for c in t.pk]
        for r in rows:
            k = key_of(r[i] for i in idx)
            old = self.rows(t).get(k)
            new = list(r)
            for c in t.self_fk:   # set afterwards, like the real one
                i = t.columns.index(c)
                new[i] = old[i] if old else None
            self.rows(t)[k] = new
            self.upserted.append((t.name, r))
        if self_fk:
            self.set_self_fk(t, rows)
        return len(rows)

    def set_self_fk(self, t, rows):
        idx = [t.columns.index(c) for c in t.pk]
        for c in t.self_fk:
            i = t.columns.index(c)
            for r in rows:
                self.rows(t)[key_of(r[j] for j in idx)][i] = r[i]
                self.fk_sets.append((t.name, r))

    def delete(self, t, keys):
        n = 0
        for k in keys:
            n += self.rows(t).pop(k, None) is not None
        return n


def _job(db, t, jid, **kw):
    db.put(t, job_id=jid, company="Acme", role="Engineer", site="linkedin",
           scraped_at=T0.isoformat(), jd_text=kw.pop("jd_text", f"advert {jid}"), **kw)


# ---------------------------------------------------------------------------
# Specs and SQL
# ---------------------------------------------------------------------------


def test_specs_resolve_against_the_models():
    tables = snapshot.resolve_all()
    names = [t.name for t in tables]
    assert names.index("all_jobs") < names.index("applied") < names.index("not_applied") or \
        names.index("all_jobs") < names.index("not_applied")
    assert "ats_postings" not in names and "render_cache" not in names
    jobs = _t("all_jobs")
    assert "jd_embedding" not in jobs.columns
    assert jobs.self_fk == ("near_duplicate_of",)
    assert "required_skills" in jobs.as_text      # JSONB travels as text
    boards = _t("ats_boards")
    assert "polled_at" in boards.columns and "polled_at" not in boards.hashed
    assert "embedding" in _t("master_bullets").as_text


def test_sql_matches_keys_through_the_index_and_casts_on_insert():
    probes = _t("ats_probes")
    sql = snapshot.fetch_sql(probes)
    assert '("ats", "board_id") IN' in sql.replace("t.", "") and "unnest(CAST(:k0 AS TEXT[]), CAST(:k1 AS TEXT[]))" in sql
    assert snapshot.key_params(probes, ["greenhouse\x1facme"]) == {"k0": ["greenhouse"], "k1": ["acme"]}
    pe = _t("parse_eval")
    assert snapshot.key_params(pe, ["12"]) == {"k0": [12]}
    assert "CAST(:k0 AS BIGINT[])" in snapshot.fetch_sql(pe)
    up = snapshot.upsert_sql(_t("all_jobs"), _t("all_jobs").columns)
    assert "CAST(:required_skills AS JSONB)" in up and "CAST(:scraped_at AS TIMESTAMP WITH TIME ZONE)" in up
    assert ':near_duplicate_of' not in up            # set in a second pass
    assert '"jd_embedding" = CASE WHEN EXCLUDED."jd_text" IS DISTINCT FROM t."jd_text" THEN NULL' in up
    b = snapshot.bucket_sql(_t("applied"))
    assert "left(md5(s.k), 2)" in b and 'COLLATE "C"' in b


def test_python_and_sql_bucket_hashes_agree_on_the_definition():
    rows = {"a": "h1", "b": "h2", "c": "h3"}
    got = snapshot.bucket_hashes_of(rows, 1)
    for b, h in got.items():
        members = sorted(v for k, v in rows.items() if hashlib.md5(k.encode()).hexdigest()[0] == b)
        assert h == hashlib.md5("".join(members).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------


def test_diff_reads_only_changed_rows_and_finds_deletes():
    t = _t("applied")
    src, copy = FakeDb(), FakeDb()
    for i in range(50):
        src.put(t, job_id=f"j{i}", user_status="pending")
        copy.put(t, job_id=f"j{i}", user_status="pending")
    assert snapshot.diff(t, src, copy).empty
    src.put(t, job_id="j3", user_status="applied")
    src.put(t, job_id="new", user_status="pending")
    del src.rows(t)["j7"]
    ch = snapshot.diff(t, src, copy)
    assert ch.upserts == ["j3", "new"] and ch.deletes == ["j7"]
    assert ch.buckets_changed <= 3


def test_unhashed_columns_do_not_make_a_row_changed():
    t = _t("ats_boards")
    src, copy = FakeDb(), FakeDb()
    for db in (src, copy):
        db.put(t, ats="lever", board_id="acme", source="guess", state="active_india", polled_at="x")
    src.put(t, ats="lever", board_id="acme", source="guess", state="active_india", polled_at="y")
    assert snapshot.diff(t, src, copy).empty


def test_guard_refuses_a_large_first_read():
    t = _t("applied")
    src = FakeDb()
    for i in range(10):
        src.put(t, job_id=f"j{i}", user_status="x" * 1000)
    ch = snapshot.diff(t, src, FakeDb(), known_is_empty=True)
    with pytest.raises(snapshot.TooBig):
        snapshot.guard(t, src, ch, max_bytes=500)
    assert snapshot.guard(t, src, ch, max_bytes=10**9) > 0
    assert snapshot.guard(t, src, Changes("applied", ["j1"], [], {}), max_bytes=1) is None  # small delta: not sized


# ---------------------------------------------------------------------------
# Backup and restore
# ---------------------------------------------------------------------------


def test_first_backup_is_full_then_deltas_then_nothing(tmp_path):
    t = _t("all_jobs")
    store, src = backup.DirStore(tmp_path), FakeDb()
    for i in range(30):
        _job(src, t, f"j{i}")
    r = backup.backup_table(t, src, store, now=T0)
    assert (r.kind, r.upserts, r.rows_after) == ("full", 30, 30)

    src.fetched.clear()
    r = backup.backup_table(t, src, store, now=T0 + timedelta(days=1))
    assert r.kind is None and src.fetched == []          # unchanged: nothing read, no file

    _job(src, t, "j5", jd_text="rewritten")
    _job(src, t, "j99")
    del src.rows(t)["j0"]
    r = backup.backup_table(t, src, store, now=T0 + timedelta(days=2))
    assert (r.kind, r.upserts, r.deletes) == ("delta", 2, 1)
    assert sorted(src.fetched) == ["j5", "j99"]

    m = backup.load_manifest(store, "all_jobs")
    assert [f["kind"] for f in m.files] == ["full", "delta"]
    cols, _pk, rows = backup.replay(store, m.files)
    assert set(rows) == set(src.rows(t))
    assert rows["j5"][cols.index("jd_text")] == "rewritten"


def test_dry_run_writes_nothing_and_sizes_the_read(tmp_path):
    t = _t("applied")
    store, src = backup.DirStore(tmp_path), FakeDb()
    src.put(t, job_id="j1", user_status="pending")
    r = backup.backup_table(t, src, store, now=T0, dry_run=True)
    assert r.kind == "full" and r.estimate_bytes > 0
    assert backup.load_manifest(store, "applied") is None and src.fetched == []


def test_compaction_starts_a_new_chain_and_old_chains_are_dropped(tmp_path):
    t = _t("applied")
    store, src = backup.DirStore(tmp_path), FakeDb()
    src.put(t, job_id="j0", user_status="pending")
    for day in range(9):
        src.put(t, job_id=f"d{day}", user_status="pending")
        backup.backup_table(t, src, store, now=T0 + timedelta(days=day), compact_after=2, keep_chains=2)
    m = backup.load_manifest(store, "applied")
    assert len(m.chains) == 2 and m.chains[-1][0]["kind"] == "full"
    kept = {f["key"] for c in m.chains for f in c}
    on_disk = {str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*.jsonl.gz")}
    assert on_disk == kept
    _cols, _pk, rows = backup.replay(store, m.files)
    assert set(rows) == set(src.rows(t))


def test_restore_point_in_time_and_into_empty_tables_only(tmp_path):
    jobs, applied = _t("all_jobs"), _t("applied")
    store, src = backup.DirStore(tmp_path), FakeDb()
    _job(src, jobs, "orig")
    _job(src, jobs, "dup", near_duplicate_of="orig")
    src.put(applied, job_id="orig", user_status="pending")
    for t in (jobs, applied):
        backup.backup_table(t, src, store, now=T0)
    src.put(applied, job_id="orig", user_status="applied")
    backup.backup_table(applied, src, store, now=T0 + timedelta(days=1))

    target = FakeDb()
    done = backup.restore([jobs, applied], store, target, log=lambda *_: None)
    assert done == {"all_jobs": 2, "applied": 1}
    a = target.rows(applied)["orig"]
    assert a[applied.columns.index("user_status")] == "applied"
    assert target.rows(jobs)["dup"][jobs.columns.index("near_duplicate_of")] == "orig"

    with pytest.raises(RuntimeError, match="already has"):
        backup.restore([jobs, applied], store, target, log=lambda *_: None)

    old = FakeDb()
    backup.restore([applied], store, old, at=T0 + timedelta(hours=1), log=lambda *_: None)
    assert old.rows(applied)["orig"][applied.columns.index("user_status")] == "pending"
    with pytest.raises(LookupError):
        backup.files_at(backup.load_manifest(store, "applied"), T0 - timedelta(days=1))


def test_a_schema_change_starts_a_new_chain(tmp_path):
    t = _t("applied")
    store, src = backup.DirStore(tmp_path), FakeDb()
    src.put(t, job_id="j1", user_status="pending")
    backup.backup_table(t, src, store, now=T0)
    narrower = snapshot.Table(t.name, t.digits, t.pk, t.columns[:-1], t.hashed[:-1], t.types,
                              t.as_text, t.self_fk, {})
    r = backup.backup_table(narrower, src, store, now=T0 + timedelta(days=1))
    assert r.kind == "full"
    assert len(backup.load_manifest(store, "applied").chains) == 2


class _FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, **kw):
        assert kw.get("ServerSideEncryption") == "AES256"
        self.objects[Key] = Body

    def upload_file(self, path, bucket, key, ExtraArgs=None):
        assert ExtraArgs == {"ServerSideEncryption": "AES256"}
        self.objects[key] = open(path, "rb").read()

    def download_fileobj(self, bucket, key, buf):
        if key not in self.objects:
            err = Exception("missing")
            err.response = {"Error": {"Code": "404"}}
            raise err
        buf.write(self.objects[key])

    def download_file(self, bucket, key, path):
        open(path, "wb").write(self.objects[key])

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)


def test_s3_store_keeps_everything_under_backups_db():
    s3 = _FakeS3()
    store = backup.S3Store(bucket="b", client=s3)
    t, src = _t("applied"), FakeDb()
    src.put(t, job_id="j1", user_status="pending")
    backup.backup_table(t, src, store, now=T0)
    assert all(k.startswith("backups/db/applied/") for k in s3.objects)
    assert backup.load_manifest(store, "applied").rows
    assert store.get_bytes("nope") is None


# ---------------------------------------------------------------------------
# Mirror
# ---------------------------------------------------------------------------


def test_mirror_pull_copies_changes_and_keeps_local_only_rows_unless_pruned():
    jobs, applied = _t("all_jobs"), _t("applied")
    src, local = FakeDb(), FakeDb()
    _job(src, jobs, "a")
    _job(src, jobs, "b", near_duplicate_of="a")
    src.put(applied, job_id="a", user_status="pending")
    out = mirror.pull([jobs, applied], src, local)
    assert [(p.table, p.upserts) for p in out] == [("all_jobs", 2), ("applied", 1)]
    assert local.rows(jobs)["b"][jobs.columns.index("near_duplicate_of")] == "a"

    src.fetched.clear()
    assert all(p.upserts == 0 for p in mirror.pull([jobs, applied], src, local))
    assert src.fetched == []

    _job(local, jobs, "laptop-only")
    _job(src, jobs, "b")   # the link is cleared on Neon
    out = mirror.pull([jobs], src, local)
    assert (out[0].upserts, out[0].local_only, out[0].deleted) == (1, 1, 0)
    assert local.rows(jobs)["b"][jobs.columns.index("near_duplicate_of")] is None
    assert "laptop-only" in local.rows(jobs)
    out = mirror.pull([jobs], src, local, prune=True)
    assert out[0].deleted == 1 and "laptop-only" not in local.rows(jobs)


def test_mirror_dry_run_reads_no_rows():
    t = _t("applied")
    src, local = FakeDb(), FakeDb()
    src.put(t, job_id="a", user_status="pending")
    out = mirror.pull([t], src, local, dry_run=True)
    assert out[0].upserts == 1 and out[0].estimate_bytes > 0
    assert src.fetched == [] and local.rows(t) == {}


# ---------------------------------------------------------------------------
# CLI safety
# ---------------------------------------------------------------------------


def test_mirror_refuses_neon_or_the_main_database(monkeypatch, capsys):
    from src.cli import mirror as cli

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/main")
    monkeypatch.setenv("MIRROR_DATABASE_URL", "postgresql://u:p@localhost/main")
    assert cli.main(["pull"]) == 2
    monkeypatch.setenv("MIRROR_DATABASE_URL", "postgresql://u:p@ep-x-pooler.c-2.aws.neon.tech/neondb")
    assert cli.main(["pull"]) == 2
    monkeypatch.delenv("MIRROR_DATABASE_URL")
    assert cli.main(["pull"]) == 2
    assert "MIRROR_DATABASE_URL" in capsys.readouterr().err


def test_restore_refuses_neon(tmp_path, capsys):
    from src.cli import dbbackup

    rc = dbbackup.main(["restore", "--dir", str(tmp_path), "--to",
                        "postgresql://u:p@ep-x-pooler.c-2.aws.neon.tech/neondb"])
    assert rc == 2 and "allow-neon" in capsys.readouterr().err


def test_status_reports_an_empty_backup(tmp_path, capsys):
    from src.cli import dbbackup

    assert dbbackup.main(["status", "--dir", str(tmp_path), "--tables", "applied"]) == 0
    assert "applied: no backup" in capsys.readouterr().out


def test_workflow_runs_daily_and_a_manual_run_is_a_dry_run():
    import yaml

    wf = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "db-backup.yml")))
    on = wf.get("on", wf.get(True))
    # Once a day (turned on 2026-12-04) ...
    assert [s["cron"] for s in on["schedule"]] == ["30 17 * * *"]
    # ... and by hand it still only sizes the change unless told otherwise.
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    step = next(s for s in wf["jobs"]["backup"]["steps"] if s.get("name") == "Back up")
    assert 'github.event_name }}" != "schedule"' in step["run"]   # a scheduled run is a real backup


# ---------------------------------------------------------------------------
# End to end on real Postgres (opt-in)
# ---------------------------------------------------------------------------

SRC_URL = os.environ.get("SNAPSHOT_TEST_SOURCE_URL")
DST_URL = os.environ.get("SNAPSHOT_TEST_TARGET_URL")


@pytest.mark.skipif(not (SRC_URL and DST_URL), reason="needs two throwaway Postgres databases")
def test_end_to_end_backup_restore_and_mirror_on_postgres(tmp_path):
    from sqlalchemy import create_engine, text

    from src.state.snapshot import PgSide, database_url

    tables = snapshot.resolve_all(["all_jobs", "applied", "ats_boards", "master_bullets", "parse_eval"])
    se, de = create_engine(database_url(SRC_URL)), create_engine(database_url(DST_URL))
    for e in (se, de):
        with e.begin() as c:
            c.execute(text("TRUNCATE all_jobs, applied, not_applied, ats_boards, master_bullets, parse_eval, "
                           "render_cache, processing_queue CASCADE"))
    vec = "[" + ",".join(str(round(0.001 * i - 0.1, 6)) for i in range(384)) + "]"
    with se.begin() as c:
        c.execute(text(
            "INSERT INTO all_jobs (job_id, company, role, site, jd_text, jd_embedding, required_skills, "
            "posted_at, salary_min_lpa) VALUES "
            "('orig', 'Acme', 'SWE', 'linkedin', 'advert ü', CAST(:v AS vector), "
            " '[{\"name\": \"Python\", \"w\": 0.1234567890123456789}]', '2026-11-30 10:00:01.123456+05:30', 12.3), "
            "('dup', 'Acme', 'SWE', 'linkedin', 'advert 2', NULL, NULL, NULL, 1e-7)"), {"v": vec})
        c.execute(text("UPDATE all_jobs SET near_duplicate_of = 'orig' WHERE job_id = 'dup'"))
        c.execute(text("INSERT INTO applied (job_id, selection_json, user_status) VALUES "
                       "('orig', '{\"b\": [1, 2.5]}', 'pending')"))
        c.execute(text("INSERT INTO ats_boards (ats, board_id, source, state, polled_at, locations) VALUES "
                       "('lever', 'acme', 'guess', 'active_india', now(), '{\"Pune\": 3}')"))
        c.execute(text("INSERT INTO master_bullets (bullet_id, parent_id, parent_type, text, embedding) "
                       "VALUES ('b1', 'e1', 'work', 'Built it', CAST(:v AS vector))"), {"v": vec})
        c.execute(text("INSERT INTO parse_eval (job_id, variant, provider, model, prompt_sent, prompt_chars, "
                       "jd_chars, latency_ms) VALUES ('orig', 'v', 'p', 'm', 'x', 1, 1, 5)"))

    def hashes(e):
        with e.connect() as c, c.begin():
            side = PgSide(c)
            return {t.name: side.bucket_hashes(t) for t in tables}

    store = backup.DirStore(tmp_path)
    with se.connect() as c, c.begin():
        side = PgSide(c)
        for t in tables:
            assert backup.backup_table(t, side, store, now=T0).kind == "full"
    with de.connect() as c, c.begin():
        backup.restore(tables, store, PgSide(c), log=lambda *_: None)
    assert hashes(se) == hashes(de)                  # the copy hashes exactly like the original
    with de.connect() as c:
        assert c.execute(text("SELECT near_duplicate_of FROM all_jobs WHERE job_id='dup'")).scalar() == "orig"
        assert c.execute(text("SELECT embedding IS NOT NULL FROM master_bullets")).scalar()

    # The mirror after a restore reads nothing; then only what changed.
    with se.connect() as s, s.begin(), de.connect() as d, d.begin():
        assert all(p.upserts == 0 for p in mirror.pull(tables, PgSide(s), PgSide(d)))
    with de.begin() as c:
        c.execute(text("UPDATE all_jobs SET jd_embedding = CAST(:v AS vector)"), {"v": vec})
    with se.begin() as c:
        c.execute(text("UPDATE all_jobs SET jd_text = 'changed' WHERE job_id = 'orig'"))
        c.execute(text("UPDATE ats_boards SET polled_at = now() + interval '1 hour', etag = 'e2'"))
        c.execute(text("UPDATE applied SET user_status = 'applied'"))
    with se.connect() as s, s.begin(), de.connect() as d, d.begin():
        out = {p.table: p.upserts for p in mirror.pull(tables, PgSide(s), PgSide(d))}
    assert out == {"all_jobs": 1, "applied": 1, "ats_boards": 0, "master_bullets": 0, "parse_eval": 0}
    with de.connect() as c:
        emb = dict(c.execute(text("SELECT job_id, jd_embedding IS NULL FROM all_jobs")).all())
    assert emb == {"orig": True, "dup": False}       # stale embedding cleared, the other kept
