"""The profile's own phrase checks give the same answer on every load (2026-12-23).

Loading registers the profile's lines for the sense rule; with that rule in the
phrase check, the second load in one process failed ("source 'lf_b3' does not say
'cloud'"), so every resume rebuilt in the endpoint failed.
"""

from __future__ import annotations

from src.scorer import keywords
from src.state import registry


def test_a_registered_lower_case_line_still_says_its_word(monkeypatch) -> None:
    line = "Hosted the site on a cloud server with logging to files."
    monkeypatch.setattr(registry, "shown_in_profile", lambda tok, text: False)  # the sense rule says no
    n = keywords.norm(line)
    assert keywords.matches("cloud", n) is False
    assert keywords.matches("cloud", n, sense=False) is True


def test_the_phrase_check_ignores_the_sense_rule(monkeypatch) -> None:
    from src.state import master_profile as mp

    calls = []
    real = keywords.matches
    monkeypatch.setattr(keywords, "matches", lambda tok, text, **kw: calls.append(kw) or real(tok, text, **kw))
    entry = type("E", (), {})()
    ph = type("P", (), dict(id="cloud", source="x_b0", kw="cloud", text="ran it on a cloud server", evidence=None))()
    bullet = type("B", (), dict(id="x_b0", text="Ran it on a cloud server."))()
    entry.id = "x"
    entry.role_blocks = [type("R", (), dict(all_bullets=[bullet]))()]
    entry.keyword_lines = type("K", (), dict(phrases=[ph], frames=[], skip=[]))()
    try:
        mp._check_keyword_lines(entry)
    except Exception:  # noqa: BLE001 - later shape rules are not this test's concern
        pass
    assert calls and all(kw.get("sense") is False for kw in calls)
