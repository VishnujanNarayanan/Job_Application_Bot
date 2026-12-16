"""A bot Edge window found off-screen is moved into view before it is minimised (2026-12-16)."""
from src.autoapply import edge


class FakeCdp:
    def __init__(self, bounds):
        self.bounds, self.calls = dict(bounds), []

    def send(self, method, params=None):
        self.calls.append((method, params))
        if method == "Browser.getWindowForTarget":
            return {"windowId": 7}
        if method == "Browser.getWindowBounds":
            return {"bounds": dict(self.bounds)}
        self.bounds.update(params["bounds"])
        return {}

    def detach(self):
        pass


class FakePage:
    def __init__(self, cdp):
        self.context = type("C", (), {"new_cdp_session": lambda _s, _p: cdp})()


def _run(bounds, minimized=True, monkeypatch=None):
    cdp = FakeCdp(bounds)
    monkeypatch.setattr(edge, "_cfg", lambda: {"start_minimized": minimized})
    edge.minimize(FakePage(cdp))
    return cdp


def test_offscreen_window_is_moved_then_minimised(monkeypatch):
    cdp = _run({"left": -26214, "top": -26214, "width": 1067, "height": 911, "windowState": "minimized"}, monkeypatch=monkeypatch)
    sets = [p["bounds"] for m, p in cdp.calls if m == "Browser.setWindowBounds"]
    assert sets[0] == {"windowState": "normal"}  # a minimised window can't be moved
    assert (sets[1]["left"], sets[1]["top"]) == edge.ONSCREEN_AT
    assert sets[-1] == {"windowState": "minimized"}


def test_onscreen_window_only_minimised(monkeypatch):
    cdp = _run({"left": 10, "top": 10, "width": 1000, "height": 800, "windowState": "normal"}, monkeypatch=monkeypatch)
    assert [p["bounds"] for m, p in cdp.calls if m == "Browser.setWindowBounds"] == [{"windowState": "minimized"}]


def test_moved_even_when_not_minimising(monkeypatch):
    cdp = _run({"left": -32000, "top": -32000, "width": 1000, "height": 800, "windowState": "normal"}, minimized=False,
               monkeypatch=monkeypatch)
    sets = [p["bounds"] for m, p in cdp.calls if m == "Browser.setWindowBounds"]
    assert len(sets) == 1 and (sets[0]["left"], sets[0]["top"]) == edge.ONSCREEN_AT


def test_offscreen_test():
    assert edge.offscreen({"left": -26214, "top": -26214})
    assert not edge.offscreen({"left": -8, "top": -8})  # a maximised window's normal edge
    assert not edge.offscreen({"left": 1920, "top": 0})  # a second screen


def test_a_second_relay_on_a_taken_port_exits_instead_of_spinning():
    # 2026-12-16: duplicates looped on a listener that never started, a CPU core each.
    from src.autoapply.edge import RELAY_PS1
    assert "try { $l.Start() } catch { exit 1 }" in RELAY_PS1
    assert "try { $c = $l.AcceptTcpClient() } catch { exit 1 }" in RELAY_PS1
    assert ".Close()" in RELAY_PS1.split("AcceptTcpClient")[1]
