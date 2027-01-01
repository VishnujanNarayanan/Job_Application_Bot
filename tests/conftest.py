"""Pytest configuration for the job application bot.

All external services (Gemini, Neon, Telegram, AWS) are mocked
in unit tests. Real services are only touched in integration tests run
manually outside CI.
"""

import logging
import os
import sys
from pathlib import Path

# Tests never reach the operator's real services (2026-12-03: a test that ran
# src.main.main() sent a real "database is unreachable" alert to Telegram,
# because src.config / src.notifications load the laptop's .env). These are set
# before any src module runs load_dotenv(), which never overwrites a variable
# that is already set; a test that needs a value sets its own.
_FAKE_ENV = {
    "TELEGRAM_BOT_TOKEN": "0:test-token-not-real",
    "TELEGRAM_QUESTIONS_BOT_TOKEN": "0:test-token-not-real",
    "TELEGRAM_CHAT_ID": "0",
    "TELEGRAM_REVIEW_CHAT_ID": "0",
    "AWS_ACCESS_KEY_ID": "test-not-real",
    "AWS_SECRET_ACCESS_KEY": "test-not-real",
    "NEON_API_KEY": "",
    "MIRROR_DATABASE_URL": "",
    "JOBBOT_NO_LOCAL_CONFIG": "1",  # the shared config, whatever this laptop's own says
}
for _k, _v in _FAKE_ENV.items():
    os.environ[_k] = _v
# No test talks to the real database unless the run names one itself.
os.environ.setdefault("DATABASE_URL", "postgresql://ci:ci@localhost:1/ci")

import pytest
import structlog


REPO_ROOT = Path(__file__).resolve().parent.parent


def _configure_test_logging() -> None:
    """Mirror src/main.py's logging config for the whole test session.

    Left unconfigured, structlog falls back to its *development* renderer,
    whose rich-powered exception formatter pretty-prints every frame local.
    Tests pass MagicMock clients into code that logs ``exc_info``, and rich
    recurses into a MagicMock's infinitely auto-generated attributes — which
    hung tests/test_v2_llm_retry.py indefinitely rather than failing.

    Production never had the bug (src/main.py installs JSONRenderer), so the
    fix belongs here: give tests the same non-rich rendering the real run uses.
    """
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING),
        logger_factory=structlog.ReturnLoggerFactory(),
        cache_logger_on_first_use=False,
    )


_configure_test_logging()


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Absolute path to the repo root."""
    return REPO_ROOT


@pytest.fixture(scope="session")
def config_path(repo_root: Path) -> Path:
    """Absolute path to config/config.yaml."""
    return repo_root / "config" / "config.yaml"


@pytest.fixture(autouse=True)
def _isolated_status_queue(tmp_path, monkeypatch):
    """Dashboard clicks go to a per-test file, never the real data/ queue."""
    from src.state import status_queue

    monkeypatch.setattr(status_queue, "QUEUE_PATH", tmp_path / "status_queue.jsonl")
    monkeypatch.setattr(status_queue, "_FLUSH_LOCK_PATH", tmp_path / "status_queue.flush.lock")


@pytest.fixture(autouse=True)
def _no_confirmed_rules(tmp_path, monkeypatch):
    """Rules the operator confirmed on this machine don't change what a test expects."""
    monkeypatch.setattr("src.autofill.facts.CONFIRMED_PATH", tmp_path / "ats_confirmed.yaml")


@pytest.fixture(autouse=True)
def _no_question_drafts(monkeypatch):
    """No test asks an LLM for a suggested answer (#330) unless it switches drafts back on."""
    from src.autoapply import questions

    monkeypatch.setattr(questions, "drafts_on", lambda: False)


@pytest.fixture(autouse=True)
def _fresh_llm_client():
    """A provider one test marks dead (no key, out of budget) is not dead for the next test."""
    yield
    client = sys.modules.get("src.llm.client")
    if client is not None:
        client.reset_clients()


def pytest_configure(config):
    config.addinivalue_line("markers", "slow_s(seconds): about how long a slow browser test takes, to split them evenly")


def pytest_collection_modifyitems(config, items) -> None:
    """CI runs the suite in parallel parts: TEST_SHARD of TEST_SHARDS (1-based), each on its own
    machine at once. A whole file stays in one part (its fixtures are shared); files go, biggest
    first, to the part with the fewest tests so far, so the parts finish together. Every machine
    collects the same tests, so the split is the same everywhere and each test runs exactly once.
    The browser tests take 11 s each and one file of them ten minutes, so those are dealt out one by
    one instead; `slow_s` marks the few that take minutes. Unset: every test."""
    import os

    shards = int(os.environ.get("TEST_SHARDS") or 0)
    if shards <= 1:
        return
    shard = int(os.environ.get("TEST_SHARD") or 1)
    by_file: dict[str, list] = {}
    for item in items:
        by_file.setdefault(str(item.fspath), []).append(item)
    load = [0] * shards
    part_of: dict[str, int] = {}
    browser = [i for i in items if "/e2e/" in str(i.fspath).replace("\\", "/")]
    seconds = {i.nodeid: (m.args[0] if (m := i.get_closest_marker("slow_s")) else 11) for i in browser}
    dealt = [0] * shards
    for n in sorted(seconds, key=lambda n: -seconds[n]):  # the order of the files is kept among equals
        k = dealt.index(min(dealt))
        part_of[n] = k + 1
        dealt[k] += seconds[n]
    for i in browser:
        by_file.pop(str(i.fspath), None)
    for f in sorted(by_file, key=lambda f: (-len(by_file[f]), f)):
        k = load.index(min(load))
        part_of[f] = k + 1
        load[k] += len(by_file[f])
    mine = {id(i) for i in items if part_of.get(i.nodeid, part_of.get(str(i.fspath))) == shard}
    keep = [i for i in items if id(i) in mine]
    drop = [i for i in items if id(i) not in mine]
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep


@pytest.fixture(autouse=True)
def _who_applies_offline(monkeypatch, tmp_path):
    """No test asks an AI who is applying, or keeps its decision among the live ones."""
    from src.autofill import who_applies

    def offline(text):
        raise RuntimeError("no AI in tests")
    monkeypatch.setattr(who_applies, "_ask", offline)
    monkeypatch.setattr(who_applies, "KEPT", tmp_path / "who_applies.json")


@pytest.fixture(autouse=True)
def _settle_offline(monkeypatch, tmp_path):
    """No test asks an AI which of two answers fits, or keeps its choice among the live ones."""
    from src.autofill import settle

    def offline(text):
        raise RuntimeError("no AI in tests")
    monkeypatch.setattr(settle, "_ask", offline)
    monkeypatch.setattr(settle, "KEPT", tmp_path / "settled.json")


@pytest.fixture(autouse=True, scope="session")
def _question_log_elsewhere(tmp_path_factory):
    """The operator's record of every question asked never gets a test's made-up one."""
    from src.autofill import question_log

    question_log.PATH = tmp_path_factory.mktemp("log") / "form_questions.db"
