"""The real Microsoft Edge on Windows, driven over its DevTools port.

The bot never launches a test browser: it starts the operator's installed Edge
with a profile of its own ("Job Bot", logged into LinkedIn once by hand) and a
DevTools port, then attaches Playwright to it. To LinkedIn that is an ordinary
Edge on this laptop, on this home connection: its own TLS handshake and
fingerprint, no automation flags. Edge keeps running between runs.

WSL reaches Windows' localhost with mirrored networking
(``networkingMode=mirrored`` in %USERPROFILE%\\.wslconfig), but Edge's own
DevTools socket never completes a handshake with WSL (it stays SYN_RECEIVED),
while other Windows programs do. So a tiny relay runs on Windows, as the
user, hidden: WSL connects to it (``cdp_relay_port``) and it passes the bytes
to Edge's port locally. The bot starts it when it isn't running.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Iterator

import structlog

from src.config import settings

log = structlog.get_logger(__name__)


_OVERRIDE = None


def use(conf, home: str) -> None:
    """Drive another bot Edge: its own profile, ports and resting page (the ATS runner,
    #290, uses this once at start-up, in its own process). The LinkedIn bot never calls it."""
    global _OVERRIDE, HOME
    _OVERRIDE = conf
    HOME = home


def _cfg():
    return _OVERRIDE if _OVERRIDE is not None else settings.autoapply


def wsl_path(windows_path: str) -> str:
    """C:\\Program Files\\x.exe -> /mnt/c/Program Files/x.exe"""
    p = PureWindowsPath(windows_path)
    drive = p.drive.rstrip(":").lower()
    return "/mnt/" + drive + "/" + "/".join(p.parts[1:])


RELAY_PS1 = r"""# Job Bot: lets WSL reach the Job Bot Edge's DevTools port (see src/autoapply/edge.py).
# A second copy on a port already taken exits at once: it used to spin on the failed listener for
# good, a CPU core each (2026-12-16: seven such copies, ~3.5 cores). Finished connections are closed
# at once, not when the next one comes: when Edge crashed nobody was told, and the bot waited for good (2026-12-31).
param([int]$Listen, [int]$Target)
$l = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Listen)
try { $l.Start() } catch { exit 1 }
$open = [System.Collections.ArrayList]::new()
$next = $l.AcceptTcpClientAsync()
while ($true) {
  try { $came = $next.Wait(500) } catch { exit 1 }
  foreach ($p in @($open)) { if ($p[2].IsCompleted -or $p[3].IsCompleted) { $p[0].Close(); $p[1].Close(); $open.Remove($p) } }
  if (-not $came) { continue }
  $c = $next.Result; $next = $l.AcceptTcpClientAsync()
  try { $u = [System.Net.Sockets.TcpClient]::new('127.0.0.1', $Target) } catch { $c.Close(); continue }
  $a = $c.GetStream(); $b = $u.GetStream()
  $null = $open.Add(@($c, $u, $a.CopyToAsync($b), $b.CopyToAsync($a)))
}
"""
POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"


def _relay_port() -> int:
    return int(_cfg().get("cdp_relay_port", 9224))


def devtools_url(port: int | None = None) -> str:
    """Where the bot talks to Edge: the relay's port."""
    return f"http://127.0.0.1:{port or _relay_port()}"


def _relay_listening() -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(1.5)
        return s.connect_ex(("127.0.0.1", _relay_port())) == 0


def ensure_relay(wait_s: float = 15.0) -> None:
    """Start the Windows-side relay (hidden, as the user) if it isn't listening."""
    if _relay_listening():
        return
    script_win = str(PureWindowsPath(str(_cfg().edge_profile)).parent / "devtools-relay.ps1")
    script = Path(wsl_path(script_win))
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(RELAY_PS1.replace("\n", "\r\n"), encoding="utf-8")
    subprocess.Popen(
        [POWERSHELL, "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-File", script_win,
         "-Listen", str(_relay_port()), "-Target", str(int(_cfg().cdp_port))],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if _relay_listening():
            return
        time.sleep(0.5)
    raise RuntimeError("the DevTools relay on Windows did not start")


def _profile_pids() -> list[int]:
    """Windows process ids of the Edge running on this bot's own profile (exactly that one:
    AtsProfile-lever is not AtsProfile-leverage)."""
    path = str(PureWindowsPath(str(_cfg().edge_profile)))
    ps = ("$p = [regex]::Escape('" + path.replace("'", "''") + "') + '(\"|\\s|$)'; "
          "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object { $_.CommandLine -match $p } "
          "| ForEach-Object { $_.ProcessId }")
    try:
        out = subprocess.run([POWERSHELL, "-NoProfile", "-Command", ps], capture_output=True, text=True,
                             timeout=60, check=False).stdout
    except Exception:  # noqa: BLE001 - unknown: taken as not running
        return []
    return [int(x) for x in out.split() if x.strip().isdigit()]


def is_running(port: int | None = None, timeout: float = 5) -> bool:
    try:
        with urllib.request.urlopen(devtools_url(port) + "/json/version", timeout=timeout) as r:
            return "Browser" in json.loads(r.read())
    except Exception:  # noqa: BLE001 - not up (or not reachable)
        return False


def ensure_edge(start_url: str | None = None, wait_s: float = 25.0) -> None:
    """Start the Job Bot Edge if its DevTools port isn't answering yet."""
    cfg = _cfg()
    start_url = start_url or HOME
    ensure_relay()
    if is_running():
        return
    if _profile_pids():
        # This Edge is up but slow to answer (five bots at work). Starting it again would not
        # start anything: Windows opens a NEW, visible window in the running Edge (an
        # about:blank tab on the operator's screen, #290). Wait for it instead.
        deadline = time.monotonic() + max(wait_s, 60)
        while time.monotonic() < deadline:
            if is_running(timeout=10):
                return
            time.sleep(1)
        raise RuntimeError("the Job Bot Edge is running but its DevTools port does not answer; "
                           "not opening a second window")
    args = [f"--remote-debugging-port={int(cfg.cdp_port)}", f"--user-data-dir={cfg.edge_profile}",
            "--no-first-run", "--no-default-browser-check",
            # No "Restore pages" bubble after an unclean exit: the bot opens its own tabs.
            "--hide-crash-restore-bubble", "--disable-session-crashed-bubble",
            # Minimised windows are throttled by default: keep them working at full speed.
            "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling",
            # Off-screen too (the ATS bot's Edges, #290): a window that comes back up (a new
            # profile's first window, a pop-up) lands where the operator never sees it.
            *(["--window-position=-32000,-32000"] if bool(cfg.get("offscreen", False)) else []),
            start_url]
    if bool(cfg.get("start_minimized", True)):
        # Minimised, so a run never puts a window in front of the operator.
        quoted = ",".join("'" + a.replace("'", "''") + "'" for a in args)
        subprocess.Popen([POWERSHELL, "-NoProfile", "-Command",
                          f"Start-Process -FilePath '{cfg.edge_exe}' -WindowStyle Minimized -ArgumentList {quoted}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        subprocess.Popen([wsl_path(str(cfg.edge_exe)), *args],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if is_running():
            return
        time.sleep(0.5)
    raise RuntimeError(
        "Edge's DevTools port did not answer through the relay. Is another Edge already using the "
        "Job Bot profile without the port? Close the Job Bot Edge window and run again.")


HOME = "https://www.linkedin.com/feed/"


#: Where a window found off-screen is put back (top-left of the main screen).
ONSCREEN_AT = (40, 40)


def offscreen(bounds: dict, screen: tuple | None = None) -> bool:
    """A window placed where no screen is: the old --window-position=-32000,-32000 launches left
    every bot profile remembering -26214,-26214 (2026-12-16), so Edge kept reopening there.
    Given the screen it is on (``window.screen``: left, top, width, height), also one mostly off
    its edge: under 60 % of its width on the screen, or its title bar off it (a window at -1037 on
    a 1536-wide screen, 2026-12-18)."""
    left, top = bounds.get("left", 0), bounds.get("top", 0)
    if left < -2000 or top < -2000 or left > 20000 or top > 20000:
        return True
    if not screen:
        return False
    x, y, w, h = screen
    width = int(bounds.get("width") or 1000)
    shown = min(left + width, x + w) - max(left, x)
    return shown < 0.6 * min(width, w) or top < y - 20 or top > y + h - 80


def _bring_onscreen(cdp, wid: int, bounds: dict, screen: tuple | None = None) -> None:
    """Move an off-screen window into the visible area. A minimised or maximised window can't be
    moved, so it is made normal first; Edge saves the new place in the profile, so it stays fixed."""
    if bounds.get("windowState") != "normal":
        cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
    x, y, w, h = screen or (0, 0, 1400 + ONSCREEN_AT[0], 900 + ONSCREEN_AT[1])
    cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {
        "left": x + ONSCREEN_AT[0], "top": y + ONSCREEN_AT[1],
        "width": min(int(bounds.get("width") or 1200), 1400, w - ONSCREEN_AT[0]),
        "height": min(int(bounds.get("height") or 850), 900, h - ONSCREEN_AT[1])}})


def minimize(page) -> None:
    """Minimise the Job Bot Edge window (it stays open; pages keep working, see the launch
    flags), so a run never pops up in front of what the operator is doing. A window found
    off-screen is first moved into the visible area (operator, 2026-12-16), so bringing it up
    from the taskbar always shows it."""
    try:
        cdp = page.context.new_cdp_session(page)
        wid = cdp.send("Browser.getWindowForTarget")["windowId"]
        bounds = cdp.send("Browser.getWindowBounds", {"windowId": wid})["bounds"]
        try:
            screen = tuple(page.evaluate("[screen.availLeft || 0, screen.availTop || 0, screen.availWidth, screen.availHeight]"))
        except Exception:  # noqa: BLE001 - no page to ask: the far-away test alone
            screen = None
        if offscreen(bounds, screen):
            _bring_onscreen(cdp, wid, bounds, screen)
            bounds = dict(bounds, windowState="normal")
        if bool(_cfg().get("start_minimized", True)) and bounds.get("windowState") != "minimized":
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "minimized"}})
        cdp.detach()
    except Exception:  # noqa: BLE001 - a nicety; the run goes on either way
        pass


