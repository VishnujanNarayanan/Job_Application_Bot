"""Writes made on the mirror while Neon is unreachable, and their replay (#201).

While a laptop process runs on the mirror (degraded mode, src.state.db), every
row it inserts, updates or deletes is recorded by a trigger in the mirror's
``jobbot_outbox`` table: the table, the row's key, and the row as it was
before the first local change (``base``; NULL for a row created locally).
Only sessions started in degraded mode are recorded: their connections set
``jobbot.degraded = on``, and ``mirror pull`` / restore connections do not.
The outbox and its triggers live in the mirror only; Neon's schema is
untouched (no migration).

``push`` replays the recorded rows to Neon once it answers, as a three-way
merge per column between ``base``, the mirror's row now (local) and Neon's
row now (remote):

* a column changed locally and unchanged on Neon takes the local value;
* a column changed on both sides keeps Neon's value (Neon wins: mirror data is
  never written over a newer Neon change), and the row is recorded in
  ``jobbot_conflicts`` with both values for the operator to review;
* a row created locally is inserted when Neon has no row with that key, else
  Neon's row wins; serial ids (``all_jobs.id``, ``parse_eval.id``) are
  left to Neon to assign;
* a row deleted locally is deleted on Neon only if Neon's row is still
  exactly the one the mirror had; a row deleted on Neon is not brought back.

Each update is guarded on Neon by the base values of the columns it sets, so
a change made on Neon between the read and the write is never overwritten
(it becomes a conflict). Replays are idempotent: an interrupted push can run
again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.state.snapshot import SEP, PgSide, TableSpec, _pk_text, _q, key_of, resolve

OUTBOX = "jobbot_outbox"
CONFLICTS = "jobbot_conflicts"
GUC = "jobbot.degraded"

_FUNCTION = f"""
CREATE OR REPLACE FUNCTION jobbot_outbox_record() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    r jsonb;
    o jsonb;
    c text;
    parts text[] := '{{}}';
BEGIN
    IF coalesce(current_setting('{GUC}', true), '') <> 'on' THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'INSERT' THEN
        r := to_jsonb(NEW); o := NULL;
    ELSIF TG_OP = 'UPDATE' THEN
        r := to_jsonb(NEW); o := to_jsonb(OLD);
    ELSE
        r := to_jsonb(OLD); o := to_jsonb(OLD);
    END IF;
    FOREACH c IN ARRAY TG_ARGV LOOP
        parts := parts || (r ->> c);
    END LOOP;
    INSERT INTO {OUTBOX} (tbl, k, base, existed)
    VALUES (TG_TABLE_NAME, array_to_string(parts, chr(31)), o, TG_OP <> 'INSERT')
    ON CONFLICT (tbl, k) DO UPDATE SET last_at = now();
    RETURN NULL;
END $$
"""


def _tables(metadata=None):
    if metadata is None:
        from src.state.models import Base

        metadata = Base.metadata
    return list(metadata.sorted_tables)


def install(conn, metadata=None) -> None:
    """Create the outbox, the conflicts table and one trigger per table (idempotent)."""
    from sqlalchemy import text

    conn.execute(text(
        f"CREATE TABLE IF NOT EXISTS {OUTBOX} (tbl text NOT NULL, k text NOT NULL, base jsonb, "
        f"existed boolean NOT NULL, first_at timestamptz NOT NULL DEFAULT clock_timestamp(), "
        f"last_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY (tbl, k))"))
    conn.execute(text(
        f"CREATE TABLE IF NOT EXISTS {CONFLICTS} (id bigserial PRIMARY KEY, tbl text NOT NULL, "
        f"k text NOT NULL, kind text NOT NULL, columns text[], local jsonb, remote jsonb, "
        f"at timestamptz NOT NULL DEFAULT now())"))
    conn.execute(text(_FUNCTION))
    for t in _tables(metadata):
        if conn.execute(text("SELECT to_regclass(:n)"), {"n": f'"{t.name}"'}).scalar() is None:
            continue
        args = ", ".join(f"'{c.name}'" for c in t.primary_key.columns)
        conn.execute(text(
            f"CREATE OR REPLACE TRIGGER jobbot_outbox AFTER INSERT OR UPDATE OR DELETE ON {_q(t.name)} "
            f"FOR EACH ROW EXECUTE FUNCTION jobbot_outbox_record({args})"))


def bump_sequences(conn, metadata=None) -> None:
    """Move each serial column's sequence past the rows pulled from Neon, so
    rows created on the mirror don't reuse their ids."""
    from sqlalchemy import text

    for t in _tables(metadata):
        for c in t.columns:
            seq = conn.execute(text("SELECT pg_get_serial_sequence(:t, :c)"),
                               {"t": f'"{t.name}"', "c": c.name}).scalar()
            if seq:
                conn.execute(text(f"SELECT setval(:s, coalesce((SELECT max({_q(c.name)}) FROM {_q(t.name)}), 0) + 1, false)"),
                             {"s": seq})


