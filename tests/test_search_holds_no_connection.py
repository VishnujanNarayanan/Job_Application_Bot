"""Neon ends a connection left idle inside a transaction; the search takes minutes (2026-12-25)."""
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
import structlog
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from src import main


class Searching(BaseException):
    """Stops the run at its first search."""


def test_no_transaction_is_open_while_searching(monkeypatch):
    session = Session(create_engine("sqlite://"))
    open_during_search = []

    @contextmanager
    def scope():
        yield session

    def load_profile(s):
        s.execute(text("select 1"))  # what leaves a transaction open before the search
        assert s.in_transaction()
        return MagicMock()

    def scrape(*_a, **_kw):
        open_during_search.append(session.in_transaction())
        raise Searching

    monkeypatch.setattr("src.state.db.session_scope", scope)
    monkeypatch.setattr("src.state.master_profile.rebuild", lambda s: MagicMock(skipped=True))
    monkeypatch.setattr("src.state.master_profile.load_profile", load_profile)
    monkeypatch.setattr("src.scraper.jobspy_wrapper.scrape", scrape)
    monkeypatch.setattr("src.notifications.send_status", lambda *_a, **_kw: None)
    monkeypatch.setattr(main, "_record_taps", lambda *_a, **_kw: None)
    with pytest.raises(Searching):
        main._run(True, structlog.get_logger(), manual_terms=["data engineer"], hours_old=24)
    assert open_during_search == [False]