def new_tab(context):
    """The tab the bot works in: the one already open, never a new one.

    Opening a tab brings Edge's window up before it can be minimised again (a flash on
    the operator's screen); navigating inside a minimised window's own tab does not.
    Only with no tab at all is one created (Edge is then started minimised anyway).
    """
    pages = [p for p in context.pages if not p.is_closed()]
    page = pages[0] if pages else context.new_page()
    minimize(page)
    return page


def release(page) -> None:
    """Done with the bot's tab: it stays open (it is the only one); rest() takes it home."""
    return None


def rest() -> None:
    """Leave the Job Bot Edge between runs: one tab, on a blank page. The LinkedIn feed it rested
    on kept ~30% of a CPU busy all day and heated the laptop (operator, 2026-12-16); a blank page
    costs nothing. Edge itself stays open: starting it again takes the keyboard focus for a moment."""
    if not is_running():
        return
    try:
        with attached() as context:
            pages = list(context.pages)
            keep = pages[0] if pages else context.new_page()
            minimize(keep)
            for p in pages[1:]:
                p.close()
            if keep.url != "about:blank":
                keep.goto("about:blank", wait_until="commit", timeout=40000)
    except Exception:  # noqa: BLE001 - a nicety; the next run copes either way
        pass


def close() -> None:
    """Close the Job Bot Edge cleanly (as its X would), so no window waits between runs and
    no "Restore pages" bubble follows. The next run starts it again, still logged in."""
    if not is_running():
        return
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(devtools_url())
            browser.new_browser_cdp_session().send("Browser.close")
    except Exception:  # noqa: BLE001 - closing it is a nicety; the next run copes either way
        pass