def pending(conn) -> int:
    """Rows waiting to go to Neon (0 when the outbox was never created)."""
    from sqlalchemy import text

    if conn.execute(text("SELECT to_regclass(:n)"), {"n": OUTBOX}).scalar() is None:
        return 0
    return int(conn.execute(text(f"SELECT count(*) FROM {OUTBOX}")).scalar())


# ---------------------------------------------------------------------------
# Push
# ---------------------------------------------------------------------------


@dataclass
class Pushed:
    inserted: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    conflicts: int = 0
    by_table: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return self.inserted + self.updated + self.deleted + self.unchanged + self.conflicts


def _serial(col) -> bool:
    d = getattr(col.server_default, "arg", None)
    return ("nextval" in str(d)) if d is not None else (
        col.primary_key and col.autoincrement is True)


@dataclass(frozen=True)
class _Full:
    """Every column of a table, read as text for comparison."""
    name: str
    pk: tuple[str, ...]
    columns: tuple[str, ...]      # all but serial ones
    types: dict[str, str]
    self_fk: tuple[str, ...]
    serial_pk: bool
    spec: Any

    @classmethod
    def of(cls, table) -> "_Full":
        spec = resolve(TableSpec(table.name, digits=1))
        serial = {c.name for c in table.columns if _serial(c)}
        return cls(table.name, spec.pk, tuple(c for c in spec.columns if c not in serial), spec.types,
                   spec.self_fk, bool(set(spec.pk) & serial), spec)


def _read(conn, f: _Full, keys: list[str]) -> dict[str, list[str | None]]:
    from sqlalchemy import text

    from src.state.snapshot import _match, key_params

    if not keys:
        return {}
    cols = ", ".join(f"t.{_q(c)}::text" for c in f.columns)
    rows = conn.execute(text(f"SELECT {_pk_text(f.spec)} AS k, {cols} FROM {_q(f.name)} t WHERE {_match(f.spec)}"),
                        key_params(f.spec, keys)).all()
    return {r[0]: list(r[1:]) for r in rows}


def _bases(conn, f: _Full, entries: list[tuple[str, str | None, bool]]) -> dict[str, list[str | None]]:
    from sqlalchemy import text

    with_base = [(k, b) for k, b, _e in entries if b is not None]
    if not with_base:
        return {}
    cols = ", ".join(f"r.{_q(c)}::text" for c in f.columns)
    rows = conn.execute(text(
        f"SELECT x.k, {cols} FROM unnest(CAST(:ks AS text[]), CAST(:bs AS jsonb[])) AS x(k, b), "
        f"LATERAL jsonb_populate_record(NULL::{_q(f.name)}, x.b) AS r"),
        {"ks": [k for k, _ in with_base], "bs": [b for _, b in with_base]}).all()
    return {r[0]: list(r[1:]) for r in rows}


def _pk_where(f: _Full, prefix: str = "pk") -> str:
    return " AND ".join(f"t.{_q(c)} = CAST(:{prefix}{i} AS {f.types[c]})" for i, c in enumerate(f.pk))


def _pk_params(f: _Full, key: str, prefix: str = "pk") -> dict[str, str]:
    return {f"{prefix}{i}": p for i, p in enumerate(key.split(SEP))}


