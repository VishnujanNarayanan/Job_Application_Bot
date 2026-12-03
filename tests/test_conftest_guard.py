"""The test run never holds the operator's real secrets (see tests/conftest.py)."""

import os


def test_tests_never_see_the_real_telegram_or_aws_secrets() -> None:
    import src.notifications  # noqa: F401  (loads .env, which must not overwrite the fakes)

    assert os.environ["TELEGRAM_BOT_TOKEN"] == "0:test-token-not-real"
    assert os.environ["TELEGRAM_CHAT_ID"] == "0"
    assert os.environ["AWS_SECRET_ACCESS_KEY"] == "test-not-real"
    assert os.environ["MIRROR_DATABASE_URL"] == ""
    assert "neon.tech" not in os.environ["DATABASE_URL"]
