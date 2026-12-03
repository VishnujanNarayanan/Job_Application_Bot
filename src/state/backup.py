"""Daily backup of the tables only we can rebuild, to S3, read incrementally (#201).

Layout under ``s3://{bucket}/backups/db/`` (or any directory, for tests and
for a laptop copy)::

    <table>/manifest.json.gz          what the backup holds (written last)
    <table>/<stamp>-full.jsonl.gz     every row, at the start of a chain
    <table>/<stamp>-delta.jsonl.gz    rows changed since, and deleted keys

A data file is gzip JSON lines: a header ``{"table", "kind", "at", "columns",
"pk"}``, then ``{"u": [values in columns order]}`` per changed row and
``{"d": "<key>"}`` per deleted key. The manifest keeps every row's hash, so a
run asks Neon only for what changed (src.state.snapshot), and the chains:
replaying a chain's files in order gives the table as it was at the last of
them, and any earlier file's time can be restored too.

After ``compact_after`` deltas the chain is merged into a new full file from
the backup's own files (S3 reads, no Neon transfer). The last ``keep_chains``
chains are kept, older files deleted: about two weeks a chain, so six weeks of
daily restore points by default.

Nothing here writes to the database except ``restore``, and it refuses a Neon
URL unless told otherwise.
"""

from __future__ import annotations

import gzip
import io
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol

from src.state.snapshot import (
    PgSide,
    Table,
    bucket_hashes_of,
    bucket_of,
    diff,
    guard,
)

PREFIX = "backups/db"
COMPACT_AFTER = 14
KEEP_CHAINS = 3


# ---------------------------------------------------------------------------
# Where the files go
# ---------------------------------------------------------------------------


class Store(Protocol):
    def get_bytes(self, key: str) -> bytes | None: ...

    def put_bytes(self, key: str, data: bytes) -> None: ...

    def put_file(self, key: str, path: Path) -> None: ...

    def get_file(self, key: str, path: Path) -> None: ...

    def delete(self, key: str) -> None: ...


