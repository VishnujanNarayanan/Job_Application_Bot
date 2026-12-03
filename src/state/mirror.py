"""A local Postgres copy of Neon, refreshed by reading only what changed (#201).

The mirror is an ordinary database with the same schema (``alembic upgrade
head`` on it). Each pull compares bucket and row hashes on both sides
(src.state.snapshot), so it needs no state of its own: the mirror's rows are
its state. A first pull reads every row of the chosen tables once; seeding the
mirror from the S3 backup instead (``python -m src.cli.dbbackup restore --to
$MIRROR_DATABASE_URL``) makes even that pull read only hashes.

One-way only: Neon -> mirror. Rows the mirror has and Neon does not are
reported and kept unless ``prune`` (a laptop run against the mirror may have
written them, and they are not ours to drop silently).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.state.snapshot import PgSide, Table, diff, guard


@dataclass
class Pulled:
    table: str
    upserts: int = 0
    local_only: int = 0
    deleted: int = 0
    buckets_changed: int = 0
    buckets_total: int = 0
    estimate_bytes: int | None = None


def pull(tables: list[Table], source: PgSide, local: PgSide, *, prune: bool = False,
         dry_run: bool = False, max_bytes: int | None = None) -> list[Pulled]:
    """Bring ``local`` up to date with ``source`` for ``tables`` (FK order).

    Upserts go parents first, deletes (``prune``) children first. Runs in the
    callers' transactions; the caller commits ``local``.
    """
    out, prunes = [], []
    for t in tables:
        empty = local.count(t) == 0
        ch = diff(t, source, local, known_is_empty=empty)
        p = Pulled(t.name, len(ch.upserts), len(ch.deletes), 0, ch.buckets_changed, ch.buckets_total)
        if dry_run:
            p.estimate_bytes = source.fetch_bytes(t, ch.upserts) if ch.upserts else 0
            out.append(p)
            continue
        guard(t, source, ch, max_bytes)
        batch, fk_rows = [], []
        for _k, _h, values in source.fetch(t, ch.upserts):
            batch.append(values)
            if len(batch) >= 500:
                local.upsert(t, batch, self_fk=False)
                fk_rows += _with_fk(t, batch)
                batch = []
        local.upsert(t, batch, self_fk=False)
        fk_rows += _with_fk(t, batch)
        local.set_self_fk(t, fk_rows)
        if prune and ch.deletes:
            prunes.append((t, p, ch.deletes))
        out.append(p)
    for t, p, keys in reversed(prunes):
        p.deleted = local.delete(t, keys)
    return out


def _with_fk(t: Table, rows: list[list]) -> list[list]:
    # Every fetched row, NULLs included: a link cleared on Neon is cleared here.
    return list(rows) if t.self_fk else []
