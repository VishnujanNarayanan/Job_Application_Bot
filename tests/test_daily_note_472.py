"""One message a day: sent, waiting, stopped and why (#472)."""
import json
from datetime import datetime

from src.atsapply import daily

D = "2027-01-02"
row = lambda status, detail="", at=D, **k: {"status": status, "detail": detail, "last": f"{at}T10:00:00+05:30", "role": "Data Engineer", "company": "Acme_Corp", **k}


def test_the_note_counts_what_was_sent_waits_and_stopped():
    easy = {"tried": {"a": row("applied"), "b": row("not_target"), "c": row("error", "the box refused the answer"), "z": row("applied", at="2027-01-01")}, "waiting": {"w": {}}}
    sites = {"tried": {"d": row("applied"), "e": row("error", "the box refused the answer"), "f": row("waited_too_long"), "g": row("closed")}, "waiting": {"x": {}, "y": {}}}
    got = daily.note(D, easy, sites).split("\n")
    assert got == [f"Applications on {D}", "Sent: 2 (LinkedIn 1, company sites 1)", "Waiting for your answer: 3 (LinkedIn 1, company sites 2)", "Given up, they waited too long: 1",
                   "Stopped: 2", "- the box refused the answer: Data Engineer at Acme_Corp and 1 more"]


def test_it_is_owed_once_a_day_after_the_hour_and_yesterdays_after_a_night_off():
    at = lambda d, h: datetime(2027, 1, d, h)
    assert daily.due(at(2, 20), "2027-01-01") is None and daily.due(at(2, 21), "2027-01-01") == D and daily.due(at(2, 23), D) is None
    assert daily.due(at(3, 9), "2027-01-01") == D and daily.due(at(2, 9), None) is None


def test_it_is_sent_once_and_nothing_is_sent_for_the_days_before_the_first_start(monkeypatch, tmp_path):
    from src.atsapply import run as ats
    from src.autoapply import run as easy

    out = []
    monkeypatch.setattr(ats, "STATE", tmp_path / "ats" / "state.json")
    monkeypatch.setattr(easy, "STATE", tmp_path / "easy" / "state.json")
    monkeypatch.setattr(easy, "notify_plain", out.append)
    monkeypatch.setattr(ats, "cfg", lambda: {})
    assert daily.tell(datetime(2027, 1, 2, 22)) is None and not out
    assert json.loads((tmp_path / "ats" / "daily_note.json").read_text()) == {"day": "2027-01-01"}
    for _ in range(3):
        daily.tell(datetime(2027, 1, 2, 22))
    assert len(out) == 1 and "Sent: 0" in out[0]


def test_a_failed_note_never_stops_the_loop(monkeypatch):
    from src.atsapply import run as ats

    monkeypatch.setattr(ats, "cfg", lambda: 1 / 0)
    assert daily.tell(datetime(2027, 1, 2, 22)) is None