class DirStore:
    """A local directory: tests, and a backup kept on the laptop."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _p(self, key: str) -> Path:
        return self.root / key

    def get_bytes(self, key):
        p = self._p(key)
        return p.read_bytes() if p.is_file() else None

    def put_bytes(self, key, data):
        p = self._p(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def put_file(self, key, path):
        self.put_bytes(key, Path(path).read_bytes())

    def get_file(self, key, path):
        data = self.get_bytes(key)
        if data is None:
            raise FileNotFoundError(key)
        Path(path).write_bytes(data)

    def delete(self, key):
        self._p(key).unlink(missing_ok=True)

    def __str__(self):
        return str(self.root)


class S3Store:
    """The asset bucket (``aws.s3_bucket``), under ``backups/db/``: the same
    bucket, credentials and IAM grant (Get/Put/DeleteObject, no listing) as
    ``src.cli.assets``. The manifest names every file, so nothing is listed."""

    def __init__(self, bucket: str | None = None, prefix: str = PREFIX, client=None):
        if client is None:
            from src.aws.iam_session import get_session

            client = get_session().client("s3")
        if bucket is None:
            from src.config import settings

            bucket = settings.aws.s3_bucket
        self.s3, self.bucket, self.prefix = client, bucket, prefix.rstrip("/")

    def _k(self, key):
        return f"{self.prefix}/{key}"

    def get_bytes(self, key):
        buf = io.BytesIO()
        try:
            self.s3.download_fileobj(self.bucket, self._k(key), buf)
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return buf.getvalue()

    def put_bytes(self, key, data):
        self.s3.put_object(Bucket=self.bucket, Key=self._k(key), Body=data,
                           ServerSideEncryption="AES256")

    def put_file(self, key, path):
        self.s3.upload_file(str(path), self.bucket, self._k(key),
                            ExtraArgs={"ServerSideEncryption": "AES256"})

    def get_file(self, key, path):
        self.s3.download_file(self.bucket, self._k(key), str(path))

    def delete(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=self._k(key))

    def __str__(self):
        return f"s3://{self.bucket}/{self.prefix}"


# ---------------------------------------------------------------------------
# The manifest: what the backup holds
# ---------------------------------------------------------------------------


@dataclass
class Manifest:
    table: str
    signature: dict[str, Any]
    rows: dict[str, str]                 # key -> row hash, as of the last file
    chains: list[list[dict[str, Any]]]   # oldest first; each starts with a full file

    @property
    def files(self) -> list[dict[str, Any]]:
        return self.chains[-1] if self.chains else []

    def to_bytes(self) -> bytes:
        return gzip.compress(json.dumps({
            "version": 1, "table": self.table, "signature": self.signature,
            "rows": self.rows, "chains": self.chains}, separators=(",", ":")).encode())

    @classmethod
    def from_bytes(cls, data: bytes) -> "Manifest":
        d = json.loads(gzip.decompress(data))
        return cls(d["table"], d["signature"], d["rows"], d["chains"])


def manifest_key(table: str) -> str:
    return f"{table}/manifest.json.gz"


def load_manifest(store: Store, table: str) -> Manifest | None:
    data = store.get_bytes(manifest_key(table))
    return Manifest.from_bytes(data) if data else None


class ManifestKnown:
    """The backup's side of a diff, answered from the manifest's row hashes."""

    def __init__(self, rows: dict[str, str]):
        self.rows = rows

    def bucket_hashes(self, t: Table) -> dict[str, str]:
        return bucket_hashes_of(self.rows, t.digits)

    def row_hashes(self, t: Table, buckets):
        if buckets is None:
            return dict(self.rows)
        return {k: h for k, h in self.rows.items() if bucket_of(k, t.digits) in buckets}


# ---------------------------------------------------------------------------
# Data files
# ---------------------------------------------------------------------------


def _stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class _Writer:
    def __init__(self, t: Table, kind: str, now: datetime):
        fd, self.path = tempfile.mkstemp(suffix=".jsonl.gz")
        os.close(fd)
        self.f = gzip.open(self.path, "wt", encoding="utf-8")
        self.upserts = self.deletes = 0
        self._line({"table": t.name, "kind": kind, "at": now.isoformat(),
                    "columns": list(t.columns), "pk": list(t.pk)})

    def _line(self, obj):
        self.f.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")

    def upsert(self, values):
        self._line({"u": values})
        self.upserts += 1

    def delete(self, key):
        self._line({"d": key})
        self.deletes += 1

    def close(self) -> int:
        self.f.close()
        return os.path.getsize(self.path)


def read_file(store: Store, key: str) -> Iterator[dict]:
    """The lines of one data file, header first."""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "f.jsonl.gz"
        store.get_file(key, p)
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for line in f:
                yield json.loads(line)


def replay(store: Store, files: list[dict[str, Any]]) -> tuple[list[str], list[str], dict[str, list]]:
    """(columns, pk, {key: values}) after applying ``files`` in order."""
    from src.state.snapshot import key_of

    columns: list[str] = []
    pk: list[str] = []
    rows: dict[str, list] = {}
    for f in files:
        it = read_file(store, f["key"])
        head = next(it)
        if head["kind"] == "full":
            rows = {}
        if head["columns"] != columns:
            # A column added or dropped between files: re-shape what is held.
            rows = {k: [dict(zip(columns, v)).get(c) for c in head["columns"]] for k, v in rows.items()}
            columns = head["columns"]
        pk = head["pk"]
        idx = [columns.index(c) for c in pk]
        for line in it:
            if "u" in line:
                v = line["u"]
                rows[key_of(v[i] for i in idx)] = v
            else:
                rows.pop(line["d"], None)
    return columns, pk, rows


# ---------------------------------------------------------------------------
# Backing up one table
# ---------------------------------------------------------------------------


@dataclass
class Result:
    table: str
    kind: str | None          # "full", "delta", or None when nothing changed
    upserts: int = 0
    deletes: int = 0
    file_bytes: int = 0
    buckets_changed: int = 0
    buckets_total: int = 0
    rows_after: int = 0
    compacted: bool = False
    estimate_bytes: int | None = None   # dry runs: what reading the rows would cost


def backup_table(t: Table, source: PgSide, store: Store, *, now: datetime | None = None,
                 compact_after: int = COMPACT_AFTER, keep_chains: int = KEEP_CHAINS,
                 dry_run: bool = False, max_bytes: int | None = None) -> Result:
    now = now or datetime.now(timezone.utc)
    m = load_manifest(store, t.name)
    fresh = m is None or m.signature != t.signature or not m.chains
    if fresh:
        m = Manifest(t.name, t.signature, {}, (m.chains if m else []))
    ch = diff(t, source, ManifestKnown(m.rows), known_is_empty=fresh)
    res = Result(t.name, None, len(ch.upserts), len(ch.deletes), 0,
                 ch.buckets_changed, ch.buckets_total, len(m.rows))
    if (ch.empty and not fresh) or dry_run:
        res.kind = None if ch.empty and not fresh else ("full" if fresh else "delta")
        if dry_run:
            res.estimate_bytes = source.fetch_bytes(t, ch.upserts) if ch.upserts else 0
        return res

    guard(t, source, ch, max_bytes)
    kind = "full" if fresh else "delta"
    w = _Writer(t, kind, now)
    try:
        rows = {} if fresh else dict(m.rows)
        for k, h, values in source.fetch(t, ch.upserts):
            w.upsert(values)
            rows[k] = h
        for k in ch.deletes:
            w.delete(k)
            rows.pop(k, None)
        size = w.close()
        key = f"{t.name}/{_stamp(now)}-{kind}.jsonl.gz"
        store.put_file(key, Path(w.path))
    finally:
        Path(w.path).unlink(missing_ok=True)

    entry = {"key": key, "kind": kind, "at": now.isoformat(), "upserts": w.upserts,
             "deletes": w.deletes, "bytes": size}
    if fresh:
        m.chains.append([entry])
    else:
        m.chains[-1].append(entry)
    m.rows = rows
    res.kind, res.file_bytes, res.rows_after = kind, size, len(rows)
    res.upserts, res.deletes = w.upserts, w.deletes

    if len(m.chains[-1]) - 1 >= compact_after:
        _compact(t, m, store, now)
        res.compacted = True
    dropped = m.chains[:-keep_chains] if keep_chains else []
    m.chains = m.chains[-keep_chains:] if keep_chains else m.chains
    store.put_bytes(manifest_key(t.name), m.to_bytes())   # last: the files it names exist
    for chain in dropped:
        for f in chain:
            try:
                store.delete(f["key"])
            except Exception:  # noqa: BLE001 - an orphan file only costs storage
                pass
    return res


def _compact(t: Table, m: Manifest, store: Store, now: datetime) -> None:
    """Start a new chain with one full file merged from the current chain."""
    columns, _pk, rows = replay(store, m.chains[-1])
    w = _Writer(t, "full", now)
    try:
        for v in rows.values():
            w.upsert([dict(zip(columns, v)).get(c) for c in t.columns] if columns != list(t.columns) else v)
        size = w.close()
        key = f"{t.name}/{_stamp(now)}-full-compact.jsonl.gz"
        store.put_file(key, Path(w.path))
    finally:
        Path(w.path).unlink(missing_ok=True)
    m.chains.append([{"key": key, "kind": "full", "at": now.isoformat(), "upserts": w.upserts,
                      "deletes": 0, "bytes": size, "compacted": True}])


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------


def files_at(m: Manifest, at: datetime | None) -> list[dict[str, Any]]:
    """The files to replay for the table as it was at ``at`` (None = latest)."""
    if at is None:
        return m.files
    for chain in reversed(m.chains):
        if datetime.fromisoformat(chain[0]["at"]) <= at:
            return [f for f in chain if datetime.fromisoformat(f["at"]) <= at]
    raise LookupError(f"{m.table}: the backup holds nothing as old as {at.isoformat()}")


def restore(tables: list[Table], store: Store, target: PgSide, *, at: datetime | None = None,
            replace: bool = False, log=print) -> dict[str, int]:
    """Load each table's backup into ``target`` (tables in foreign-key order).

    The target must already have the schema (``alembic upgrade head``). Its
    tables must be empty, or ``replace`` deletes their rows first (children
    first). Runs in the caller's transaction: all or nothing.
    """
    from sqlalchemy import text

    manifests = {}
    for t in tables:
        m = load_manifest(store, t.name)
        if m is None:
            log(f"{t.name}: no backup in {store}; skipped")
            continue
        manifests[t.name] = m
    present = [t for t in tables if t.name in manifests]
    for t in reversed(present):
        n = target.count(t)
        if n and not replace:
            raise RuntimeError(f"{t.name} already has {n} rows; restore into empty tables or pass --replace")
        if n:
            target.conn.execute(text(f'DELETE FROM "{t.name}"'))
    done = {}
    for t in present:
        columns, _pk, rows = replay(store, files_at(manifests[t.name], at))
        keep = [c for c in columns if c in t.columns]
        sub = Table(t.name, t.digits, t.pk, tuple(keep), t.hashed, t.types, t.as_text,
                    tuple(c for c in t.self_fk if c in keep), {})
        idx = [columns.index(c) for c in keep]
        values = [[v[i] for i in idx] for v in rows.values()]
        for i in range(0, len(values), 1000):
            target.upsert(sub, values[i:i + 1000], self_fk=False)
        target.set_self_fk(sub, [v for v in values if any(v[keep.index(c)] is not None for c in sub.self_fk)])
        done[t.name] = len(values)
        log(f"{t.name}: {len(values)} rows restored")
    return done