def _insert(remote, f: _Full, values: list[str | None]) -> None:
    from sqlalchemy import text

    cols = [c for c in f.columns if c not in f.self_fk]
    sql = (f"INSERT INTO {_q(f.name)} ({', '.join(_q(c) for c in cols)}) "
           f"VALUES ({', '.join(f'CAST(:c{i} AS {f.types[c]})' for i, c in enumerate(cols))})")
    if not f.serial_pk:
        sql += f" ON CONFLICT ({', '.join(_q(c) for c in f.pk)}) DO NOTHING"
    remote.execute(text(sql), {f"c{i}": values[f.columns.index(c)] for i, c in enumerate(cols)})


def _update(remote, f: _Full, key: str, sets: dict[str, tuple[str | None, str | None]]) -> bool:
    """SET each column to its local value where Neon still holds its base value."""
    from sqlalchemy import text

    names = list(sets)
    sql = (f"UPDATE {_q(f.name)} AS t SET "
           + ", ".join(f"{_q(c)} = CAST(:v{i} AS {f.types[c]})" for i, c in enumerate(names))
           + f" WHERE {_pk_where(f)} AND "
           + " AND ".join(f"t.{_q(c)}::text IS NOT DISTINCT FROM CAST(:b{i} AS text)" for i, c in enumerate(names)))
    params = _pk_params(f, key)
    for i, c in enumerate(names):
        params[f"v{i}"], params[f"b{i}"] = sets[c]
    return (remote.execute(text(sql), params).rowcount or 0) == 1


def _delete(remote, f: _Full, key: str, base: list[str | None]) -> bool:
    from sqlalchemy import text

    sql = (f"DELETE FROM {_q(f.name)} AS t WHERE {_pk_where(f)} AND "
           + " AND ".join(f"t.{_q(c)}::text IS NOT DISTINCT FROM CAST(:b{i} AS text)" for i, c in enumerate(f.columns)))
    params = _pk_params(f, key)
    params.update({f"b{i}": v for i, v in enumerate(base)})
    return (remote.execute(text(sql), params).rowcount or 0) == 1


def _conflict(local_conn, f: _Full, key: str, kind: str, cols, local, remote) -> None:
    import json

    from sqlalchemy import text

    def row(vals):
        return None if vals is None else json.dumps(dict(zip(f.columns, vals)))

    local_conn.execute(text(
        f"INSERT INTO {CONFLICTS} (tbl, k, kind, columns, local, remote) "
        f"VALUES (:t, :k, :kind, :cols, CAST(:l AS jsonb), CAST(:r AS jsonb))"),
        {"t": f.name, "k": key, "kind": kind, "cols": list(cols or []), "l": row(local), "r": row(remote)})


def plan_row(f: _Full, existed: bool, base, local, remote) -> tuple[str, Any]:
    """What to do with one recorded row: (action, detail).

    Actions: insert / update {col: (local, base)} / delete / none / conflict (kind, columns).
    """
    if local is None:                      # deleted on the mirror
        if not existed or remote is None:
            return "none", None
        if remote == base:
            return "delete", None
        return "conflict", ("deleted locally, changed on Neon", f.columns)
    if not existed:                        # created on the mirror
        if f.serial_pk or remote is None:
            return "insert", None
        if remote == local:
            return "none", None
        return "conflict", ("created on both", [c for c, a, b in zip(f.columns, local, remote) if a != b])
    if remote is None:
        return "conflict", ("deleted on Neon", [])
    sets, clash = {}, []
    for c, b, lo, re in zip(f.columns, base, local, remote):
        if lo == b or lo == re:
            continue
        if re == b:
            sets[c] = (lo, b)
        else:
            clash.append(c)
    if clash:
        return "conflict", ("changed on both", clash, sets)
    return ("update", sets) if sets else ("none", None)