def restart() -> None:
    """Stop the Job Bot Edge (only that profile's processes) and start it again.

    A long session can leave it accepting commands while no new tab navigates;
    a restart clears that, and the LinkedIn login survives in the profile.
    """
    pids = _profile_pids()
    if pids:
        ps = "Stop-Process -Force -ErrorAction SilentlyContinue -Id " + ",".join(str(p) for p in pids)
        subprocess.run([POWERSHELL, "-NoProfile", "-Command", ps], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=60, check=False)
    deadline = time.monotonic() + 30  # gone, all of it: else the start below would only wait for it
    while (is_running(timeout=2) or _profile_pids()) and time.monotonic() < deadline:
        time.sleep(1)
    ensure_edge()


def healthy(context, timeout_ms: int = 20000) -> bool:
    """Can the bot's tab navigate at all?"""
    page = new_tab(context)
    try:
        # The LinkedIn home page, where the bot rests anyway: a person's page, not robots.txt
        # (opened every half hour from a logged-in browser, that is a bot's signature).
        page.goto(HOME, wait_until="commit", timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001
        return False


def clear_tabs(port: int | None = None) -> int:
    """Close every tab of the Job Bot Edge but one blank one, over its plain DevTools address (no
    Playwright). A tab left paused (a page waiting for a debugger that went away) makes Playwright's
    connect hang for good: 2026-12-16 a stray tab held the SuccessFactors bot off its Edge. The
    bot's own tabs are parked on about:blank between runs, so nothing of a run is lost."""
    base = devtools_url(port)
    try:
        with urllib.request.urlopen(base + "/json/list", timeout=5) as r:
            pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
    except Exception:  # noqa: BLE001 - not up
        return 0
    keep = next((t for t in pages if t.get("url") == "about:blank"), None)
    if keep is None:
        try:
            req = urllib.request.Request(base + "/json/new?about:blank", method="PUT")
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:  # noqa: BLE001
            pass
    closed = 0
    for t in pages:
        if t is keep:
            continue
        try:
            urllib.request.urlopen(f"{base}/json/close/{t['id']}", timeout=5).read()
            closed += 1
        except Exception:  # noqa: BLE001
            pass
    return closed


def _connect(p, timeout_ms: float = 30000):
    """Attach Playwright to the Job Bot Edge; when that hangs, its stray tabs are closed and it is
    tried again, and then Edge is restarted: a stuck tab never keeps a bot off its browser."""
    try:
        return p.chromium.connect_over_cdp(devtools_url(), timeout=timeout_ms)
    except Exception as exc:  # noqa: BLE001
        log.warning("edge_connect_stuck", closed=clear_tabs(), error=str(exc)[:120])
    try:
        return p.chromium.connect_over_cdp(devtools_url(), timeout=timeout_ms)
    except Exception as exc:  # noqa: BLE001
        log.warning("edge_connect_restart", error=str(exc)[:120])
    restart()
    return p.chromium.connect_over_cdp(devtools_url(), timeout=timeout_ms)


@contextmanager
def _only_driver(wait_s: float = 60.0) -> Iterator[None]:
    """One program at a time in a Job Bot Edge. All of them work in its one tab (``new_tab``), so a
    second one sends the first's page elsewhere in the middle of a form: on 2026-12-31 a script
    reading job pages did that to the LinkedIn bot for 49 minutes: 35 jobs failed or were misjudged (#473).
    The lock is for the whole machine, not one checkout, and goes when its holder ends or dies."""
    path = Path(tempfile.gettempdir()) / f"jobbot-edge-{_relay_port()}.lock"
    with path.open("a+") as fh:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    fh.seek(0)
                    raise RuntimeError("another program is using this Job Bot Edge "
                                       f"(process {fh.read().strip() or 'unknown'}); not driving it too") from None
                time.sleep(0.5)
        fh.truncate(0)
        fh.write(str(os.getpid()))
        fh.flush()
        yield


@contextmanager
def attached() -> Iterator[object]:
    """Playwright attached to the running Job Bot Edge: yields its browser context.

    Only one program at a time; only detaches at the end: Edge, its windows and the login stay.
    """
    with _only_driver():
        yield from _attached()


def _attached() -> Iterator[object]:
    from playwright.sync_api import sync_playwright

    ensure_edge()
    with sync_playwright() as p:
        browser = _connect(p)
        try:
            yield browser.contexts[0] if browser.contexts else browser.new_context()
        finally:
            browser.close()  # over CDP this disconnects; the Edge process keeps running
