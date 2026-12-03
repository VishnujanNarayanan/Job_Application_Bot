"""Incremental table copies that read little from Neon (#201).

Shared by the S3 backup (``src.cli.dbbackup``) and the laptop mirror
(``src.cli.mirror``). Both ask the same question each run: which rows changed
since the copy was last brought up to date? Neon bills every byte a query
returns (5 GiB a month on the free plan), so the answer is found from hashes
before any row is read:

1. **Bucket hashes.** Rows are split into buckets by the first ``digits`` hex
   characters of ``md5(primary key)``, and Neon returns one md5 per bucket
   (the md5 of its row hashes in order): 16**digits short rows per table,
   about 225 KB at 3 digits.
2. **Row hashes**, only for buckets whose hash differs from the copy's.
3. **Rows**, only those whose hash differs; keys the copy holds but Neon no
   longer does are deletes.

A first copy reads every row once; after that a run reads the hashes plus the
rows that changed. A row's hash is computed the same way on any Postgres
(``SET LOCAL`` pins the time zone, date and float formats), so a copy that is
itself a Postgres database (the mirror) answers steps 1 and 2 with the same
SQL, and the S3 backup keeps the row hashes in its manifest instead.

Which tables, and which columns:

* ``exclude``: never read. ``all_jobs.jd_embedding`` is ~4 KB a row as text
  (~50 MB in all) and is recomputed locally (``python -m src.cli.reembed``).
* ``unhashed``: read with the row, but a change to them alone does not make
  the row "changed": the poller rewrites ``ats_boards`` poll state every run,
  and copying 58k boards a day for that would cost more than it saves. The
  copy's values lag until the row changes for another reason; NULLs there
  only make the next poll of that board a full one.
* ``derived``: an excluded column computed from another one (the JD
  embedding from the JD text). An upsert that changes the source clears the
  copy's derived value so it is recomputed instead of left stale.

Values travel as text where Python would not give them back exactly (JSONB,
vectors), and every insert casts each value to its column's type, so a row
copied to another Postgres hashes the same there.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Protocol

SEP = "\x1f"  # between the parts of a composite key, in SQL and Python alike

#: SQL that makes row text, and so row hashes, the same on every server.
SESSION_SETTINGS = (
    "SET LOCAL TimeZone = 'UTC'",
    "SET LOCAL DateStyle = 'ISO, MDY'",
    "SET LOCAL IntervalStyle = 'postgres'",
    "SET LOCAL extra_float_digits = 1",
    "SET LOCAL bytea_output = 'hex'",
)


@dataclass(frozen=True)
class TableSpec:
    name: str
    digits: int = 2
    exclude: tuple[str, ...] = ()
    unhashed: tuple[str, ...] = ()
    derived: dict[str, str] = field(default_factory=dict)


#: Every table that only we can rebuild, in the order a backup reads them.
#: Left out: ats_postings (261k rows, ~130 MB; the next poll rebuilds it, and
#: every open posting's last_seen_at changes each poll), render_cache (points
#: at S3 renders that expire in a month; rebuilt on demand), processing_queue
#: (transient). ats_postings can still be named explicitly (OPTIONAL).
SPECS: dict[str, TableSpec] = {s.name: s for s in (
    TableSpec("all_jobs", digits=3, exclude=("jd_embedding",), derived={"jd_embedding": "jd_text"}),
    TableSpec("applied", digits=2),
    TableSpec("not_applied", digits=3),
    TableSpec("ats_boards", digits=3,
              unhashed=("polled_at", "poll_error", "tier", "next_poll_at", "etag", "list_fp")),
    TableSpec("ats_probes", digits=3),
    TableSpec("skill_vocabulary", digits=2),
    TableSpec("parse_eval", digits=2),
    # The profile tables keep their embeddings: ~19 MB once, rarely changed,
    # and a restored profile with NULL vectors would not be re-embedded by
    # master_profile.rebuild (it compares text).
    TableSpec("master_bullets", digits=2),
    TableSpec("master_title_aliases", digits=2),
    TableSpec("master_summaries", digits=1),
    TableSpec("master_meta", digits=1),
    TableSpec("company_cooldown", digits=1),
    TableSpec("search_rotation_state", digits=1),
    TableSpec("portal_health", digits=1),
)}
OPTIONAL: dict[str, TableSpec] = {
    "ats_postings": TableSpec("ats_postings", digits=4, unhashed=("last_seen_at",)),
}
DEFAULT_TABLES: tuple[str, ...] = tuple(SPECS)


def spec_for(name: str) -> TableSpec:
    if name in SPECS:
        return SPECS[name]
    if name in OPTIONAL:
        return OPTIONAL[name]
    raise KeyError(f"no snapshot spec for table {name!r}; known: {', '.join([*SPECS, *OPTIONAL])}")


# ---------------------------------------------------------------------------
# A spec resolved against the ORM metadata
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Table:
    name: str
    digits: int
    pk: tuple[str, ...]
    columns: tuple[str, ...]          # read and copied, table order
    hashed: tuple[str, ...]           # the subset whose change makes a row "changed"
    types: dict[str, str]             # column -> SQL type for CAST
    as_text: frozenset[str]           # read as ::text (JSONB, vector)
    self_fk: tuple[str, ...]          # columns referencing this same table
    derived: dict[str, str]

    @property
    def signature(self) -> dict[str, Any]:
        """What a stored copy must match to be diffed against (else start over)."""
        return {"digits": self.digits, "pk": list(self.pk), "columns": list(self.columns),
                "hashed": list(self.hashed)}


def resolve(spec: TableSpec, metadata=None) -> Table:
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.dialects.postgresql import JSONB

    if metadata is None:
        from src.state.models import Base

        metadata = Base.metadata
    t = metadata.tables[spec.name]
    dialect = postgresql.dialect()
    cols = [c for c in t.columns if c.name not in spec.exclude]
    unknown = (set(spec.exclude) | set(spec.unhashed)) - {c.name for c in t.columns}
    if unknown:
        raise KeyError(f"{spec.name}: no such columns {sorted(unknown)}")
    types, as_text = {}, set()
    for c in cols:
        types[c.name] = c.type.compile(dialect=dialect)
        if isinstance(c.type, JSONB) or types[c.name].upper().startswith("VECTOR"):
            as_text.add(c.name)
    self_fk = tuple(c.name for c in cols
                    if any(fk.column.table is t for fk in c.foreign_keys))
    return Table(
        name=spec.name, digits=spec.digits,
        pk=tuple(c.name for c in t.primary_key.columns),
        columns=tuple(c.name for c in cols),
        hashed=tuple(c.name for c in cols if c.name not in spec.unhashed),
        types=types, as_text=frozenset(as_text), self_fk=self_fk,
        derived=dict(spec.derived),
    )


def resolve_all(names: Iterable[str] | None = None, metadata=None) -> list[Table]:
    """Resolved specs in foreign-key order (parents first)."""
    if metadata is None:
        from src.state.models import Base

        metadata = Base.metadata
    wanted = list(names or DEFAULT_TABLES)
    order = [t.name for t in metadata.sorted_tables]
    wanted.sort(key=lambda n: order.index(n) if n in order else len(order))
    return [resolve(spec_for(n), metadata) for n in wanted]


# ---------------------------------------------------------------------------
# Keys and hashes, the same in Python and SQL
# ---------------------------------------------------------------------------


def key_of(values: Iterable[Any]) -> str:
    """A primary key as one string: its parts as text, joined by SEP."""
    return SEP.join(str(v) for v in values)


def bucket_of(key: str, digits: int) -> str:
    return hashlib.md5(key.encode()).hexdigest()[:digits]


def bucket_hashes_of(rows: dict[str, str], digits: int) -> dict[str, str]:
    """{bucket: md5 of its row hashes, sorted}: what step 1 asks Neon for."""
    groups: dict[str, list[str]] = {}
    for k, h in rows.items():
        groups.setdefault(bucket_of(k, digits), []).append(h)
    return {b: hashlib.md5("".join(sorted(hs)).encode()).hexdigest() for b, hs in groups.items()}


def _q(name: str) -> str:
    return f'"{name}"'


def _pk_text(t: Table, alias: str = "t") -> str:
    parts = [f"{alias}.{_q(c)}::text" for c in t.pk]
    return parts[0] if len(parts) == 1 else f"concat_ws(chr(31), {', '.join(parts)})"


def _row_hash(t: Table, alias: str = "t") -> str:
    return f"md5(ROW({', '.join(f'{alias}.{_q(c)}' for c in t.hashed)})::text)"


def bucket_sql(t: Table) -> str:
    return (f"SELECT left(md5(s.k), {t.digits}) AS b, "
            f"md5(string_agg(s.h, '' ORDER BY s.h COLLATE \"C\")) AS h "
            f"FROM (SELECT {_pk_text(t)} AS k, {_row_hash(t)} AS h FROM {_q(t.name)} t) s GROUP BY 1")


def row_hash_sql(t: Table, *, all_rows: bool) -> str:
    where = "" if all_rows else f" WHERE left(md5({_pk_text(t)}), {t.digits}) = ANY(CAST(:buckets AS text[]))"
    return f"SELECT {_pk_text(t)} AS k, {_row_hash(t)} AS h FROM {_q(t.name)} t{where}"


def _select_list(t: Table) -> str:
    return ", ".join(f"t.{_q(c)}::text" if c in t.as_text else f"t.{_q(c)}" for c in t.columns)


def _match(t: Table) -> str:
    """Rows whose key is one of ``:k0, :k1, ...`` (one array per key column),
    written so the primary key index can be used."""
    arrays = ", ".join(f"CAST(:k{i} AS {t.types[c]}[])" for i, c in enumerate(t.pk))
    return f"({', '.join(f't.{_q(c)}' for c in t.pk)}) IN (SELECT * FROM unnest({arrays}))"


def key_params(t: Table, keys: list[str]) -> dict[str, list]:
    """``:k0, :k1, ...`` for _match from key_of() strings."""
    parts = [k.split(SEP) for k in keys]
    out = {}
    for i, c in enumerate(t.pk):
        ints = t.types[c].upper() in ("BIGINT", "INTEGER", "SMALLINT")
        out[f"k{i}"] = [int(p[i]) if ints else p[i] for p in parts]
    return out


def fetch_sql(t: Table) -> str:
    return (f"SELECT {_pk_text(t)} AS k, {_row_hash(t)} AS h, {_select_list(t)} "
            f"FROM {_q(t.name)} t WHERE {_match(t)}")


def size_sql(t: Table) -> str:
    """Bytes the rows for the keys would take as text: the cost of fetching them."""
    return (f"SELECT count(*), coalesce(sum(octet_length(ROW({_select_list(t)})::text)), 0) "
            f"FROM {_q(t.name)} t WHERE {_match(t)}")


def upsert_sql(t: Table, columns: Iterable[str]) -> str:
    cols = [c for c in columns if c not in t.self_fk]
    values = ", ".join(f"CAST(:{c} AS {t.types[c]})" for c in cols)
    sets = [f"{_q(c)} = EXCLUDED.{_q(c)}" for c in cols if c not in t.pk]
    for d, src in t.derived.items():
        if src in cols:
            sets.append(f"{_q(d)} = CASE WHEN EXCLUDED.{_q(src)} IS DISTINCT FROM t.{_q(src)} "
                        f"THEN NULL ELSE t.{_q(d)} END")
    action = f"DO UPDATE SET {', '.join(sets)}" if sets else "DO NOTHING"
    return (f"INSERT INTO {_q(t.name)} AS t ({', '.join(_q(c) for c in cols)}) VALUES ({values}) "
            f"ON CONFLICT ({', '.join(_q(c) for c in t.pk)}) {action}")


def self_fk_sql(t: Table, col: str) -> str:
    return (f"UPDATE {_q(t.name)} AS t SET {_q(col)} = CAST(:v AS {t.types[col]}) "
            f"WHERE {_pk_text(t)} = :k")


def delete_sql(t: Table) -> str:
    return f"DELETE FROM {_q(t.name)} t WHERE {_match(t)}"


# ---------------------------------------------------------------------------
# The two sides of a diff
# ---------------------------------------------------------------------------


class Known(Protocol):
    """What a copy knows of its own rows."""

    def bucket_hashes(self, t: Table) -> dict[str, str]: ...

    def row_hashes(self, t: Table, buckets: set[str] | None) -> dict[str, str]: ...


class Source(Known, Protocol):
    def fetch(self, t: Table, keys: list[str]) -> Iterator[tuple[str, str, list[Any]]]: ...

    def fetch_bytes(self, t: Table, keys: list[str]) -> int: ...


def _json_value(v: Any) -> Any:
    """A fetched value as JSON: timestamps as ISO text (cast back on insert)."""
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if v.__class__.__name__ == "Decimal":
        return str(v)
    return v


class PgSide:
    """A Postgres database (Neon, or the mirror), on one connection in one
    transaction with the hashing settings pinned."""

    chunk = 500

    def __init__(self, conn):
        from sqlalchemy import text

        self.conn = conn
        for s in SESSION_SETTINGS:
            conn.execute(text(s))

    def _all(self, sql: str, **params) -> list:
        from sqlalchemy import text

        return self.conn.execute(text(sql), params).all()

    def bucket_hashes(self, t: Table) -> dict[str, str]:
        return {b: h for b, h in self._all(bucket_sql(t))}

    def row_hashes(self, t: Table, buckets: set[str] | None) -> dict[str, str]:
        if buckets is None:
            return {k: h for k, h in self._all(row_hash_sql(t, all_rows=True))}
        if not buckets:
            return {}
        return {k: h for k, h in self._all(row_hash_sql(t, all_rows=False), buckets=sorted(buckets))}

    def fetch(self, t: Table, keys: list[str]) -> Iterator[tuple[str, str, list[Any]]]:
        for i in range(0, len(keys), self.chunk):
            part = keys[i:i + self.chunk]
            for row in self._all(fetch_sql(t), **key_params(t, part)):
                yield row[0], row[1], [_json_value(v) for v in row[2:]]

    def fetch_bytes(self, t: Table, keys: list[str]) -> int:
        total = 0
        for i in range(0, len(keys), 5000):
            total += int(self._all(size_sql(t), **key_params(t, keys[i:i + 5000]))[0][1])
        return total

    # --- writing (the mirror, or a restore target) -------------------------

    def upsert(self, t: Table, rows: list[list[Any]], *, self_fk: bool = True) -> int:
        """Insert or update rows given in ``t.columns`` order.

        Columns that reference the same table (all_jobs.near_duplicate_of)
        are left out of the insert and set afterwards, so a row may point at
        one later in the batch. With ``self_fk=False`` the caller does that
        itself with :meth:`set_self_fk` once every chunk is in.
        """
        from sqlalchemy import text

        if not rows:
            return 0
        dicts = [dict(zip(t.columns, r)) for r in rows]
        self.conn.execute(text(upsert_sql(t, t.columns)), dicts)
        if self_fk:
            self.set_self_fk(t, rows)
        return len(rows)

    def set_self_fk(self, t: Table, rows: list[list[Any]]) -> None:
        from sqlalchemy import text

        if not rows:
            return
        idx = [t.columns.index(c) for c in t.pk]
        for col in t.self_fk:
            i = t.columns.index(col)
            self.conn.execute(text(self_fk_sql(t, col)),
                              [{"k": key_of(r[j] for j in idx), "v": r[i]} for r in rows])

    def delete(self, t: Table, keys: list[str]) -> int:
        from sqlalchemy import text

        n = 0
        for i in range(0, len(keys), 1000):
            n += self.conn.execute(text(delete_sql(t)), key_params(t, keys[i:i + 1000])).rowcount or 0
        return n

    def count(self, t: Table) -> int:
        return int(self._all(f"SELECT count(*) FROM {_q(t.name)}")[0][0])


# ---------------------------------------------------------------------------
# The diff
# ---------------------------------------------------------------------------


@dataclass
class Changes:
    table: str
    upserts: list[str]           # keys to read from the source
    deletes: list[str]           # keys the copy has and the source does not
    source_hashes: dict[str, str]  # row hashes read in step 2 (changed buckets only)
    buckets_changed: int = 0
    buckets_total: int = 0
    first: bool = False

    @property
    def empty(self) -> bool:
        return not (self.upserts or self.deletes)


def diff(t: Table, source: Known, known: Known, *, known_is_empty: bool = False) -> Changes:
    """Which keys the copy must read or drop to match the source."""
    if known_is_empty:
        src = source.row_hashes(t, None)
        return Changes(t.name, sorted(src), [], src, len(bucket_hashes_of(src, t.digits)),
                       len(bucket_hashes_of(src, t.digits)), first=True)
    sb, kb = source.bucket_hashes(t), known.bucket_hashes(t)
    changed = {b for b in sb.keys() | kb.keys() if sb.get(b) != kb.get(b)}
    if not changed:
        return Changes(t.name, [], [], {}, 0, len(sb))
    src, old = source.row_hashes(t, changed), known.row_hashes(t, changed)
    ups = sorted(k for k, h in src.items() if old.get(k) != h)
    dels = sorted(k for k in old if k not in src)
    return Changes(t.name, ups, dels, src, len(changed), len(sb))


class TooBig(RuntimeError):
    """Reading the changed rows would cost more transfer than allowed."""


#: Above this many rows a change set is sized (one aggregate query) before it is read.
SIZE_CHECK_ROWS = 2000


def guard(t: Table, source: Source, ch: Changes, max_bytes: int | None) -> int | None:
    """Refuse a large read before it happens: a first copy, or an unusually
    large change set, is sized on the server first (a one-row answer)."""
    if max_bytes is None or not ch.upserts or (not ch.first and len(ch.upserts) < SIZE_CHECK_ROWS):
        return None
    est = source.fetch_bytes(t, ch.upserts)
    if est > max_bytes:
        raise TooBig(f"{t.name}: reading {len(ch.upserts)} rows would transfer ~{est / 1e6:.0f} MB "
                     f"(limit {max_bytes / 1e6:.0f} MB); rerun with a higher --max-mb to allow it")
    return est


def database_url(raw: str) -> str:
    """The .env form of a URL as SQLAlchemy wants it (psycopg 3), as in src.state.db."""
    raw = "".join(raw.split())
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


def same_database(a: str, b: str) -> bool:
    from urllib.parse import urlparse

    pa, pb = urlparse(database_url(a)), urlparse(database_url(b))
    return (pa.hostname, pa.port or 5432, pa.path) == (pb.hostname, pb.port or 5432, pb.path)
