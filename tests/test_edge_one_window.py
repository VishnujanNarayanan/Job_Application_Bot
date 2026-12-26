"""#290: a bot's Edge that is up but slow is waited for, never launched again (that opened a visible window)."""
import re
from types import SimpleNamespace

import pytest

from src.autoapply import edge
from src.config import Section


@pytest.fixture
def desk(monkeypatch):
    """The Windows side: which Edges run, whether DevTools answers, and what was started."""
    d = SimpleNamespace(pids=[], answers=[], ran=[], started=[], now=0.0)
    monkeypatch.setattr(edge, "_cfg", lambda: Section({"edge_profile": r"C:\JobBot\AtsProfile-lever", "cdp_port": 9000,
                                                       "edge_exe": r"C:\edge\msedge.exe", "start_minimized": True}))
    monkeypatch.setattr(edge, "ensure_relay", lambda *a, **k: None)
    monkeypatch.setattr(edge, "is_running", lambda *a, **k: d.answers.pop(0) if d.answers else False)
    monkeypatch.setattr(edge.time, "monotonic", lambda: d.now)
    monkeypatch.setattr(edge.time, "sleep", lambda s: setattr(d, "now", d.now + s))
    monkeypatch.setattr(edge.subprocess, "Popen", lambda *a, **k: d.started.append(a[0]))

    def run(cmd, **k):
        d.ran.append(cmd[-1])
        if "Stop-Process" in cmd[-1]:
            d.pids = []
        return SimpleNamespace(stdout="\r\n".join(map(str, d.pids)))

    monkeypatch.setattr(edge.subprocess, "run", run)
    return d


def test_a_slow_edge_is_waited_for(desk):
    desk.pids, desk.answers = [11, 12], [False, False, True]
    edge.ensure_edge()
    assert not desk.started


def test_an_edge_that_never_answers_is_an_error_not_a_second_window(desk):
    desk.pids = [11]
    with pytest.raises(RuntimeError, match="second window"):
        edge.ensure_edge()
    assert not desk.started


def test_a_closed_edge_is_started(desk):
    desk.answers = [False, True]
    edge.ensure_edge()
    assert len(desk.started) == 1


def test_a_restart_stops_only_this_profiles_processes(desk):
    desk.pids, desk.answers = [11, 12], [False, False, True]
    edge.restart()
    stops = [c for c in desk.ran if "Stop-Process" in c]
    assert len(stops) == 1 and stops[0].endswith("-Id 11,12") and len(desk.started) == 1


def test_a_profile_whose_name_only_begins_the_same_is_another(desk):
    edge._profile_pids()
    ending = re.search(r"\+ '(\(.*?\))'; ", desk.ran[0]).group(1)
    rx = re.compile(re.escape(r"C:\JobBot\AtsProfile-lever") + ending)
    assert rx.search(r'msedge.exe --user-data-dir=C:\JobBot\AtsProfile-lever --no-first-run')
    assert rx.search(r'msedge.exe "--user-data-dir=C:\JobBot\AtsProfile-lever"')
    assert not rx.search(r'msedge.exe --user-data-dir=C:\JobBot\AtsProfile-lever-practice --no-first-run')
