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


def test_a_window_mostly_off_its_screen_is_offscreen():
    """2026-12-18: a bot window at left -1037 on a 1536 x 912 screen, out of the operator's sight."""
    screen = (0, 0, 1536, 912)
    assert edge.offscreen({"left": -1037, "top": 0, "width": 1070}, screen)
    assert edge.offscreen({"left": 1300, "top": 40, "width": 1070}, screen)
    assert edge.offscreen({"left": 40, "top": 880, "width": 1070}, screen)
    assert not edge.offscreen({"left": 40, "top": 40, "width": 1070}, screen)
    assert not edge.offscreen({"left": -8, "top": -8, "width": 1552}, screen)  # maximised
    assert not edge.offscreen({"left": 1940, "top": 0, "width": 1070}, (1920, 0, 1920, 1080))  # its own second screen


def test_a_window_off_its_screen_is_put_back_inside_it(monkeypatch):
    cdp = FakeCdp({"left": -1037, "top": 0, "width": 1070, "height": 908, "windowState": "normal"})
    page = FakePage(cdp)
    page.evaluate = lambda _js: [0, 0, 1536, 912]
    monkeypatch.setattr(edge, "_cfg", lambda: {"start_minimized": True})
    edge.minimize(page)
    sets = [p["bounds"] for m, p in cdp.calls if m == "Browser.setWindowBounds"]
    moved = next(b for b in sets if "left" in b)
    assert (moved["left"], moved["top"]) == edge.ONSCREEN_AT and moved["left"] + moved["width"] <= 1536
    assert sets[-1] == {"windowState": "minimized"}


def test_offscreen_test():
    assert edge.offscreen({"left": -26214, "top": -26214})
    assert not edge.offscreen({"left": -8, "top": -8})  # a maximised window's normal edge
    assert not edge.offscreen({"left": 1920, "top": 0})  # a second screen


def test_a_second_relay_on_a_taken_port_exits_instead_of_spinning():
    # 2026-12-16: duplicates looped on a listener that never started, a CPU core each.
    from src.autoapply.edge import RELAY_PS1
    assert "try { $l.Start() } catch { exit 1 }" in RELAY_PS1
    assert "try { $came = $next.Wait(500) } catch { exit 1 }" in RELAY_PS1


def test_the_relay_closes_an_ended_connection_without_waiting_for_the_next():
    # 2026-12-31: Edge crashed, the relay kept the bot's side open, and the run waited for an answer without end.
    from src.autoapply.edge import RELAY_PS1
    turn = RELAY_PS1.split("while ($true) {")[1]
    assert turn.index("Wait(500)") < turn.index(".Close()") < turn.index("if (-not $came) { continue }")


def test_a_stuck_connect_closes_stray_tabs_then_retries(monkeypatch):
    # 2026-12-16: a paused stray tab made connect_over_cdp hang; the SuccessFactors bot sat idle.
    from src.autoapply import edge
    calls, cleared, restarted = [], [], []

    class Chromium:
        def connect_over_cdp(self, url, timeout=None):
            calls.append(url)
            if len(calls) == 1:
                raise TimeoutError("BrowserType.connect_over_cdp: Timeout 30000ms exceeded.")
            return "browser"

    class P:
        chromium = Chromium()

    monkeypatch.setattr(edge, "clear_tabs", lambda port=None: cleared.append(1) or 2)
    monkeypatch.setattr(edge, "restart", lambda: restarted.append(1))
    assert edge._connect(P()) == "browser"
    assert len(calls) == 2 and cleared == [1] and restarted == []


def test_clear_tabs_keeps_one_blank_tab(monkeypatch):
    import io, json
    from src.autoapply import edge
    closed = []
    tabs = [{"id": "a", "type": "page", "url": "about:blank"}, {"id": "b", "type": "page", "url": "https://x"},
            {"id": "c", "type": "other", "url": "edge://newtab/"}]

    def fake(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/json/list"):
            return io.BytesIO(json.dumps(tabs).encode())
        if "/json/close/" in url:
            closed.append(url.rsplit("/", 1)[1])
        return io.BytesIO(b"{}")

    monkeypatch.setattr(edge.urllib.request, "urlopen", fake)
    monkeypatch.setattr(edge, "devtools_url", lambda port=None: "http://127.0.0.1:1")
    assert edge.clear_tabs() == 1 and closed == ["b"]
