"""The page as the filler sees it: boxes, lists, buttons, through one reader (see.js), in every frame."""
from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from pathlib import Path

_SEE = (Path(__file__).parent / "see.js").read_text()
_CHALLENGE = re.compile(r"recaptcha|hcaptcha|turnstile|challenges\.cloudflare|arkoselabs|funcaptcha|geetest|datadome", re.I)


def norm(text) -> str:
    """Case, spaces, accents, little pictures and the kinds of quotes and dashes aside, nothing else: what makes two texts the same."""
    s = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200B-\u200F]", "", str(text if text is not None else "")).replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c)) if not s.isascii() else s
    return re.sub(r"\s+", " ", re.sub(r"[‐‑‒–—]", "-", s)).strip().lower()


#: The boxes of a form that only signs in (one password, no file), or null.
LOGIN = ("S => { const all = S.read(), pw = all.filter(b => b.input === 'password'), form = b => { const e = S.el(b.id); return e && e.closest('form'); }; "
         "if (pw.length !== 1 || !form(pw[0])) return null; const mine = all.filter(b => form(b) === form(pw[0])); "
         "return mine.some(b => b.kind === 'file') || mine.length > 4 ? null : mine.map(b => b.id); }")


class Frozen(RuntimeError):
    """The page's own code runs without end: nothing asked of it is ever answered."""


#: Seconds a page may take to answer one look, press or word typed.
PATIENCE = 60
#: The same for where a page within the page stands.
ASIDE_PATIENCE = 8


def limited(thing, gone: list, patience: float | None = None):
    """Whatever is asked of this part of the browser is given up after PATIENCE; by itself it would be waited for without end.
    ``gone`` is shared by the parts of one page: after the first time nothing more is asked of it, so that no step that
    puts up with an error goes on as if the page were there."""
    wait = type(thing)._sync

    def sync(coro):
        async def soon():
            if gone:
                coro.close()
                raise Frozen(gone[0])
            try:
                return await asyncio.wait_for(coro, patience or PATIENCE)
            except (asyncio.TimeoutError, TimeoutError) as exc:
                gone.append(f"the page has not answered for {PATIENCE} seconds")
                raise Frozen(gone[0]) from exc
        return wait(thing, soon())
    thing._sync = sync
    return sync


class _Stuck(list):
    """Notes the time when a part of the page has not answered; asked for again later, it gets another chance."""
    def __init__(self, stuck: dict, k):
        super().__init__()
        self.stuck, self.k = stuck, k

    def append(self, x) -> None:
        super().append(x)
        self.stuck[self.k] = time.time() + 60


class Slow(Exception):
    """One box used up its time (a list of towns that never came took 11 minutes, 2027-01-01)."""


