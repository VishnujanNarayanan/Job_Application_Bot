"""One answer into one box, and the proof that the page holds it (#444).

Each act ends in a look at the page. ``put`` returns "" when the page holds the answer, else why it does not:
"no-option" (the list does not have it) or "unknown" (nothing we know of works, or the page cannot confirm it)."""
from __future__ import annotations

import json
import re
from decimal import Decimal
import time
from datetime import date
from urllib.parse import urlsplit

from .page import Page, norm

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


class No(Exception):
    """Why a box was left."""


def as_date(want) -> tuple[int, int, int | None] | None:
    t = str(want or "").strip()
    if m := re.fullmatch(r"(\d{4})-(\d\d)(?:-(\d\d))?", t):
        return int(m[1]), int(m[2]), int(m[3]) if m[3] else None
    if (m := re.fullmatch(r"(\d{1,2})[/-](\d{4})", t)) and 1 <= int(m[1]) <= 12:
        return int(m[2]), int(m[1]), None
    m = re.fullmatch(r"(?:(\d{1,2})(?:st|nd|rd|th)? )?([A-Za-z]{3,9})\.?,? (\d{4})", t) or re.fullmatch(r"(?:)()([A-Za-z]{3,9}) (\d{4})", t)
    at = m and next((i for i, x in enumerate(MONTHS) if x.startswith(m[2].lower())), None)
    return (int(m[3]), at + 1, int(m[1]) if m[1] else None) if m and at is not None else None


def same_option(text: str, want: str, home: tuple[str, ...] = ()) -> bool:
    return norm(text) == norm(want)


def choose(items: list[dict], want: str, home: tuple[str, ...] = ()) -> dict | None:
    """The one option that is the answer: the same words; else, for a place, the one that adds only the
    applicant's own state and country to it. Never the first, never one that merely contains it."""
    live = [i for i in items if not i.get("off")]
    hit = [i for i in live if norm(i["text"]) == norm(want)]
    if hit:
        return hit[0]
    if re.fullmatch(r"\d{5,}", want.strip()):  # a postal code says it all: the place written behind it changes nothing
        return next((i for i in live if re.match(rf"\s*{want.strip()}\s*[,(–-]\s*[^\W\d]", i["text"])), None)
    own = {norm(h) for h in home}
    if own:
        more = [i for i in live if (p := [x.strip() for x in norm(i["text"]).split(",")]) and len(p) > 1 and p[0] == norm(want).split(",")[0].strip() and all(x in own or x == norm(want) for x in p[1:])]
        if len({norm(i["text"]) for i in more}) >= 1:
            return max(more, key=lambda i: len(i["text"]))
    return None


#: A whole address as one option: "Rose Hill, Kochi, Ernakulam, Kerala, India - 682001".
WHOLE_ADDRESS = re.compile(r"\s*[^,]+(?:,[^,]+){2,}[\s,–-]+(\d{4,7})\s*")


def addresses(items: list[dict]) -> bool:
    return len(items) >= 2 and sum(bool(WHOLE_ADDRESS.fullmatch(i["text"])) for i in items) > len(items) * 0.6


LONG: dict[tuple, list[dict]] = {}  # the longest lists, as they were read


same_items = lambda a, b: [norm(i["text"]) for i in a.get("items", [])] == [norm(i["text"]) for i in b.get("items", [])]
#: Where the plain name in an option ends: "India (भारत) +91", "Kochi, Kerala".
LEAD = re.compile(r"\s*[(\[+]|\s[-–—|/]\s|,")