def push(local_conn, remote_conn, *, metadata=None, chunk: int = 500, log=None) -> Pushed:
    """Replay the outbox to Neon. Both connections in transactions the caller
    commits (Neon first, then the mirror, so a failure leaves the outbox)."""
    from sqlalchemy import text

    PgSide(local_conn), PgSide(remote_conn)          # pin the text formats on both sides
    out = Pushed()
    tables = {t.name: t for t in _tables(metadata)}
    order = [t.name for t in _tables(metadata)]
    rows = local_conn.execute(text(f"SELECT tbl, k, base::text, existed FROM {OUTBOX} ORDER BY first_at")).all()
    by_table: dict[str, list] = {}
    for tbl, k, b, e in rows:
        by_table.setdefault(tbl, []).append((k, b, e))
    deletes: list[tuple[_Full, str, list]] = []
    done: list[tuple[str, str]] = []
    for name in sorted(by_table, key=lambda n: order.index(n) if n in order else len(order)):
        if name not in tables:
            continue
        f = _Full.of(tables[name])
        entries = by_table[name]
        for i in range(0, len(entries), chunk):
            part = entries[i:i + chunk]
            keys = [k for k, _b, _e in part]
            local, remote, bases = _read(local_conn, f, keys), _read(remote_conn, f, keys), _bases(local_conn, f, part)
            fk_rows = []
            for k, _b, existed in part:
                action, detail = plan_row(f, existed, bases.get(k), local.get(k), remote.get(k))
                sp = remote_conn.begin_nested()     # one bad row must not block the rest
                try:
                    _apply_row(remote_conn, local_conn, f, k, action, detail, local, remote, bases,
                               out, fk_rows, deletes, log)
                    sp.commit()
                except Exception as exc:  # noqa: BLE001
                    sp.rollback()
                    _conflict(local_conn, f, k, f"failed: {type(exc).__name__}: {str(exc)[:200]}", [],
                              local.get(k), remote.get(k))
                    out.conflicts += 1
                if action == "delete":
                    continue                           # done once the delete runs
                done.append((name, k))
                out.by_table[name] = out.by_table.get(name, 0) + 1
            # Links to rows of the same table are set once every row is in.
            for col in f.self_fk:
                j = f.columns.index(col)
                for k, vals in fk_rows:
                    if vals[j] is not None and not f.serial_pk:
                        remote_conn.execute(text(
                            f"UPDATE {_q(name)} AS t SET {_q(col)} = CAST(:v AS {f.types[col]}) WHERE {_pk_where(f)}"),
                            {"v": vals[j], **_pk_params(f, k)})
    for f, k, base in reversed(deletes):        # children first
        sp = remote_conn.begin_nested()
        try:
            ok = _delete(remote_conn, f, k, base)
            sp.commit()
        except Exception as exc:  # noqa: BLE001 - e.g. a Neon row still references it
            sp.rollback()
            ok, why = False, f"failed: {type(exc).__name__}: {str(exc)[:200]}"
        else:
            why = "changed on Neon during push"
        if ok:
            out.deleted += 1
        else:
            _conflict(local_conn, f, k, why, [], None, None)
            out.conflicts += 1
        done.append((f.name, k))
        out.by_table[f.name] = out.by_table.get(f.name, 0) + 1
    for i in range(0, len(done), 1000):
        part = done[i:i + 1000]
        local_conn.execute(text(
            f"DELETE FROM {OUTBOX} o USING unnest(CAST(:t AS text[]), CAST(:k AS text[])) AS x(t, k) "
            f"WHERE o.tbl = x.t AND o.k = x.k"), {"t": [p[0] for p in part], "k": [p[1] for p in part]})
    return out


def _apply_row(remote_conn, local_conn, f, k, action, detail, local, remote, bases, out, fk_rows, deletes, log):
    if action == "insert":
        _insert(remote_conn, f, local[k])
        fk_rows.append((k, local[k]))
        out.inserted += 1
    elif action == "update":
        if _update(remote_conn, f, k, detail):
            out.updated += 1
        else:
            _conflict(local_conn, f, k, "changed on Neon during push", list(detail), local[k], remote[k])
            out.conflicts += 1
    elif action == "delete":
        deletes.append((f, k, bases[k]))
    elif action == "conflict":
        kind, cols = detail[0], detail[1]
        if kind == "changed on both" and detail[2]:
            # The columns only the mirror changed still go to Neon.
            if _update(remote_conn, f, k, detail[2]):
                out.updated += 1
        _conflict(local_conn, f, k, kind, cols, local.get(k), remote.get(k))
        out.conflicts += 1
        if log:
            log.warning("outbox_conflict", table=f.name, key=k, kind=kind, columns=list(cols))
    else:
        out.unchanged += 1


__all__ = ["OUTBOX", "CONFLICTS", "GUC", "install", "bump_sequences", "pending", "push", "plan_row", "key_of"]