class Page:
    def __init__(self, page):
        self.until = 0.0  # when the box at hand has had its time; 0: no limit
        self.page = getattr(page, "page", None) or page
        self.gone: list = []
        self._timed: set = set()
        self._nth: dict = {}
        self._stuck: dict = {}  # parts of the page that did not say where they stand, and until when they are left out
        for part in (self.page.mouse, self.page.keyboard):
            limited(part, self.gone)
        self._open: dict = {}  # what the page asked of a server, and since when
        self.aside = False  # leave out the sign-in that stands beside the form
        self._mute: dict = {}  # frames that gave no answer, and when: a question to one would wait for ever
        self.lines: dict = {}  # frames that run apart from the page, each with its own line to the browser
        self._long: set = set()  # addresses that once stayed open for long: a line kept open, no answer to a press
        for event, act in (("request", self._asked), ("requestfinished", self._told), ("requestfailed", self._told)):
            self.page.on(event, act)

    def _asked(self, r) -> None:
        if r.resource_type in ("xhr", "fetch"):
            self._open[r] = time.time()

    def _told(self, r) -> None:
        self._open.pop(r, None)

    @property
    def busy(self) -> bool:
        for r, since in list(self._open.items()):
            if time.time() - since > 5:
                self._long.add(r.url.split("?")[0])
                self._open.pop(r, None)
        return any(r.url.split("?")[0] not in self._long for r in self._open)

    def close(self) -> None:
        for event, act in (("request", self._asked), ("requestfinished", self._told), ("requestfailed", self._told)):
            self.page.remove_listener(event, act)
        for d in self.lines.values():
            try:
                d.detach()
            except Exception:  # noqa: BLE001 - it went with its frame
                pass
        self.lines.clear()

    # -- looking
    def js(self, frame, code: str, *args):
        """``code`` is a function of (S, ...args)."""
        if frame not in self._timed:
            self._timed.add(frame)
            limited(frame, self.gone)
        for go in range(2):
            try:
                if not frame.evaluate("() => !!window.__see"):
                    frame.evaluate(_SEE)
                return frame.evaluate("a => (" + code + ")(window.__see, ...a)", list(args))
            except Frozen:
                raise
            except Exception:
                if go or frame.is_detached():
                    raise
                self.nap(300)  # the page was just going to another one

    def ask(self, frame, code: str, *args):
        """As js, of a frame that may go away while it is asked: None then. The page itself going is still an error."""
        try:
            return self.js(frame, code, *args)
        except Exception:
            if frame == self.page.main_frame or self.page.is_closed():
                raise
            for _ in range(10):  # the word that it is gone can come a little later
                if frame.is_detached():
                    return None
                self.page.wait_for_timeout(50)
            raise

    def element(self, frame):
        """Where a page within the page stands. One that is stuck has no such place to tell: it is left out for a minute,
        and the rest of the page goes on."""
        k = (frame, frame.url)
        if time.time() < self._stuck.get(k, 0):
            raise Frozen("a part of the page does not answer")
        own, here = vars(frame).get("_sync"), []
        limited(frame, here, ASIDE_PATIENCE)
        try:
            e = frame.frame_element()
        finally:
            del frame._sync
            if own:
                frame._sync = own
            if here:
                self._stuck[k] = time.time() + 60
        limited(e, _Stuck(self._stuck, k), ASIDE_PATIENCE)
        return e

    def frames(self) -> list:
        out = []
        for f in self.page.frames:
            if f.is_detached() or not f.url or _CHALLENGE.search(f.url or ""):
                continue
            if f != self.page.main_frame:
                try:
                    b = self.element(f).bounding_box()
                    if not b or b["width"] < 80 or b["height"] < 40 or not self.element(f).is_visible():
                        continue
                except Exception:  # noqa: BLE001 - gone meanwhile
                    continue
                if not self.answers(f):
                    continue
            out.append(f)
        return out

    def answers(self, frame) -> bool:
        """This frame can be asked at all. One still waiting for its page, or stuck, is left out and tried again later."""
        k = (frame, frame.url)
        if time.time() - self._mute.get(k, 0) < 4:
            return False
        try:
            frame.wait_for_function("() => true", timeout=900)
            self._mute.pop(k, None)
            return True
        except Exception:  # noqa: BLE001
            self._mute[k] = time.time()
            return False

    def boxes(self) -> list[dict]:
        out = []
        for f in self.frames():
            try:
                got = self.js(f, "S => S.read()")
                if self.aside and (door := self.js(f, LOGIN)):
                    got = [b for b in got if b["id"] not in door]
            except Exception:  # noqa: BLE001 - a frame that is no page
                continue
            names: dict = {}
            for b in got:
                names.setdefault(b.get("dom") or norm(b["question"]), []).append(b["id"])
            nth = {k: self._number((f, k), ids) for k, ids in names.items()}
            for b in got:
                k = (b.get("dom") or norm(b["question"]),)  # what a file box is called changes with the file in it; what kind a box is can change with its answer
                if b["input"] == "password" and b["held"]:
                    b["held"] = "•••"  # that there is one, never which
                out.append({**b, "frame": f, "key": (self.page.frames.index(f), *k, nth[k[0]].pop(0))})
        return out

    def _number(self, name, ids: list) -> list[int]:
        """The first, second, ... of its name, and that for good: with "I work here" the job's "End date" goes away, and the
        school's is still the second."""
        had, now = self._nth.setdefault(name, {}), {}
        for i in ids:
            if i in had and had[i] not in now.values():
                now[i] = had[i]
        free = (n for n in range(1, 9999) if n not in now.values())
        for i in ids:
            if i not in now:
                now[i] = next(free)
        had.update(now)
        return [now[i] for i in ids]

    def beside_login(self) -> bool:
        """A file box, and in another form of the same page a password."""
        return any(self.ask(f, f"S => {{ const d = ({LOGIN})(S); return !!d && S.read().some(b => b.kind === 'file' && !d.includes(b.id)); }}") for f in self.frames())

    def gather(self, name: str) -> list[dict]:
        """buttons / entries / orphans of every frame, each with its frame."""
        out = []
        for f in self.frames():
            try:
                out += [{**x, "frame": f} if isinstance(x, dict) else x for x in self.js(f, f"S => S.{name}()")]
            except Exception:  # noqa: BLE001
                continue
        return out

    def captcha(self) -> bool:
        """A challenge for a person is on the page, not the badge that only watches."""
        for f in self.page.frames:
            u = f.url or ""
            if not _CHALLENGE.search(u) and not re.search(r"captcha", self._title(f), re.I) or "size=invisible" in u:
                continue
            try:
                b = self.element(f).bounding_box()
                if b and b["width"] > 120 and b["height"] > 50 and self.element(f).is_visible() and "badge" not in str(self.element(f).evaluate("e => (e.closest('[class*=badge]') || {}).className || ''")):
                    return True
            except Exception:  # noqa: BLE001
                continue
        ask = re.compile(r"captcha|(enter|type) .{0,30}(characters|letters|text|code) .{0,30}(image|picture|shown|see)", re.I)
        return any(b["kind"] == "text" and ask.search(b["question"]) for b in self.boxes()) or any(self.gather("puzzles"))

    def _title(self, f) -> str:
        try:
            return "" if f == self.page.main_frame else str(self.element(f).get_attribute("title") or "")
        except Exception:  # noqa: BLE001
            return ""

    # -- waiting
    def nap(self, ms: float) -> None:
        """A pause, which is not answered either when the line to the browser is stuck (JazzHR after the resume, 2026-12-31: 13 minutes)."""
        if self.until and time.time() > self.until:
            self.until = 0.0  # said once: what clears up after it may pause again
            raise Slow("took too long")
        own = vars(self.page).get("_sync")  # the limit is for this pause alone: opening a page may take longer
        try:
            limited(self.page, self.gone)(self.page._impl_obj.wait_for_timeout(ms))
        finally:
            if own is None:
                del self.page._sync
            else:
                self.page._sync = own

    def greyed(self) -> bool:
        """A form is there, and the page keeps most of it shut."""
        for f in self.frames():
            try:
                if self.js(f, "S => S.greyed()"):
                    return True
            except Exception:  # noqa: BLE001 - a frame that is no page
                continue
        return False

    def awake(self, most: float = 20000) -> bool:
        """Until the page lets one fill its form."""
        end = time.time() + most / 1000
        while self.greyed():
            if time.time() > end:
                return False
            self.nap(250)
        return True

    def quiet(self, most: float = 3000) -> None:
        """Until nothing asked of a server is open."""
        end = time.time() + most / 1000
        while self.busy and time.time() < end:
            self.nap(50)

    def still(self, frame, most: float = 2500, calm: int = 2) -> None:
        """Until the boxes and the words stop changing."""
        end, was, same = time.time() + most / 1000, None, 0
        while time.time() < end:
            now = self.js(frame, "S => { S.read(); return S.sign(); }")
            same = same + 1 if now == was and not self.busy else 0
            if same >= calm:
                return
            was = now
            self.nap(80)

    # -- acting: real mouse and keyboard only
    def handle(self, frame, i):
        return frame.evaluate_handle("i => window.__see.el(i)", i).as_element()

    def place(self, frame, e) -> dict | None:
        """Where it is drawn in the window. A frame can be drawn smaller or larger than it takes itself for (a screen
        at 125 %), and then the browser's own word for the place is wrong."""
        if frame == self.page.main_frame:
            return e.bounding_box()
        x, y, w, h = e.evaluate("e => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }")
        k = 1.0
        while frame.parent_frame:
            inner = frame.evaluate("innerWidth")
            ox, oy, z = self.element(frame).evaluate("""(e, inner) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e), t = e.offsetWidth ? r.width / e.offsetWidth : 1, p = parseFloat(s.paddingLeft) || 0, q = parseFloat(s.paddingTop) || 0;
                const w = e.clientWidth - p - (parseFloat(s.paddingRight) || 0), k = inner && w && Math.abs(w / inner - 1) > .03 ? w / inner : 1; return [r.x + (e.clientLeft + p) * t, r.y + (e.clientTop + q) * t, t * k]; }""", inner)
            x, y, w, h, k = ox + x * z, oy + y * z, w * z, h * z, k * z
            frame = frame.parent_frame
        return {"x": x, "y": y, "width": w, "height": h, "scale": k}

    def line(self, frame, e):
        """The frame's own line to the browser, and where the element's corner lies on it. A form from another site runs
        apart from the page around it, and a press given to that page need not get through. None: it has no line of its own."""
        x, y = e.evaluate("e => { const r = e.getBoundingClientRect(); return [r.x, r.y]; }")
        while frame.parent_frame:
            if frame not in self.lines:
                try:
                    self.lines[frame] = self.page.context.new_cdp_session(frame)
                except Exception:  # noqa: BLE001 - it runs together with the page around it
                    pass
            if frame in self.lines:
                return self.lines[frame], x, y
            ox, oy = self.element(frame).evaluate("e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return [r.x + e.clientLeft + (parseFloat(s.paddingLeft) || 0), r.y + e.clientTop + (parseFloat(s.paddingTop) || 0)]; }")
            x, y, frame = x + ox, y + oy, frame.parent_frame
        return None

    def in_sight(self, frame, e) -> None:
        """A form inside another page: what is brought into view in its own frame can still lie far below the edge of
        the window, as not every browser scrolls the page around it. That page is scrolled then, from the inside out."""
        if frame == self.page.main_frame:
            return
        try:
            for _ in range(3):
                box = self.place(frame, e)
                w, h = self.page.evaluate("[innerWidth, innerHeight]")
                if not box:
                    return
                x, y = box["x"] + box["width"] / 2, box["y"] + min(box["height"], 60) / 2
                if 40 < y < h - 40 and 0 < x < w:
                    return
                dx, dy, f, moved = (0 if 0 < x < w else x - w / 2), (0 if 40 < y < h - 40 else y - h / 2), frame, False
                while f.parent_frame and not moved:
                    moved = self.element(f).evaluate("""(e, [dx, dy]) => { let done = false; for (let x = e.parentElement || e.getRootNode().host; x; x = x.parentElement || x.getRootNode().host) {
                        const s = x === document.scrollingElement, o = getComputedStyle(x); if (!s && !/auto|scroll/.test(o.overflowY + o.overflowX)) continue;
                        const t = x.scrollTop, l = x.scrollLeft; x.scrollBy({left: dx, top: dy, behavior: 'instant'}); dx -= x.scrollLeft - l; dy -= x.scrollTop - t; done = done || x.scrollTop !== t || x.scrollLeft !== l; if (Math.abs(dx) < 2 && Math.abs(dy) < 2) break; }
                        return done; }""", [dx, dy])
                    f = f.parent_frame
                if not moved:
                    return
                self.page.wait_for_timeout(120)
        except Exception:  # noqa: BLE001 - it moves, or it went
            pass

    def click(self, frame, i) -> bool:
        e = self.handle(frame, i)
        if not e:
            return False
        try:
            e.scroll_into_view_if_needed(timeout=1500)
        except Exception:  # noqa: BLE001 - it moves, or it went
            pass
        self.in_sight(frame, e)
        at = self.js(frame, "(S, i) => S.point(i)", i)
        if not at and (over := self.js(frame, "(S, i) => S.over(i)", i)):
            e, at = self.handle(frame, over), self.js(frame, "(S, i) => S.point(i)", over)
        if at and frame != self.page.main_frame and self._through(frame, e, at, seen=True):
            return True  # the ready-made click scrolls the page around the frame once more, and away from the box
        try:
            e.click(position=at, timeout=2500) if at else e.click(timeout=1500)
            return True
        except Exception:  # noqa: BLE001 - covered or gone
            return bool(at) and self._through(frame, e, at)

    def _through(self, frame, e, at, seen: bool = False) -> bool:
        """The element lets the mouse through to the row it sits in (S.point has seen that nothing else lies there): press that very spot."""
        try:
            r = self.place(frame, e)
            k = r.get("scale", 1)
            x, y = r["x"] + at["x"] * k, r["y"] + at["y"] * k
            inside = "([x, y]) => { const t = document.elementFromPoint(x, y); return !!t && /^i?frame$/.test(t.localName); }"
            if frame != self.page.main_frame and not self.page.main_frame.evaluate(inside, [x, y]):
                return False
            if not seen and not e.evaluate("e => { for (let x = e; x && x.nodeType === 1; x = x.parentElement) if (getComputedStyle(x).pointerEvents === 'none') return true; return false; }"):
                return False
            if frame != self.page.main_frame and (own := self.line(frame, e)):
                d, x, y = own[0], own[1] + at["x"], own[2] + at["y"]
                d.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
                for t in ("mousePressed", "mouseReleased"):
                    d.send("Input.dispatchMouseEvent", {"type": t, "x": x, "y": y, "button": "left", "clickCount": 1})
                return True
            self.page.mouse.click(x, y)
            return True
        except Exception:  # noqa: BLE001 - gone
            self.lines.pop(frame, None)  # the frame may have gone on to another page, and its line with it
            return False

    def focus(self, frame, i) -> None:
        e = self.handle(frame, i)
        if e:
            e.evaluate("e => e.focus({preventScroll: true})")

    def key(self, k: str) -> None:
        self.page.keyboard.press(k)

    def type(self, text: str, slow: bool = False) -> None:
        if slow and len(text) <= 60:  # a box that puts its own signs between the letters loses its place when they come fast
            code = self.page.evaluate("() => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return !!a && /^\\+\\d/.test(a.value || ''); }")
            self.key("End" if code else "Home")  # behind the country's code that cannot be taken away, else where the pattern begins
            self.nap(120)
            self.page.keyboard.type(text, delay=70)
        elif len(text) > 60 or "\n" in text:
            self.page.keyboard.insert_text(text)
        else:
            self.page.keyboard.type(text, delay=6)

    def clear(self) -> None:
        """Only where something stands: in an empty box these keys take away the last pick of a list."""
        if self.page.evaluate("() => { let a = document.activeElement; while (a && (a.shadowRoot || a.contentDocument)) { const n = a.shadowRoot ? a.shadowRoot.activeElement : a.contentDocument.activeElement; if (!n) break; a = n; } return !a || a.localName === 'iframe' || !('value' in a) || a.value !== ''; }"):
            self.key("Control+A")
            self.key("Delete")
            if re.match(r"\+\d", held := self.page.evaluate(_WRITTEN)):  # a box that keeps the country's code refuses to be emptied at once: digit by digit, from its end
                self.key("End")
                for _ in range(len(held)):
                    self.key("Backspace")
                    if (now := self.page.evaluate(_WRITTEN)) == held:
                        break
                    held = now

    def wheel(self, frame, i, by: float) -> None:
        e = self.handle(frame, i)
        if e:
            self.in_sight(frame, e)
        b = e and self.place(frame, e)
        if b and frame != self.page.main_frame and (own := self.line(frame, e)):
            w, h = e.evaluate("e => [e.offsetWidth, e.offsetHeight]")
            try:
                own[0].send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": own[1] + w / 2, "y": own[2] + min(h / 2, 80), "deltaX": 0, "deltaY": by})
            except Exception:  # noqa: BLE001 - gone on to another page
                self.lines.pop(frame, None)
        elif b:
            self.page.mouse.move(b["x"] + b["width"] / 2, b["y"] + min(b["height"] / 2, 80))
            self.page.mouse.wheel(0, by)


_WRITTEN = "() => { let a = document.activeElement; while (a && (a.shadowRoot || a.contentDocument)) { const n = a.shadowRoot ? a.shadowRoot.activeElement : a.contentDocument.activeElement; if (!n) break; a = n; } return a && typeof a.value === 'string' ? a.value : ''; }"


def keep_drawing(page) -> None:
    """A window that is minimised draws about once a second and every click waits for that. Asked for its
    picture all along, it keeps drawing. Only slower without it."""
    try:
        cdp = page.context.new_cdp_session(page)

        def drawn(frame) -> None:
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": frame["sessionId"]})
            except Exception:  # noqa: BLE001 - the page is closing: an error here leaves the program hanging
                pass

        cdp.on("Page.screencastFrame", drawn)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 1, "maxWidth": 64, "maxHeight": 64})
    except Exception:  # noqa: BLE001
        pass