class Hand:
    def __init__(self, page: Page, home: tuple[str, ...] = ()):
        self.heads: dict[tuple, str] = {}  # how a long list begins -> the question it stood under first
        self.slow = self.undoing = False
        self.whole = False  # the list just looked at holds nothing more than it shows
        self.below: list[str] = []
        self.clear_way = lambda: False  # closes a notice that lies over the form; True: there was one
        self.p, self.home, self.listed = page, home, set()  # listed: text boxes that turned out to be lists
        self.units: dict[tuple, set] = {}  # words the page writes behind a number, by box, once the answer was given for them
        self.extra = ""  # what stood there when it did
        self.told = ""  # what the page said was wrong with the box at hand
        self.code = next((h for h in home if re.fullmatch(r"\d{4,7}", h)), "")  # the applicant's own postal code
        self.took = ""  # what the box shows after an address was picked by that code: "Ernakulam", where "Kochi" was wanted

    # -- lists ------------------------------------------------------------------------------------------------------
    def popup(self, b) -> dict:
        return self.p.js(b["frame"], "(S, i) => S.popup(i)", b["id"])

    def facts(self, b) -> dict | None:
        return self.p.js(b["frame"], "(S, i) => S.facts(i)", b["id"])

    def again(self, b) -> dict:
        """The same box after the page drew it anew."""
        if self.p.js(b["frame"], "(S, i) => !!S.el(i)", b["id"]):
            return b
        for _ in range(12):
            for x in self.p.boxes():
                if x["key"] == b["key"]:
                    b.update(x)
                    return b
            self.p.nap(80)
        raise No("unknown")

    def wait(self, b, first: float = 900, most: float = 9000, need: str | None = None) -> dict:
        """What came up, once it stops changing. need: the note that stood there before the typing; it is no answer to it."""
        t0, was, same = time.time(), None, 0
        while True:
            got = self.popup(b)
            now = (got["open"], got.get("kind"), tuple(i["text"] for i in got.get("items", [])), got.get("note"))
            same = same + 1 if now == was else 0
            was, ms = now, (time.time() - t0) * 1000
            if got["open"] and not got["busy"] and same >= 2 and not (self.p.busy and ms < 3000) and not (need is not None and got["kind"] == "note" and got["note"] == need and ms < first):
                return got
            if not got["open"] and ms > first and not self.p.busy or ms > most:
                return got
            self.p.nap(60)

    def open(self, b) -> dict:
        """Its list. One that stood under another question before may be that one's, still on its way out: a page that is
        slow to take a long list away showed the subjects under "Is it your highest level of education?" (2027-01-01)."""
        got = self.open_once(b)
        head = tuple(norm(i["text"]) for i in got.get("items", [])[:12]) if got["open"] and got.get("kind") == "options" else ()
        if len(head) > 7:
            name = norm(b["question"])
            if self.heads.setdefault(head, name) != name:
                self.shut(self.again(b))
                self.p.nap(900)
                self.p.quiet(2500)
                got = self.open_once(self.again(b))
        return got

    def open_once(self, b) -> dict:
        """Opened by whatever opens it."""
        f = b["frame"]
        self.p.js(f, "S => S.mark()")
        if not self.p.click(f, b["face"] if b["how"] != "drawn" else b["id"]) and b["how"] == "line":
            self.p.focus(f, b["id"])  # its pick lies over the line; once entered, the line comes forward
            self.p.nap(150)
            self.p.click(f, b["face"])
        got = self.wait(b)
        if got["open"]:
            return got
        b = self.again(b)
        if (self.facts(b) or {}).get("focus"):  # one that opens when it is entered has to be left first
            self.p.key("Tab")
            self.p.nap(80)
            self.p.click(f, b["face"] if b["how"] != "drawn" else b["id"])
            if (got := self.wait(b))["open"]:
                return got
        a = self.p.js(f, "(S, i) => S.arrow(i)", b["id"])
        if a:
            # The box is let go of first. Pressed from inside it, the arrow takes the focus away, and a box that shuts its
            # list a moment after it is left then shuts the one the arrow has just opened.
            self.p.js(f, "S => { const a = S.active(); a && a !== document.body && a.blur && a.blur(); }")
            self.p.nap(350)
            self.p.click(f, a)
            if (got := self.wait(b))["open"]:
                return got
        self.p.focus(f, b["id"])
        if self.p.js(f, "S => { const a = S.active(); return !(a && a.localName === 'input' && /^(number|range|date|month|week|time|datetime-local)$/.test(a.type)); }"):  # there an arrow changes what is held
            self.p.key("ArrowDown")
        return self.wait(b)

    def shut(self, b) -> None:
        """Whatever is open goes away without a pick, and the box is left."""
        f = b["frame"]
        for way in ("Escape", "Escape", "aside", "Tab"):  # not Tab first: many lists take the marked option on it
            got = self.popup(b) if self.p.js(f, "S => S.open.length") else {"open": False}
            if not got["open"]:
                break
            if way == "aside":
                self.p.page.mouse.click(3, 3)
            elif way == "Escape":
                if self.p.js(f, "(S, i) => !!S.el(i)", b["id"]):
                    i = self.p.js(f, "(S, i) => S.typeInto(i)", b["id"]) or b["id"]
                    self.p.focus(f, i)
                self.p.key(way)
            else:
                self.p.key(way)
            self.p.nap(220)
        self.p.js(f, "S => S.leave()")

    def at_the_end(self, b, got: dict) -> dict:
        """The list after going to its end, where some fetch the next part."""
        self.p.wheel(b["frame"], got["scroll"]["id"], 1000000)
        for _ in range(4):  # it may be on its way
            self.p.nap(350)
            self.p.quiet(2500)
            end = self.wait(b, first=200)
            if not same_items(end, got):
                break
        return end

    def all_options(self, b, got: dict, stop=None) -> tuple[list[dict], dict | None]:
        """Every option, also those that are only drawn, or only fetched, when the list is scrolled.
        ``stop``: leave off at the option that is wanted, in sight."""
        seen: dict[str, dict] = {}
        f, idle = b["frame"], 0
        if (got.get("scroll") or {}).get("top", 0) > 4 and not (stop and choose(got["items"], stop, self.home)):  # some open where they were left
            self.p.wheel(f, got["scroll"]["id"], -100000)
            self.p.nap(150)
            got = self.wait(b, first=200)
        sc, n = got.get("scroll"), len(got["items"])
        if sc and n > 7 and self.p.js(f, "(S, a) => S.drawnAll(a[0], a[1], a[2])", [sc["id"], got["items"][0]["id"], got["items"][-1]["id"]]):
            # all of them are there already: one look at the end, where some fetch more, instead of going down row by row
            for i in got["items"]:
                seen.setdefault(norm(i["text"]), i)
            if stop and (hit := choose(got["items"], stop, self.home)):
                return list(seen.values()), hit
            end = self.at_the_end(b, got)
            if end["open"] and same_items(end, got):
                return list(seen.values()), None
            got = end if end["open"] else self.open(self.again(b))  # some go away when their end is reached
        for turn in range(150):
            for i in got["items"]:
                seen.setdefault(norm(i["text"]), i)
            if stop and (hit := choose(got["items"], stop, self.home)):
                return list(seen.values()), hit
            sc = got.get("scroll")
            if not sc:
                break
            n = len(seen)
            e = self.p.handle(f, sc["id"])  # drawn anew meanwhile: the next look finds the new one
            box = e and e.bounding_box() or {"height": 200}
            self.p.wheel(f, sc["id"], max(40, box["height"] * 0.8))
            self.p.nap(90)
            self.p.quiet(2500)
            got = self.wait(b, first=200)
            if not got["open"]:
                break
            end = got.get("scroll") and got["scroll"]["top"] == sc["top"]
            idle = idle + 1 if end and len(seen) == n and all(norm(i["text"]) in seen for i in got["items"]) else 0
            if idle >= 2:
                break
            if idle:
                self.p.nap(350)  # the next part may be on its way
        return list(seen.values()), None

    def asked_for(self, b, got: dict, known) -> list[str]:
        """The options that come up for the saved answer, when it is among them; nothing else is said by an empty list."""
        f, sc = b["frame"], got.get("scroll")
        i = got.get("search") or self.p.js(f, "(S, i) => S.typeInto(i)", b["id"])
        if not sc or not i:
            return []
        if self.p.js(f, "(S, a) => S.drawnAll(a[0], a[1], a[2])", [sc["id"], got["items"][0]["id"], got["items"][-1]["id"]]):
            # All that is drawn is all there is, unless more comes at its end: of thousands of towns a site sends a few at a time.
            end = self.at_the_end(b, got)
            if end["open"] and same_items(end, got):
                self.whole = True
                return []
            got = end if end["open"] else self.open(self.again(b))
        want = known()
        if not isinstance(want, str) or not re.search(r"[A-Za-z]{3}|\d{4}", want) or len(want) > 60:
            return []
        old = [x["text"] for x in got["items"]]
        self.p.focus(f, i)
        if self.astray(b, i):
            return []
        self.p.type(LEAD.split(want)[0].strip())
        now = got
        for _ in range(25):
            self.p.nap(120)
            self.p.quiet(1500)
            now = self.popup(b)
            if now["open"] and now.get("items") and [x["text"] for x in now["items"]] != old:
                break
        items = [x["text"] for x in now.get("items", [])]
        plain = lambda x: norm(LEAD.split(x)[0])
        full = norm(want) if len(want.split()) > 2 else None  # "University of ... Studies", and the list adds its town; never "Kochi" for "Kochi Palace"
        named = [x for x in items if plain(x) == plain(want) or full and norm(x).startswith(full + " ")]  # several of that name: which one is for the answer to say
        if items == old or not (named or items and choose(now["items"], want, self.home)):
            items = []
        elif len(items) >= 60 and named:  # what fits stands first, everything else after it
            items = named
        self.p.focus(f, i)
        self.p.clear()  # as it was
        self.p.nap(150)
        return items if len(items) < 60 else []

    def options(self, b, known=None) -> list[str]:
        """What a list offers. Empty when it offers nothing until something is typed.
        ``known``: gives the saved answer, if there is one. A list with a line to type in, whose options are not all
        there, is asked for it first; only when that finds nothing is the list read from top to bottom."""
        if b.get("options"):
            return [o["text"] for o in b["options"]]
        got = self.open(b)
        items = []
        if got["open"] and got["kind"] == "options":
            seen = (urlsplit(b["frame"].url).netloc, norm(b["question"]), tuple(i["text"] for i in got["items"][:40]), bool(got.get("scroll")))
            items = LONG.get(seen) if len(got["items"]) > 7 else None
            self.whole = False
            if items is None and known and (few := self.asked_for(b, got, known)):
                b["calendar"] = False
                self.shut(self.again(b))
                return few
            if items is None:
                if self.whole:  # its end was looked at just now
                    items = list({norm(i["text"]): i for i in reversed(got["items"])}.values())[::-1]
                else:
                    now = self.popup(b)
                    got = now if now["open"] else self.open(self.again(b))
                    items = self.all_options(b, got)[0]
                if len(items) > 200:  # read through once: the same list on the form after the sign-up is not read again
                    LONG[seen] = items
        b["calendar"] = got.get("kind") == "calendar"
        b["many"] = bool(got.get("many"))
        self.shut(b)
        return [i["text"] for i in items]

    def shows(self, facts: dict, want: str, was: dict) -> bool:
        """The box itself, or the words in or beside it, say the answer."""
        w = norm(want)
        if norm(facts["value"]) == w:
            return True
        said = [norm(x) for x in facts["shown"]]
        if w in said or any(w in [y.strip() for y in re.split(r"[,;|•]", x)] for x in said + [norm(facts["value"])]):
            return True
        return bool(choose([{"text": x} for x in (facts["value"], *facts["shown"]) if x], want, self.home))  # "Kochi, Keralam, India": the same town, as this list writes its state

    def pick(self, b, want: str, many: bool = False, was: dict | None = None) -> None:
        """One option of a list, by its exact words; raises No."""
        f, was = b["frame"], was or self.facts(self.again(b)) or {}  # was: before anything was typed
        half = want[:-1] if len(want) > 3 else want
        found = asked = wrote = False
        ended, same = None, False  # how the box stood after the last try
        for way in ("open", "type", "scroll", "keys"):
            if same and way == "scroll":
                continue  # pressed twice, the second time with a pause, and it came to the same: so it would again. The keyboard is still to try
            b = self.again(b)
            got = self.popup(b) if way != "open" or many else {"open": False}
            got = got if got["open"] else self.open(b)
            if way == "open" and got["open"] and got["kind"] == "calendar":
                raise No("calendar")
            hit = choose(got.get("items", []), want, self.home) if got["open"] else None
            typed = False
            if way == "open" and not hit:
                continue
            if way in ("type", "keys") and not hit:
                i = got.get("search") if got["open"] else None
                i = i or self.p.js(f, "(S, i) => S.typeInto(i)", b["id"])
                if not i:
                    continue
                lead = LEAD.split(want)[0].strip()  # "India (भारत) +91" is looked for as "India"
                for text in dict.fromkeys(([lead] if len(lead) > 2 and lead != want else []) + [half, want]):
                    if not self.p.js(f, "(S, i) => S.el(i) === S.active()", i):
                        self.p.focus(f, i)
                    if self.astray(b, i):
                        break
                    self.p.clear()
                    self.p.type(text)
                    typed = asked = wrote = True
                    self.p.nap(120)
                    note = got.get("note") or ""
                    old = [x["text"] for x in got.get("items", [])] if text == want and got["open"] else []
                    got = self.wait(b, first=3000, need=note)
                    for _ in range(25):  # still what fewer letters found: a far-off list answers late
                        if not old or [x["text"] for x in got.get("items", [])] != old or choose(got.get("items", []), want, self.home):
                            break
                        self.p.nap(100)
                        got = self.wait(b, first=3000, need=note)
                    hit = choose(got.get("items", []), want, self.home) if got["open"] else None
                    if not hit and got["open"] and addresses(got.get("items", [])):
                        if not self.code:  # thousands hold the town's name, and which is theirs cannot be told
                            self.shut(self.again(b))
                            self.wipe(b, was)
                            raise No("no-option")
                        return self.by_code(b, i, want)
                    if not hit and text == want and self.p.js(f, "(S, i) => S.enters(i)", i):
                        self.p.key("Enter")
                        self.p.nap(400)
                        self.p.quiet(5000)
                        now = self.facts(self.again(b))
                        if now and now["kept"] != was.get("kept") and self.shows({"value": "", "shown": now["kept"]}, want, was):
                            self.shut(self.again(b))
                            return  # the only match is picked at once
                        got = self.wait(b, first=3000)
                        hit = choose(got.get("items", []), want, self.home) if got["open"] else None
                    if not hit and got["open"] and got.get("scroll"):
                        hit = self.all_options(b, got, want)[1]
                    if hit:
                        break
            if way == "scroll" and not hit:
                if asked and got["open"]:  # what was typed narrows the list
                    i = got.get("search") or self.p.js(f, "(S, i) => S.typeInto(i)", b["id"])
                    if i:
                        self.p.focus(f, i)
                        self.p.clear()
                        got = self.wait(b)
                        if not got["open"]:
                            got = self.open(b)
                if got["open"] and got["kind"] == "options":
                    asked = True
                    hit = self.all_options(b, got, want)[1]
            if not hit:
                continue
            found = True
            if way != "keys" or typed:
                if many and hit["on"]:
                    return
                if way != "keys":
                    if self.slow:
                        self.p.nap(700)
                    for _ in range(3):  # a list can draw its options anew as it moves
                        if self.p.click(f, hit["id"]):
                            break
                        self.p.nap(100)
                        hit = choose(self.popup(b).get("items", []), want, self.home) or hit
                    self.p.nap(90)
                    self.p.quiet(1500)
                    if not many and self.deeper(b, got, hit, was):
                        return self.pick_below(b, want, was)
                    if self.taken(b, want, was, many, wrote):
                        return
                    self.slow = True  # some lists let a press pass that comes right after they open
            # a list that listens to the keyboard only
            got = self.popup(b)
            if got["open"] and got["kind"] == "options" and choose(got.get("items", []), want, self.home):
                i = self.p.js(f, "(S, i) => S.typeInto(i)", b["id"]) or b["id"]
                if not self.p.js(f, "(S, i) => { const a = S.active(), e = S.el(i); return !!a && !!e && (a === e || a.contains(e)); }", i) and not got.get("search"):
                    self.p.focus(f, i)
                for _ in range(min(120, len(got["items"]) + 2)):
                    self.p.key("ArrowDown")
                    self.p.nap(15)
                    now = self.popup(b)
                    on = next((x for x in now.get("items", []) if x["hl"]), None) or (now["items"][0] if len(now.get("items", [])) == 1 else None)
                    if on and choose([on], want, self.home):
                        self.p.key("Enter")
                        self.p.nap(120)
                        if self.taken(b, want, was, many):
                            return
                        break
            self.shut(b)
            now = self.facts(self.again(b)) or {}
            now = [now.get(k) for k in ("value", "shown", "kept", "hidden")]
            same, ended = ended == now, now
        self.shut(self.again(b))
        self.wipe(b, was)
        self.undo(b, was)
        raise No("unknown" if found else "no-option" if asked or b.get("options") else "unknown")

    def by_code(self, b, i, want: str) -> None:
        """A search for whole addresses, each written out to its postal code: the applicant's own is found by theirs. One
        pick fills town, state and code alike. By the town's name it went down thousands of them, box after box, until
        the time was up (2027-01-01)."""
        f, was = b["frame"], self.facts(self.again(b)) or {}
        if not self.p.js(f, "(S, i) => S.el(i) === S.active()", i):
            self.p.focus(f, i)
        self.p.clear()
        self.p.type(self.code)
        mine = []
        end = time.time() + 7
        while time.time() < end:  # a far-off list answers late: until then the old ones stand there
            self.p.nap(120)
            got = self.wait(b, first=1500)
            mine = [x for x in got.get("items", []) if (m := WHOLE_ADDRESS.fullmatch(x["text"])) and m[1] == self.code] if got["open"] else []
            if mine:
                break
        parts = lambda x: [norm(p) for p in re.split(r"[,–-]", x["text"])]
        mine.sort(key=lambda x: norm(want) not in parts(x))  # the first that names what is asked, else the first
        if mine and self.p.click(f, mine[0]["id"]):
            self.p.nap(200)
            self.p.quiet(2500)
            for _ in range(12):
                now = self.facts(self.again(b)) or {}
                held = norm(now.get("value") or " ".join(now.get("shown") or []))
                if held and held != norm(was.get("value") or "") and (held in parts(mine[0]) or held == norm(mine[0]["text"])) and held != self.code or held == self.code == want:
                    self.took = str(now.get("value") or " ".join(now["shown"]))
                    self.shut(self.again(b))
                    return
                self.p.nap(120)
        self.shut(self.again(b))
        self.wipe(b, was)
        raise No("unknown" if mine else "no-option")

    def deeper(self, b, old: dict, hit: dict, was: dict) -> bool:
        """The option was only the name of a group: its own options stand in the list now, and nothing is picked yet."""
        gone = 0
        for turn in range(30):
            got, now = self.popup(b), self.facts(self.again(b)) or {}
            if set(now.get("kept") or []) - set(was.get("kept") or []) or now.get("value") != was.get("value") or now.get("hidden") != was.get("hidden"):
                return False
            if not got["open"] or got["kind"] != "options":  # one list goes before the next one comes
                gone += 1
                if gone > 8 and not self.p.busy and not got.get("busy"):
                    return False
                self.p.nap(100)
                continue
            new, had = {norm(i["text"]) for i in got["items"]}, {norm(i["text"]) for i in old.get("items", [])}
            if turn > 9 and got.get("done") and new == had and not self.p.busy and not got.get("busy"):
                return False  # it waits for its own button to be pressed: nothing more comes by itself
            if new and new != had and not (new - {norm(hit["text"])}) & had and not any(i["on"] and norm(i["text"]) == norm(hit["text"]) for i in got["items"]):  # it is marked itself: that was the pick. Any other mark is from before, or only where the keyboard stands
                got = self.wait(b)
                self.below = [i["text"] for i in self.all_options(b, got)[0]]
                return bool(self.below)
            self.p.nap(100)
        return False

    def tree(self, b, group: str, was: dict) -> dict[str, str | None]:
        """What all the groups of a list hold: each option with the group it is in (None: it stands in the list itself).
        A row built like the group that was opened is a group too. Empty when it could not be read whole."""
        self.shut(self.again(b))
        got = self.open(self.again(b))
        rows = self.all_options(b, got)[0] if got["open"] else []
        shape = next((i["shape"] for i in rows if norm(i["text"]) == norm(group)), None)
        if shape is None:
            return {}
        out: dict[str, str | None] = {i["text"]: None for i in rows if i["shape"] != shape}
        for name in [i["text"] for i in rows if i["shape"] == shape][:20]:
            if not self.into(b, name, was) and (self.shows(self.facts(self.again(b)) or {"value": "", "shown": []}, name, {}) or not self.into(b, name, was)):  # a slow one is opened once more
                self.shut(self.again(b))
                now = self.facts(self.again(b)) or {}
                if self.shows({"value": now.get("value", ""), "shown": now.get("kept", [])}, name, {}):
                    out[name], was = None, now  # no group after all: picked by this, until the answer takes its place
                    continue
                self.undo(b, was)
                return {}
            for x in self.below:
                out.setdefault(x, name)
        self.shut(self.again(b))
        return out

    def into(self, b, group: str, was: dict) -> bool:
        """That group of the list, opened."""
        self.shut(self.again(b))
        got = self.open(self.again(b))
        hit = self.all_options(b, got, group)[1] if got["open"] else None
        return bool(hit) and self.p.click(b["frame"], hit["id"]) and self.deeper(b, got, hit, was)

    def add_like(self, b, word: str, same) -> str | None:
        """Search a list for a word and add the option that is the same thing (``same(option, word)``); what was added."""
        b = self.again(b)
        f, was = b["frame"], self.facts(b) or {}
        i = self.p.js(f, "(S, i) => S.typeInto(i)", b["id"])
        if not i:
            return None
        got = self.open(b)
        i, note = got.get("search") or i, got.get("note") or ""
        self.p.focus(f, i)
        if self.astray(b, i):
            return None
        self.p.clear()
        self.p.type(word)
        if self.p.js(f, "(S, i) => S.enters(i)", i):
            self.p.key("Enter")
        old, new = was.get("kept") or [], []
        for _ in range(12):
            self.p.nap(300)
            now = self.facts(self.again(b)) or {}
            new = [x for x in now.get("kept") or [] if x not in old]
            got = self.popup(self.again(b))
            hit = next((x for x in got.get("items", []) if same(x["text"], word)), None) if got["open"] else None
            if new or hit:
                break
        if not new and hit and not hit["on"] and self.p.click(f, hit["id"]):
            for _ in range(12):
                self.p.nap(150)
                now = self.facts(self.again(b)) or {}
                new = [x for x in now.get("kept") or [] if x not in old]
                if new:
                    break
        self.wipe(b, was)
        self.shut(self.again(b))
        if new and not any(same(x, word) for x in new):
            raise No("unknown")  # the site added something else by itself
        return next((x for x in new if same(x, word)), None)

    def pick_below(self, b, want: str, was: dict) -> None:
        """In the group that is open: the option of the same name, or the only one there is; else it has to be asked."""
        name = want if any(norm(x) == norm(want) for x in self.below) else self.below[0] if len(self.below) == 1 else None
        if name is None:
            raise No("deeper")
        if norm(name) in [norm(x) for x in was.get("kept") or []]:  # in the box from before: pressed again it might go
            self.shut(self.again(b))
            return
        pressed = False
        for go in range(3):
            got = self.popup(b)
            if not got["open"]:
                if pressed and self.taken(b, name, was, False):  # the list went with the click: the pick may show a while later
                    return
                break
            _, hit = self.all_options(b, got, name)
            self.p.nap(150 + 350 * go)  # a long list draws its options anew where it was scrolled to
            hit = choose(self.popup(b).get("items", []), name, self.home) or hit
            if hit and self.p.click(b["frame"], hit["id"]):
                pressed = True
                self.p.nap(90)
                self.p.quiet(1500)
                if self.held_now(b, name) or go == 2:
                    if self.taken(b, name, was, False, False):
                        return
        self.shut(self.again(b))
        self.undo(b, was)
        raise No("unknown")

    def held_now(self, b, name: str) -> bool:
        for _ in range(8):
            now = self.facts(self.again(b))
            if now and self.shows({"value": now["value"], "shown": now["kept"]}, name, {}):
                return True
            self.p.nap(100)
        return False

    def undo(self, b, was: dict) -> None:
        """A pick that went wrong leaves nothing behind: what stood there before is picked again."""
        now, old = self.facts(self.again(b)), was.get("kept") or []
        if not now or self.undoing or len(old) != 1 or now["value"] or not now["kept"] or now["kept"] == old:
            return
        self.undoing = True
        try:
            self.pick(b, old[0], was=now)
        except No:
            pass
        finally:
            self.undoing = False

    def typed_into(self, b) -> bool:
        """A list with a line to search it by."""
        return bool(self.p.js(b["frame"], "(S, i) => S.typeInto(i)", b["id"]) or self.popup(b).get("search"))

    def wipe(self, b, was: dict) -> None:
        """Words typed to search and never picked are taken out again."""
        now = self.facts(self.again(b))
        i = self.p.js(b["frame"], "(S, i) => S.typeInto(i)", b["id"])
        if now and i and now["value"] and now["value"] != was.get("value"):
            self.p.focus(b["frame"], i)
            self.p.clear()
            self.p.key("Tab")
            self.p.nap(100)

    def taken(self, b, want: str, was: dict, many: bool, typed: bool = True) -> bool:
        """After the pick: Done where the list has one, the list shut, the box left; does it hold the answer?"""
        f, got = b["frame"], self.popup(self.again(b))
        if many:
            if got["open"]:
                hit = choose(got.get("items", []), want, self.home)
                if hit and hit["on"]:
                    return True
            now = self.facts(b)
            return bool(now) and self.shows(now, want, was)
        if got["open"] and got.get("done"):
            self.p.click(f, got["done"])
            self.p.nap(120)
        for _ in range(10):  # the page takes the pick in first: some lose it when the box is left sooner
            now = self.facts(self.again(b))
            if not now or self.shows(now, want, was) or not typed and (now["value"], now["shown"]) != (was.get("value", ""), was.get("shown", [])):
                break
            self.p.nap(120)
        self.shut(self.again(b))
        now = self.facts(self.again(b))
        if now and now["focus"]:
            self.p.key("Tab")
        self.p.nap(200)
        now = self.facts(self.again(b))
        for _ in range(12):  # some show the pick only a while after it was made
            if now and (now["value"], now["shown"]) != (was.get("value", ""), was.get("shown", [])):
                break
            self.p.nap(120)
            now = self.facts(self.again(b))
        if not now:  # an error shown here may be about its neighbour: a code beside a number still missing
            return False
        if self.shows(now, want, was) and not self.shows({"value": was.get("value", ""), "shown": was.get("shown", [])}, want, was):
            return True  # it did not say so before the pick, and does now
        near = lambda x: {"value": x.get("value", ""), "shown": x.get("kept", [])}
        if not typed and self.shows(near(now), want, was) and not self.shows(near(was), want, was):
            return True  # only its help said the same word before
        # it shows a code or a shorter form of what was pressed: the pick is certain when the display changed with it and the list, opened again, marks it
        text, old = norm(" ".join([now["value"], *now["shown"]])), norm(" ".join([was.get("value", ""), *was.get("shown", [])]))
        if not text and b["question"] == "Phone country code" and now.get("look") and now["look"] != was.get("look"):
            self.p.js(b["frame"], f"(S, i) => S.flag(i, {json.dumps(want)})", self.again(b)["id"])
            return True  # a flag and no words: another flag than before the pick
        if text == old == norm(want) and was.get("expanded") and not now.get("expanded") and not now.get("invalid") and now.get("hidden") and now["hidden"] != was.get("hidden"):
            return True  # the whole name was typed, so its looks are the same: the value kept behind it came with the press
        if not text or text == old or typed and norm(want).startswith(text) and len(text) > 2 or re.fullmatch(r"\W*(please )?(select|choose|search).{0,20}", text):
            return False
        got = self.open(b)
        marks = [i for i in got.get("items", []) if i["on"]]
        hit = choose(got.get("items", []), want, self.home)
        self.shut(self.again(b))
        if marks:
            return bool(hit and hit["on"])
        dial = re.search(r"\+\s?(\d+)", want)
        return bool((now["hidden"] != was.get("hidden") or not typed) and len(text) <= 5) or bool(dial and dial[1] in re.findall(r"\d+", text)) or norm(self.short(want)) == text or not typed and norm(LEAD.split(want)[0]) == text

    @staticmethod
    def short(want: str) -> str:
        return re.sub(r"\s*[(\[].*?[)\]]", "", want).strip()

    def many(self, b, wants: list[str]) -> None:
        f, was = b["frame"], self.facts(b) or {}
        for w in wants:
            if norm(w) not in [norm(x) for x in (self.facts(self.again(b)) or {}).get("kept") or []]:  # pressed again it would go, or stand there twice
                self.pick(b, w, many=True)
        got = self.popup(self.again(b))
        if got["open"]:
            extra = [i for i in got["items"] if i["on"] and not any(norm(i["text"]) == norm(w) for w in wants)]
            for i in extra:
                self.p.click(f, i["id"])
                self.p.nap(80)
            got = self.popup(b)
            if got.get("done"):
                self.p.click(f, got["done"])
                self.p.nap(120)
        self.shut(self.again(b))
        self.p.nap(150)
        now = self.facts(self.again(b))
        if now and now["value"] and any(norm(w).startswith(norm(now["value"])) for w in wants) and all(self.shows({**now, "value": ""}, w, was) for w in wants):
            self.p.focus(f, b["id"])  # letters that were typed to find the last one
            self.p.clear()
            self.p.key("Tab")
            self.p.nap(150)
            now = self.facts(self.again(b))
        if now and all(self.shows(now, w, was) for w in wants):
            return
        got = self.open(b)  # it may say only "2 selected"
        on = {norm(i["text"]) for i in got.get("items", []) if i["on"]}
        self.shut(self.again(b))
        if on != {norm(w) for w in wants}:
            raise No("unknown")

    def native(self, b, wants: list[str]) -> None:
        f, end = b["frame"], time.time() + 2.5
        while True:  # its options can hang on the answer before
            opts = b["options"]
            hit = [choose([{"text": o["text"], "at": o["at"]} for o in opts], w, self.home) for w in wants]
            if all(hit) or time.time() > end and not self.p.busy:
                break
            self.p.nap(120)
            b.update(next((x for x in self.p.boxes() if x["key"] == b["key"]), b))
        if not all(hit):
            raise No("no-option")
        self.p.handle(f, b["id"]).select_option(index=[h["at"] for h in hit], timeout=3000)
        self.p.nap(80)
        boxes = self.p.boxes()
        now = next((x for x in boxes if x["frame"] == f and x["id"] == b["id"]), None) or next((x for x in boxes if x["key"] == b["key"]), None)
        if not now or sorted(norm(h["text"]) for h in hit) != sorted(norm(x) for x in now["held"].split("; ")):
            raise No("unknown")

    # -- typing -------------------------------------------------------------------------------------------------------
    def astray(self, b, i) -> bool:
        """Another box of the form has the keys now: nothing is typed."""
        return bool(self.p.js(b["frame"], "(S, i, own) => S.astray(i, own)", i, b["id"]))

    @staticmethod
    def unit_added(held: str, want: str) -> str:
        """The word the page wrote behind a bare number once the box was left ("360000" -> "360000 LPA"), else ""."""
        m = re.fullmatch(r"\W*?([\d.,\s]*\d)\s*([A-Za-z][A-Za-z ./]{0,24})", (held or "").strip())
        bare = lambda s: re.sub(r"[^\d.]", "", s).lstrip("0")
        return m[2].strip() if m and re.fullmatch(r"[\d.,]*\d", want.strip()) and bare(m[1]) == bare(want) else ""

    def same_text(self, b, held: str, want: str) -> bool:
        if unit := self.unit_added(held, want):
            if norm(unit) not in self.units.get(tuple(b["key"]), ()) and norm(unit) not in norm(b["question"]).split():
                return False  # a figure with a unit is another figure: whoever typed it did not say lakhs
            held = held.strip()[:-len(unit)].strip()
        if b["input"] in ("tel", "number") or re.fullmatch(r"[\d\s().+,-]{6,}", want):
            h, w = re.sub(r"[^\d.]", "", held), re.sub(r"[^\d.]", "", want)
            if re.fullmatch(r"[\d,\s]+\.0+", held.strip()) and re.fullmatch(r"\d+", w):
                h = h.split(".")[0]  # written out by the site: 360000 as 360,000.00
            if (b["input"] == "tel" or want.strip().startswith("+")) and len(h) != len(w) and min(len(h), len(w)) >= 7:
                long, short = (held, w) if len(h) > len(w) else (want, h)  # one of them has the country's code in front
                return long.strip().startswith("+") and re.sub(r"\D", "", long).endswith(short) and abs(len(h) - len(w)) <= 3
            return bool(h) and h.lstrip("0") == w.lstrip("0")
        if re.fullmatch(r"\d{4,}", want.strip()) and re.fullmatch(r"\d{1,3}(,\d{2,3})*,\d{3}", held.strip()):
            return held.replace(",", "").strip() == want.strip()  # written out by the site: 13636 as 13,636
        clean = lambda s: re.sub(r"\s+", " ", s.replace("\r", "")).strip()
        if re.fullmatch(r"\d+(\.\d+)?", clean(want)) and re.fullmatch(r"(\d+|\d{1,3}(,\d{2,3})*,\d{3})\.\d+", clean(held)):
            return Decimal(clean(held).replace(",", "")) == Decimal(clean(want))  # written out by the site: 0 as 0.00
        words = lambda t: re.sub(r"[\s,;]+", " ", t).strip()
        if not re.search(r"\d", want) and "," not in held and words(held) == words(want):
            return True  # a box that takes no commas: the words are all there, in their order
        return clean(held) == clean(want)

    def text(self, b, want: str) -> None:
        f = b["frame"]
        if b.get("max") and len(want) > b["max"]:
            raise No("no-option")  # it would be cut
        self.told = ""
        first, said, day, shape = self.facts(self.again(b)) or {}, want, as_date(want), ""
        for go in range(3):
            b = self.again(b)
            self.p.js(f, "S => S.mark()")
            i = self.p.js(f, "(S, i) => S.typeInto(i)", b["id"]) or b["id"]
            self.p.click(f, i) or self.p.focus(f, i)
            self.p.nap(110)
            b = self.again(b)  # some draw themselves anew when they are entered
            i = self.p.js(f, "(S, i) => S.typeInto(i)", b["id"]) or b["id"]
            if not self.p.js(f, "(S, i) => S.el(i) === S.active()", i):
                self.p.focus(f, i)
                self.p.nap(60)
                if not self.p.js(f, "(S, i) => S.el(i) === S.active() || !!S.el(i) && S.el(i).contains(S.active())", i):  # it takes no keys: they would go into whatever does
                    continue
            before = [x["text"] for x in self.popup(b).get("items") or []]  # what came up on entering, before a word was typed
            self.p.clear()
            self.p.type(said, slow=go > 0)
            self.p.nap(60)
            b = self.again(b)
            got = self.popup(b)
            if not b["long"] and b["input"] not in ("email", "tel", "number", "password", "url"):
                got = self.wait(b, first=2800 if self.p.js(f, "(S, i) => S.lure(i)", b["id"]) else 1000)  # suggestions come a moment after the last key; some ask only when the typing has stopped
                if (got["open"] or got.get("note")) and len(got.get("items") or []) < 4 and not choose(got.get("items") or [], want, self.home) and self.clear_way():
                    continue  # no list: a notice that came up meanwhile
                if (got["open"] and got["kind"] == "options" or got.get("note")) and not self.only_words(b, got, want, before):  # it is a list after all
                    b["kind"] = "list"
                    self.listed.add(tuple(b["key"]))
                    self.p.clear()  # so that what stands there afterwards comes from the pick
                    self.p.nap(80)
                    self.shut(b)
                    self.pick(b, want, was=first)
                    return
            self.p.key("Tab")
            self.p.nap(130)
            now = self.facts(self.again(b))
            if now and self.unit_added(now["value"], want) and not self.same_text(b, now["value"], want):
                self.extra = now["value"]
                raise No("added")
            if now and now["invalid"] and now["said"]:
                self.told = now["said"]  # some take it back as soon as the box is empty again
            if now and day and now["invalid"] and not shape and (o := self.order(now["said"])) and "y" in o and (o == "my" or o == "ym" or day[2]):
                shape = o  # only now it says how: "Please enter a valid date in the format of mm/yyyy" (2027-01-01)
                said = self.written(now["said"], *day[:2], day[2] if "d" in o else None)
                self.shut(self.again(b))
                continue
            if now and shape and not now["invalid"] and self.is_day(now["value"], *day[:2], day[2] if "d" in shape else None, shape):
                return
            if now and self.same_text(b, now["value"], want):
                for _ in range(12):  # marked wrong until the site has looked at it, which can take a moment
                    if not now["invalid"]:
                        return
                    self.p.nap(200)
                    now = self.facts(self.again(b)) or now
                if now["invalid"] or not self.same_text(b, now["value"], want):
                    raise No("refused")
                return
            if now and (own := re.fullmatch(r"\+(\d{1,3})[\s-]([\d\s-]{6,})", want)) and re.sub(r"\D", "", now["value"]).startswith(own[1]):
                said = re.sub(r"\D", "", own[2])  # the box has the country's code in front already
            self.shut(self.again(b))
        now = self.facts(self.again(b)) or {}
        self.told = self.told or (now.get("said") or "" if now.get("invalid") else "")
        self.p.focus(f, b["id"])
        raise No("unknown")

    # -- ticks, round buttons, buttons ------------------------------------------------------------------------------------
    def mine(self, b) -> dict | None:
        return next((x for x in self.p.boxes() if x["key"] == b["key"]), None)

    def tick(self, b, want: bool) -> None:
        linked = want and re.search(r"\b(click|open|review|read|visit)\w*\b.{0,30}\blinks?\b", b["question"], re.I)
        if linked:
            self.read_first(b)
        for _ in range(3):
            now = self.mine(b)
            if now and bool(now["held"]) == want:
                if linked:  # it can be taken back a moment later
                    self.p.nap(700)
                    if not (self.mine(b) or {}).get("held"):
                        continue
                return
            if now:
                self.p.click(now["frame"], now["face"])
            self.p.nap(120)
            for _ in range(8 if linked else 0):  # drawn by the page a little later: a second press would take it back
                if bool((self.mine(b) or {}).get("held")) == want:
                    break
                self.p.nap(120)
        raise No("unknown")

    def read_first(self, b) -> None:
        """"I clicked the links above": the tick is taken back unless they were. Each is opened in a tab of its own, which is closed."""
        page = self.p.page
        for i in self.p.js(b["frame"], "(S, i) => S.papers(i)", b["id"]):
            there = list(page.context.pages)
            own = self.p.js(b["frame"], "(S, i) => S.el(i).target === '_blank'", i)  # opens in a tab of its own as it is
            if not own:
                page.keyboard.down("Control")
            try:
                self.p.click(b["frame"], i)
            finally:
                if not own:
                    page.keyboard.up("Control")
            self.p.nap(700)
            for tab in [x for x in page.context.pages if x not in there]:
                tab.close()
        page.bring_to_front()

    def choice(self, b, wants: list[str]) -> None:
        have = {norm(o["text"]) for o in b["options"]}
        if not all(norm(w) in have for w in wants):
            raise No("no-option")
        want = {norm(w) for w in wants}
        lit = lambda x: self.p.js(b["frame"], "(S, l) => l.map(i => { const e = S.el(i); if (!e) return ''; const s = getComputedStyle(e); return [e.className, s.backgroundColor, s.borderColor, s.color, s.fontWeight, e.getAttribute('aria-pressed'), e.getAttribute('aria-checked'), e.getAttribute('aria-selected')].join('|'); })", [o["id"] for o in x["options"]])
        for _ in range(3):
            now = self.mine(b)
            if not now:
                raise No("unknown")
            on = {norm(o["text"]) for o in now["options"] if o["on"]} or ({norm(now["held"])} if now["held"] and now["kind"] == "choice" else set())
            if on == want:
                return
            wrong = [o for o in now["options"] if (norm(o["text"]) in want) != (norm(o["text"]) in on) and (now["kind"] == "checks" or norm(o["text"]) in want)]
            was = lit(now)
            for o in wrong:
                self.p.click(now["frame"], o["face"])
                self.p.nap(70)
            self.p.nap(80)
            after = self.mine(b)
            if after and now["how"] == "press" and now["kind"] == "choice" and not any(o["on"] for o in after["options"]):
                new = lit(after)  # the pressed one changed its looks and now differs from the others
                k = next(i for i, o in enumerate(after["options"]) if norm(o["text"]) in want)
                self.p.page.mouse.move(2, 2)
                if new[k] != was[k] and new.count(new[k]) == 1:
                    return
        raise No("unknown")

    # -- dates ----------------------------------------------------------------------------------------------------------------
    @staticmethod
    def order(text: str) -> str:
        """Which of day, month and year comes first, by the box's own words: "dmy", "mdy", "ymd", or ""."""
        m = re.search(r"\b(d{1,2}|m{1,4}|y{2,4})\s*[/.\-– ]\s*(d{1,2}|m{1,4}|y{2,4})(?:\s*[/.\-– ]\s*(d{1,2}|m{1,4}|y{2,4}))?\b", text or "", re.I)
        return "".join(g[0].lower() for g in m.groups() if g) if m else ""

    @staticmethod
    def written(fmt: str, y: int, m: int, d: int | None) -> str:
        def one(t: re.Match) -> str:
            t = t[0]
            k, n = t[0].lower(), len(t)
            if k == "y":
                return str(y) if n > 2 else f"{y % 100:02d}"
            if k == "d":
                return f"{d or 1:02d}" if n > 1 else str(d or 1)
            return MONTHS[m - 1].capitalize() if n > 3 else MONTHS[m - 1][:3].capitalize() if n == 3 else f"{m:02d}" if n > 1 else str(m)
        return re.sub(r"d+|m+|y+", one, (re.search(r"\b(?:d{1,4}|m{1,4}|y{2,4})(?:\s*[/.\-– ]\s*(?:d{1,4}|m{1,4}|y{2,4})){1,2}\b", fmt, re.I) or re.search(r"[dmyDMY]{1,4}(?:\s*[/.\-– ]\s*[dmyDMY]{1,4}){1,2}", fmt))[0], flags=re.I)

    def is_day(self, text: str, y: int, m: int, d: int | None, order: str = "") -> bool:
        """The page's words mean this day and no other."""
        t = norm(re.sub(r"[\u2066-\u2069\u200e\u200f]", "", text))
        name = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", t)
        n = [int(x) for x in re.findall(r"\d+", t)]
        if y not in n and y % 100 not in n:
            return False
        if name:
            return name[1] == MONTHS[m - 1][:3] and (d is None or d in n)
        if d is None:
            return m in n
        if m not in n or d not in n or len(n) < 3:
            return False
        if m == d or max(m, d) > 12:
            return True
        where = {"y": n.index(y) if y in n else 2}
        rest = [x for i, x in enumerate(n[:3]) if i != where["y"]]
        if where["y"] == 0:
            return rest == [m, d]
        order = order.replace("y", "")
        return order in ("dm", "md") and rest == ([d, m] if order == "dm" else [m, d])

    def date(self, b, want: str) -> None:
        y, m, d = as_date(want) or (0, 0, None)
        if not y:
            raise No("unknown")
        f = b["frame"]
        if b["how"] == "native":
            v = {"date": f"{y}-{m:02d}-{d or 1:02d}", "month": f"{y}-{m:02d}"}.get(b["input"])
            if not v:
                raise No("unknown")
            self.p.handle(f, b["id"]).fill(v)
            self.p.key("Tab")
            self.p.nap(80)
            if (self.facts(self.again(b)) or {}).get("value") != v:
                raise No("unknown")
            return
        if b["how"] == "parts":
            self.pieces(b, y, m, d)
            return
        fmt = b.get("format") or ""
        order = self.order(fmt)
        if b.get("typable") and order and (d is None or "d" in order or "m" in order):
            text = self.written(fmt, y, m, d if "d" in order else None)  # a box for the month alone takes no day
            for go in range(2):
                self.p.js(f, "S => S.mark()")
                self.p.click(f, b["id"])
                self.p.nap(140)
                self.p.key("Control+A")
                if go:  # a box that types by pieces starts at its first
                    self.p.key("ArrowLeft")
                    self.p.page.keyboard.type(re.sub(r"\W", "", text), delay=30)
                else:
                    self.p.page.keyboard.type(text, delay=20)
                self.p.nap(80)
                if self.popup(b)["open"]:
                    self.p.key("Enter") if go else None
                    self.shut(b)
                else:
                    self.p.key("Tab")
                self.p.nap(200)
                now = self.facts(self.again(b))
                if now and self.is_day(now["value"], y, m, d if "d" in order else None, order) and not now["invalid"]:
                    return
        got = self.open(b)
        if not got["open"] and not order and b.get("typable") and b["how"] == "line":
            # a plain line without a calendar or a pattern: the month in words can be read one way only
            self.text(b, f"{d or ''} {MONTHS[m - 1].capitalize()} {y}".strip())
            return
        if not got["open"] or got["kind"] != "calendar":
            self.shut(self.again(b))
            raise No("unknown")
        if d is None:
            self.shut(b)
            raise No("unknown")
        self.calendar(b, y, m, d)
        self.shut(self.again(b))
        self.p.nap(150)
        now = self.facts(self.again(b))
        text = " ".join([now["value"], *now["shown"]]) if now else ""
        # the day itself was pressed under its own month: the text only has to fit it, in either order
        month = re.findall(r"\d+", text) == [str(y)] and self.is_day(text, y, m, None) or [int(x) for x in re.findall(r"\d+", text)] in ([m, y], [y, m])  # a box that keeps the month only
        if not now or now["invalid"] or not month and not any(self.is_day(text, y, m, d, o) for o in ([order] if order else ["dm", "md"])):
            raise No("unknown")

    def leap(self, b, y: int, m: int) -> None:
        """A far-off year by the heading of the calendar, as a person does. Comes to nothing where there is no such way."""
        f, look = b["frame"], lambda: self.p.js(f, "S => S.years()") or {"years": [], "months": [], "head": None, "prev": None, "next": None}
        for _ in range(2):  # the heading may show the months first, then the years
            c = look()
            if c["years"] or self.months_stand(f) or not c["head"] or not self.p.click(f, c["head"]):
                break
            self.p.nap(350)
        for _ in range(80):  # the twelve months under one year, often over the days, and no list of years: on by a year each time
            c = look()
            if c["years"] or len(c["months"]) < 12 or not c.get("of"):
                break
            if c["of"] == y:
                hit = next((x for x in c["months"] if x["m"] == m), None)
                if hit:
                    self.p.click(f, hit["id"])
                    self.p.nap(350)
                return
            go = c["prev"] if y < c["of"] else c["next"]
            if not go or not self.p.click(f, go):
                return
            for _ in range(15):
                self.p.nap(40)
                if look().get("of") != c["of"]:
                    break
            else:
                return
        for _ in range(12):
            c = look()
            hit = next((x for x in c["years"] if x["y"] == y), None)
            if hit:
                self.p.click(f, hit["id"])
                self.p.nap(350)
                hit = next((x for x in look()["months"] if x["m"] == m), None)
                if hit:
                    self.p.click(f, hit["id"])
                    self.p.nap(350)
                return
            go = c["prev"] if c["years"] and y < c["years"][0]["y"] else c["next"]
            if not c["years"] or not go or not self.p.click(f, go):
                return
            self.p.nap(300)

    def months_stand(self, f) -> dict | None:
        """A calendar with all twelve months over its days and arrows from year to year. Which month it is on its words do
        not say: the first of them was taken for it, and it went to and fro between two years (2027-01-01)."""
        c = self.p.js(f, "S => S.years()")
        return c if c and len(c["months"]) == 12 and not c["years"] and c["of"] and c["prev"] and c["next"] and (self.p.js(f, "S => S.calendar()") or {}).get("days") else None

    def press_day(self, b, c: dict, d: int) -> None:
        day = [x for x in c["days"] if x["d"] == d and not x["off"]]
        if len(day) != 1:
            raise No("no-option")
        self.p.click(b["frame"], day[0]["id"])
        self.p.nap(150)
        got = self.popup(b)
        if got["open"] and got.get("done"):
            self.p.click(b["frame"], got["done"])
            self.p.nap(100)

    def calendar(self, b, y: int, m: int, d: int) -> None:
        f = b["frame"]
        if self.months_stand(f):
            self.leap(b, y, m)
            if not self.popup(b)["open"]:
                return  # the month was the whole answer: it stands in the box and the calendar went away; date() reads it
            if (now := self.months_stand(f)) and now["of"] == y:
                return self.press_day(b, self.p.js(f, "S => S.calendar()"), d)
        c = self.p.js(f, "S => S.calendar()")
        if c and c["y"] and abs(y - c["y"]) > 1 and not c["year"] and not c["nextYear"] and not c.get("yearBox"):
            self.leap(b, y, m)
            if not self.p.js(f, "S => S.calendar()"):  # stuck among years or months: from the start, month by month
                self.shut(self.again(b))
                self.open(b)
        typed = False
        for _ in range(420):
            c = self.p.js(f, "S => S.calendar()")
            if not c or not c["y"] or not c["m"]:
                raise No("unknown")
            gap = (y - c["y"]) * 12 + m - c["m"]
            if not gap:
                self.press_day(b, c, d)
                return
            if c["year"] and y != c["y"] and y in c["year"]["at"]:
                self.p.handle(f, c["year"]["id"]).select_option(index=c["year"]["at"].index(y))
            elif c.get("yearBox") and y != c["y"] and not typed:
                typed = True  # once: some let nobody go past a certain year
                self.p.click(f, c["yearBox"])
                self.p.clear()
                self.p.page.keyboard.type(str(y), delay=30)
            elif c["month"] and y == c["y"] and m in c["month"]["at"]:
                self.p.handle(f, c["month"]["id"]).select_option(index=c["month"]["at"].index(m))
            else:
                go = (c["nextYear"] if gap > 0 else c["prevYear"]) if abs(gap) >= 12 else None
                go = go or (c["next"] if gap > 0 else c["prev"])
                if not go or not self.p.click(f, go):
                    raise No("unknown")
            for _ in range(12):
                self.p.nap(20)
                n = self.p.js(f, "S => S.calendar()")
                if n and (n["y"], n["m"]) != (c["y"], c["m"]):
                    break
            else:
                raise No("unknown")
        raise No("unknown")

    def pieces(self, b, y: int, m: int, d: int | None) -> None:
        f, say = b["frame"], {"year": [str(y)], "month": [MONTHS[m - 1], MONTHS[m - 1][:3], f"{m:02d}", str(m)], "day": [f"{d:02d}", str(d)] if d else []}
        # the days can depend on the month, and on the year
        for k, piece in sorted(b["parts"].items(), key=lambda x: (x[1]["type"] == "combo" and x[0] == "day")):
            if not say[k]:
                raise No("unknown")
            if piece["type"] == "select":
                e = self.p.handle(f, piece["id"])
                opts = e.evaluate("e => [...e.options].map(o => o.text.trim().toLowerCase())")
                at = next((opts.index(x) for x in say[k] if x in opts), None)
                if at is None:
                    raise No("no-option")
                e.select_option(index=at)
            elif piece["type"] == "combo":
                self.piece_of_list(b, piece, say[k])
            elif piece["type"] == "drawn":
                self.pick({**b, "id": piece["id"], "face": piece["id"], "how": "drawn", "kind": "list", "key": b["key"]}, say[k][0].capitalize())
            else:
                self.p.click(f, piece.get("face") or piece["id"])
                self.p.nap(60)
                if not self.p.js(f, "(S, i) => S.el(i) === S.active()", piece["id"]):
                    self.p.focus(f, piece["id"])
                self.p.page.keyboard.type({"year": str(y), "month": f"{m:02d}", "day": f"{d or 1:02d}"}[k], delay=30)
            self.p.nap(60)
        self.p.key("Tab")
        self.p.nap(120)
        for k, piece in b["parts"].items():
            got = self.p.js(f, "(S, i) => { const e = S.el(i); return e ? (e.localName === 'select' ? e.selectedOptions[0].text : e.value !== undefined && e.localName === 'input' ? e.value : (e.getAttribute('aria-valuetext') || '') + ' | ' + e.innerText + ' | ' + (e.getAttribute('aria-valuenow') || '')) : ''; }", piece["id"])
            if not any(norm(x).lstrip("0") in [norm(t).lstrip("0") for t in [got, *re.split(r"\s*\|\s*|\s+[-–]\s+", got)]] for x in say[k]):
                raise No("unknown")

    def only_words(self, b, got: dict, want: str, before: list[str]) -> bool:
        """What came up beside a plain line explains it, and offers nothing: a sentence or two,
        there before a word was typed and the same after it. A list answers to what is typed."""
        items = got.get("items") or []
        if got.get("note") or not 0 < len(items) < 3 or [x["text"] for x in items] != before or any(len(x["text"].split()) < 4 and len(items) > 1 or norm(want)[:3] in norm(x["text"]) for x in items):
            return False
        return self.p.js(b["frame"], """(S, a) => { const e = S.el(a[0]); return !!e && e.getAttribute('role') !== 'combobox' && !['aria-haspopup', 'aria-controls', 'aria-owns', 'list'].some(k => e.hasAttribute(k))
            && a[1].every(i => { const r = S.el(i); return !!r && !r.closest('[role=option],[role=listbox],[role=menuitem]') && !r.querySelector('[role=option],a,button') && getComputedStyle(r).cursor !== 'pointer'; }); }""", [b["id"], [x["id"] for x in items]])

    def piece_of_list(self, b, piece: dict, says: list[str]) -> None:
        """One part of a date that is a list with a line to type in."""
        f, box = b["frame"], {**b, "id": piece["id"], "face": piece["face"], "how": "line", "kind": "list"}
        for typed in (False, True):
            self.p.js(f, "S => S.mark()")
            self.p.click(f, piece["face"]) or self.p.focus(f, piece["id"])
            if typed:
                self.p.focus(f, piece["id"])
                if self.astray(b, piece["id"]):
                    break
                self.p.clear()
                self.p.type(says[0][:3] if says[0].isalpha() else says[-1])
            got = self.wait(box, first=2500)
            if not got["open"]:
                self.p.key("ArrowDown")
                got = self.wait(box, first=1500)
            same = lambda x: any(norm(x["text"]).lstrip("0") == norm(s).lstrip("0") for s in says)
            hit = next((x for x in got.get("items", []) if same(x)), None)
            if not hit and got["open"] and got.get("scroll"):
                hit = next((x for s in says if (x := self.all_options(box, got, s.capitalize())[1])), None)
            if hit and self.p.click(f, hit["id"]):
                self.p.nap(200)
                self.p.quiet(2500)
                return
            self.p.key("Escape")
            self.p.nap(80)
        raise No("no-option")

    # -- files -------------------------------------------------------------------------------------------------------------------
    def file(self, b, path: str) -> None:
        from pathlib import Path
        f = b["frame"]
        self.p.js(f, "S => S.mark()")
        if b.get("how") == "opens":
            if (b.get("held") or "") == Path(path).name:
                return  # it is in already: a second one would go somewhere else
            if b.get("shy"):
                raise No("unknown")  # another file stands there, and the only button takes it away
            before = {x["key"]: x["held"] for x in self.p.boxes() if x["kind"] == "file"}
            none = self.p.js(f, "S => S.noResume()")
            self.bring(b, path)
            self.landed(b, path, before, none)
            return
        else:
            if self.p.js(f, "(S, a) => S.hasFile(a[0], a[1])", [b["id"], Path(path).name]):
                return  # from a draft: a second time it would be sent twice
            self.p.handle(f, b["id"]).set_input_files(path)
            self.p.nap(150)
            if (go := self.p.js(f, "(S, i) => S.sends(i)", b["id"])) and not self.p.js(f, "(S, n) => S.listed(n)", Path(path).name):
                self.press_beside(f, go)
                self.p.quiet(15000)
                end = time.time() + 20
                while time.time() < end:  # the page may be a new one by now
                    try:
                        if self.p.js(f, "(S, n) => S.listed(n)", Path(path).name):
                            return
                    except Exception:  # noqa: BLE001 - between two pages
                        pass
                    self.p.nap(300)
                raise No("unknown")
        self.p.nap(150)
        self.p.quiet(15000)
        for _ in range(8):  # some ask for a yes to the privacy notice first, in a window over the form
            if yes := self.p.js(f, "S => S.consent()"):
                for x in yes["off"]:
                    self.p.click(f, x)
                    self.p.nap(150)
                if any(self.p.handle(f, x).is_checked() for x in yes["off"]):
                    raise No("unknown")  # it would sign up for something nobody asked for
                self.p.click(f, yes["yes"])
                self.p.nap(300)
                self.p.quiet(15000)
                break
            self.p.nap(150)
        name, stem = Path(path).name, Path(path).stem[:14]  # a long name is shown cut short
        veiled = time.time() + 3
        end, late = time.time() + 20, time.time() + 40  # some name the file only once it has arrived, and show nothing till then
        while time.time() < end:
            if time.time() < late and self.p.js(f, "S => S.loads()"):  # it shows that it is still sending; what it says comes after
                end = max(end, time.time() + 2)
            now = self.facts(b) or {}
            if name in (now.get("files") or []) and self.p.js(f, "(S, i) => S.plainFile(i)", b["id"]) or self.p.js(f, "(S, n) => S.says(n)", stem if len(stem) > 9 else name) or self.p.js(f, "(S, n) => S.shows(n)", name):
                return
            if veiled and time.time() > veiled and name in (now.get("files") or []):
                veiled = 0
                if go := self.p.js(f, "(S, i) => S.unveil(i)", b["id"]):
                    self.press_beside(f, go)
                    continue
            self.p.nap(300)
        if no := self.p.js(f, "S => S.cancel()"):  # what came up lies over the rest of the form
            self.p.click(f, no)
            self.p.nap(300)
        raise No("unknown")

    def press_beside(self, f, i) -> None:
        """The page's own button beside a file box. If it asks for a file instead, it gets no second one."""
        ours = lambda x: None  # noqa: E731
        self.p.page.on("filechooser", ours)
        try:
            self.p.click(f, i)
            self.p.nap(500)
        finally:
            self.p.page.remove_listener("filechooser", ours)

    def landed(self, b, path: str, before: dict, none: bool = False) -> None:
        """The file shows in the part of the page that asked for it, and in no other."""
        from pathlib import Path
        name, end = Path(path).name, time.time() + 40
        while time.time() < end:
            self.p.nap(300)
            if none and self.p.js(b["frame"], "(S, n) => S.listed(n) && !S.noResume()", name):
                return  # the page said that there was none, and names it now
            now = {x["key"]: x for x in self.p.boxes() if x["kind"] == "file"}
            if any(k != b["key"] and x["held"] and x["held"] != before.get(k) for k, x in now.items()):
                raise No("unknown")  # it went into another box
            held = (now.get(b["key"]) or {}).get("held") or ""
            if held and (held == name or len(held) > 12 and name.startswith(held[:12])):
                return
        raise No("unknown")

    def bring(self, b, path: str) -> None:
        """A button that brings the file box: the browser's own window for a file, a file box that was not there before,
        or first a choice of where the file is (this device)."""
        page, came = self.p.page, []
        for x in page.frames:
            self.p.js(x, "S => S.files0()")
        device = re.compile(r"^\W*((from|upload from|choose from|use|browse) )?(my |your |this |local )?(device|computer|file|files)\W*$|^\W*(browse|choose|select)( (a|your))? files?\W*$", re.I)
        here = lambda x: came.append(x)  # noqa: E731 - the browser library takes no built-in
        page.on("filechooser", here)
        try:
            if not self.p.click(b["frame"], b["id"]):
                raise No("covered")
            end, asked = time.time() + 10, False
            while time.time() < end:
                self.p.nap(200)
                if came:
                    came[0].set_files(path)
                    return
                for x in page.frames:
                    if i := self.p.js(x, "S => S.file1()"):
                        self.p.handle(x, i).set_input_files(path)
                        return
                go = [] if asked else [x for x in self.p.gather("buttons") if device.match(x["text"] or x["label"]) and x["id"] != b["id"]]
                if go:
                    asked = True
                    self.p.click(go[0]["frame"], go[0]["id"])
        finally:
            page.remove_listener("filechooser", here)
        raise No("unknown")

    # -- the one way in -------------------------------------------------------------------------------------------------------------
    def holds(self, b, want) -> bool:
        """The answer stands there already."""
        w = [str(x) for x in want] if isinstance(want, list) else [str(want)]
        if b["kind"] == "tick":
            return False
        if b["kind"] == "date" or as_date(want):
            v = as_date(want)
            return bool(v and b["held"]) and self.is_day(b["held"], *v, self.order(b.get("format") or ""))
        if b["kind"] == "text":
            return self.same_text(b, b["held"], w[0]) if b["held"] else False
        dial = re.search(r"\+?\s?(\d{1,4})\)?$", w[0])
        if dial and b["question"] == "Phone country code":
            return dial[1] in re.findall(r"\d+", b["held"])
        return bool(b["held"]) and sorted(norm(x) for x in b["held"].split("; ")) == sorted(norm(x) for x in w)

    def stands(self, b, want) -> bool:
        """A list that shows its pick beside an empty box: the answer is there already, nothing to do."""
        if not (b["kind"] in ("list", "many") and b["how"] != "native" or tuple(b["key"]) in self.listed) or b["kind"] == "date" or as_date(want):
            return False
        now = self.facts(self.again(b))
        if now and not b["held"] and isinstance(want, str) and norm(now["value"]) == norm(want) and b["how"] == "drawn":
            return True  # the site put it there itself, a while after the page was read
        if now:
            now["shown"] = now["kept"]  # words above or under the box are its help, no pick
        return bool(now) and not now["value"] and all(self.shows(now, str(w), now) for w in (want if isinstance(want, list) else [want])) and (not isinstance(want, list) or len([y for x in now["shown"] for y in ([x] if x in want else re.split(r"[,;|•]", x)) if y.strip()]) == len(want))

    def put(self, b, want) -> str:
        k = b["kind"]
        try:
            if k == "file":
                self.file(b, str(want))
            elif self.holds(b, want) and not (k == "text" and b["invalid"]) or self.stands(b, want):
                pass
            elif k == "tick":
                self.tick(b, want if isinstance(want, bool) else norm(want) not in ("no", "false", "off"))
            elif k in ("choice", "checks"):
                self.choice(b, [str(w) for w in want] if isinstance(want, list) else [str(want)])
            elif b["how"] == "native" and k in ("list", "many"):
                self.native(b, [str(w) for w in want] if isinstance(want, list) else [str(want)])
            elif k == "date" or as_date(want) and k in ("text", "list"):
                self.date(b, str(want))
            elif isinstance(want, list):
                self.many(b, [str(w) for w in want])
            elif k == "list" or b.get("readonly"):
                self.pick(b, str(want))
            else:
                bare = re.match(r"\+\d{1,3}[\s-]+(\d.*)$", str(want))
                try:
                    self.text(b, str(want))
                except No as x:
                    if not (bare and str(x) in ("refused", "no-option", "unknown")):
                        raise
                    self.text(self.again(b), re.sub(r"\D", "", bare[1]))  # it wants the number without the country's code
            return ""
        except No as x:
            return str(x)
