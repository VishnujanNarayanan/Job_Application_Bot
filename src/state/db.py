"""Layer 7 — SQLAlchemy engine + session factory.

Single place for every layer to acquire a database session. Reads
DATABASE_URL from .env at import time, rewrites the URL to use psycopg3
(SQLAlchemy's default for ``postgresql://`` is psycopg2, which we don't
install), and exposes a ``session_scope()`` context manager that handles
commit/rollback automatically.

Iteration 1: synchronous engine. Async swap planned for Iteration 2.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

import yaml
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

load_dotenv()


def _resolve_database_url() -> str:
    raw = os.environ.get("DATABASE_URL")
    if not raw:
        raise RuntimeError(
            "DATABASE_URL is not set. Add it to .env (see .env.example)."
        )
    # Strip all whitespace — editors (e.g. LazyVim) occasionally save a
    # stale buffer that reintroduces spaces into the URL (e.g. "require ").
    raw = "".join(raw.split())
    # Same prefix rewrite as src/state/migrations/env.py — keeps .env portable.
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


def _load_pool_config() -> dict:
    """Read database pool settings from config/config.yaml."""
    config_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        "config",
        "config.yaml",
    )
    with open(config_path) as f:
        cfg = yaml.safe_load(f)
    return cfg.get("database", {})


_db_cfg = _load_pool_config()


def _connect_args(cfg: dict) -> dict:
    """libpq settings that make a dead connection fail instead of hang.

    A run holds one session for its whole length, so ``pool_pre_ping`` (which
    only checks at checkout) never re-tests it. When the laptop slept mid-run
    on 2026-10-06, Neon dropped the idle socket; on wake the next query waited
    on it forever, and Ctrl+C hung too because psycopg answers it by sending
    a cancel down the same dead network. Keepalives catch an idle dead socket,
    ``tcp_user_timeout`` catches one with a query still unacknowledged, and
    either way the query raises and the job falls back into the backlog.

    No ``statement_timeout``: Neon's pooler rejects the ``options`` startup
    parameter it would need.
    """
    return {
        "connect_timeout": int(cfg.get("connect_timeout_seconds", 10)),
        "keepalives": 1,
        "keepalives_idle": int(cfg.get("keepalives_idle_seconds", 30)),
        "keepalives_interval": int(cfg.get("keepalives_interval_seconds", 10)),
        "keepalives_count": int(cfg.get("keepalives_count", 3)),
        "tcp_user_timeout": int(cfg.get("tcp_user_timeout_ms", 60000)),
    }


engine = create_engine(
    _resolve_database_url(),
    pool_size=_db_cfg.get("pool_size", 2),
    max_overflow=_db_cfg.get("max_overflow", 5),
    pool_pre_ping=_db_cfg.get("pool_pre_ping", True),
    connect_args=_connect_args(_db_cfg),
)

# Bytes each statement returns, reported at the end of a run (#201).
from src.state import egress as _egress  # noqa: E402

_egress.install(engine)

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Degraded mode (#201): the laptop's processes fall back to the local mirror
# ---------------------------------------------------------------------------


class Router:
    """Which database new sessions use: Neon, or the mirror while Neon is
    unreachable or its transfer guard says stop.

    Active only when all hold, so tests, CI and a local DATABASE_URL behave
    exactly as before: ``database.fallback.enabled``, DATABASE_URL is Neon,
    not a GitHub Actions runner, a fallback URL is set (DATABASE_URL_FALLBACK,
    else MIRROR_DATABASE_URL), and that database is migrated and seeded.

    On the mirror, every write is recorded (src.state.outbox) for
    ``python -m src.cli.mirror push``. Neon is used again once it answers AND
    the outbox is empty, so a process never reads Neon rows older than its
    own unpushed writes.
    """

    def __init__(self, primary, *, cfg=None, env=None, probe=None, budget_ok=None,
                 make_fallback=None, pending=None, clock=None, log=None):
        import threading
        import time

        self.primary = primary
        self.cfg = cfg if cfg is not None else (_db_cfg.get("fallback") or {})
        self.env = env if env is not None else os.environ
        self._probe = probe or self._probe_primary
        self._budget_ok = budget_ok or self._budget_check
        self._make_fallback = make_fallback or self._open_fallback
        self._pending = pending or self._outbox_pending
        self._clock = clock or time.monotonic
        self._log = log
        self.mode = "primary"
        self.fallback = None
        self._next = 0.0
        self._lock = threading.Lock()

    # --- policy ------------------------------------------------------------

    @property
    def active(self) -> bool:
        from src.state.neon_budget import is_neon

        return bool(self.cfg.get("enabled", False) and is_neon(self.env.get("DATABASE_URL", ""))
                    and self.env.get("GITHUB_ACTIONS") != "true" and self._fallback_url())

    def _fallback_url(self) -> str:
        return (self.env.get("DATABASE_URL_FALLBACK") or self.env.get("MIRROR_DATABASE_URL") or "").strip()

    def engine(self):
        """The engine for a new session."""
        if not self.active:
            return self.primary
        with self._lock:
            if self._clock() >= self._next:
                self._decide()
            return self.fallback if self.mode == "fallback" else self.primary

    def mark_down(self, error: str = "") -> None:
        """A session on Neon failed to connect: decide again for the next one."""
        with self._lock:
            if self.mode == "primary":
                self._next = 0.0
                self._say("db_primary_error", error=error[:300])

    def force_fallback(self, reason: str) -> bool:
        """Use the mirror now (e.g. the run found the budget at STOP). False if it can't."""
        if not self.active:
            return False
        with self._lock:
            ok = self._to_fallback(reason)
            if ok:
                self._next = self._clock() + float(self.cfg.get("recheck_seconds", 300))
            return ok

    def _decide(self) -> None:
        recheck = float(self.cfg.get("recheck_seconds", 300))
        ok, why = self._primary_ok()
        if self.mode == "primary":
            if ok:
                self._next = self._clock() + float(self.cfg.get("budget_recheck_seconds", 1800))
                return
            self._to_fallback(why)
        elif ok:
            left = self._pending(self.fallback)
            if left == 0:
                self.mode = "primary"
                self._say("db_primary_back")
            else:
                self._say("db_fallback_kept", reason="outbox not pushed yet", pending=left)
        self._next = self._clock() + recheck

    def _primary_ok(self) -> tuple[bool, str]:
        if not self._budget_ok():
            return False, "neon_budget_stop"
        try:
            self._probe()
        except Exception as exc:  # noqa: BLE001
            first = str(exc).splitlines()[0][:200] if str(exc) else ""
            return False, f"{type(exc).__name__}: {first}"
        return True, ""

    def _to_fallback(self, why: str) -> bool:
        if self.fallback is None:
            try:
                self.fallback = self._make_fallback()
            except Exception as exc:  # noqa: BLE001
                self._say("db_fallback_unavailable", reason=why, error=str(exc)[:300])
                return False
        if self.mode != "fallback":
            self.mode = "fallback"
            self._say("db_fallback", reason=why)
        return True

    def _say(self, event: str, **kw) -> None:
        log = self._log
        if log is None:
            import structlog

            log = structlog.get_logger(__name__)
        warn = event in ("db_fallback", "db_fallback_unavailable", "db_primary_error")
        (log.warning if warn else log.info)(event, **kw)

    # --- the real checks -----------------------------------------------------

    def _probe_primary(self) -> None:
        with self.primary.connect() as c:
            c.exec_driver_sql("SELECT 1")

    def _budget_check(self) -> bool:
        import structlog

        from src.config import settings
        from src.state import neon_budget

        verdict, _usage = neon_budget.check(settings, log=structlog.get_logger(__name__))
        return verdict != neon_budget.STOP

    def _open_fallback(self):
        from sqlalchemy import text

        from src.state import outbox
        from src.state.snapshot import database_url

        args = {"connect_timeout": 5, "options": f"-c {outbox.GUC}=on"}
        eng = create_engine(database_url(self._fallback_url()), pool_size=2, max_overflow=5,
                            pool_pre_ping=True, connect_args=args)
        with eng.begin() as c:
            # This setup session is not a degraded write: don't record it.
            c.execute(text(f"SET LOCAL {outbox.GUC} = 'off'"))
            if c.execute(text("SELECT to_regclass('alembic_version')")).scalar() is None:
                raise RuntimeError("the mirror is not migrated")
            if not c.execute(text("SELECT EXISTS (SELECT 1 FROM all_jobs)")).scalar():
                raise RuntimeError("the mirror is not seeded (all_jobs is empty)")
            outbox.install(c)
            outbox.bump_sequences(c)
        return eng

    @staticmethod
    def _outbox_pending(eng) -> int:
        from src.state import outbox

        with eng.connect() as c:
            return outbox.pending(c)


router = Router(engine)


def is_connection_error(exc: BaseException) -> bool:
    from sqlalchemy.exc import DBAPIError, OperationalError

    return isinstance(exc, OperationalError) or (
        isinstance(exc, DBAPIError) and bool(getattr(exc, "connection_invalidated", False)))


@contextmanager
def session_scope() -> Iterator[Session]:
    """Yield a session; commit on success, rollback on exception, always close.

    The session is bound to Neon, or to the mirror in degraded mode (Router).
    """
    bind = router.engine()
    session = SessionLocal(bind=bind)
    try:
        yield session
        session.commit()
    except Exception as exc:
        session.rollback()
        if bind is router.primary and is_connection_error(exc):
            router.mark_down(str(exc))
        raise
    finally:
        session.close()
