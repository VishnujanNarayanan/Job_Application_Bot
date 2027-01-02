"""From the link of a job to the first box of its form (#444): close what lies over the page, press the right Apply,
follow it to a new tab or another site, choose to fill in by hand. Never signs in and never fills anything."""
from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

from .page import Page, keep_drawing

#: Said to this applicant about this job, an application only begun counted in: nothing here is left to press.
APPLIED = re.compile(r"\byou(.ve| have)? already (applied|submitted an application)\b(?! (for|to) (other|another))|\byou applied (on|to this|for this)\b", re.I)
CLOSED = re.compile(r"no longer (available|accepting|open|active|taking)|(job|position|role|posting|vacancy|opening|requisition).{0,40}(has (been )?(expired|closed|filled|removed)|is (closed|filled|expired|no longer)|(was |could )?not (be )?found|doesn'?t exist)|applications? (are|is|have|has) (now )?(closed|been closed)|page (you.{0,40})?(not found|doesn'?t exist|can'?t be found)", re.I)
BLOCKED = re.compile(r"access denied|you have been blocked|verify(ing)? (that )?you are (a )?human|checking your browser|unusual traffic|enable javascript and cookies to continue", re.I)
WITH = re.compile(r"\b(linked ?in|indeed|seek|google|facebook|xing|github|apple|whats ?app|naukri|glassdoor|monster|dropbox|autofill|my ?greenhouse)\b", re.I)
#: What leads on, best first. Each is the whole text of the button, not words somewhere in it.
LEAD = [re.compile(p, re.I) for p in (
    r"^\W*((apply|continue|fill( (it|this|form))?( in| out)?|enter( details)?) (manually|by hand)|(apply|continue) (as (a )?guest|without .{0,30})|manual(ly)? apply|start from scratch|self.?complete( upload (cv|resume) later)?|(fill|complete)( (it|this|the form))?( in| out)? (yourself|myself)|skip (this|and continue))\W*$",
    r"^\W*(apply|(submit|start|begin|continue|complete|open|send|go to|proceed to|create|fill( (in|out))?)( (us|my|your|the|an?|this|new|online|job))* (application|cv|resume)( form)?|application form|i'?m interested|express interest)( (now|here|online|today|directly|externally|for|to|on|at|via|through|this|that|the|an?|our|your|job|position|role|opening|opportunity|vacancy|post|company|employer|career|careers|web ?site|site|page|portal))*\W*$",
    r"^\W*(application|next|continue|proceed|(let.?s )?(get started|start|begin)( now)?|let.?s go|agree (and|&) (continue|apply)|i agree)\W*$",
    r"^\W*((from|upload from|choose from|use) (my |your |this )?(device|computer)|(upload|attach|add) (your |my |a )?(resume|résumé|cv))\W*$",
)]


#: What only an application asks: a draft that goes on at a later step has no name and no e-mail to know it by.
HIRES = re.compile(r"\b(eligible|authori[sz]ed|right|permit(ted)?) (to|for) work|\bwork (permit|visa|authori[sz]ation)|\bsponsorship\b|\bnotice period\b|\b(expected|minimum|current|desired)\b.{0,30}\b(salary|ctc|pay)\b|\bsalary expectation|\bhereby (declare|certify|confirm)", re.I)


LOADING = re.compile(r"^\W*(loading|please wait|one moment)\b.{0,30}$|^.{3,60}(\.\.\.|…)\s*$", re.I | re.M)
#: Buttons of a door: an account at another company, and one's own address.
OTHERS = re.compile(r"\b((sign|log)[ -]?(in|on|up)|continue|connect|register) (with|using|via)\b(?!.{0,12}\b(e-?mail|password))|\bsso\b|^\W*(google|linked ?in|facebook|apple|microsoft|indeed)\W*$", re.I)
OWN_WAY = re.compile(r"\b((sign|log)[ -]?(in|on|up)|continue|register|use)\b.{0,20}\b(e-?mail|password)\b", re.I)


#: What a page for customers asks, beside a name and an e-mail, and no employer does.
ENQUIRY = re.compile(r"\b(what.?s )?(your|the) (company|business|organi[sz]ation)('s)? ?(name|website|size)?\W*$|^\W*(company|business)( name| size| website)?\W*$|\bbudget\b|\bhow can we help|\b(have|your) (an |a )?(idea|enquiry|inquiry|project)\b|\bwhat (service|product)|\bservices? (you|required|needed|of interest)", re.I)
#: A page to look for jobs.
SEARCH = re.compile(r"^\W*(sort(ed)? by|filter)\b|\bsearch (for )?(jobs?|location)", re.I)


def words(page) -> str:
    """What the page says; nothing while it cannot be read (one that was busy drawing ended the whole visit, 2027-01-01)."""
    try:
        return page.inner_text("body")
    except Exception:  # noqa: BLE001 - going to another page, or too busy to answer
        return ""


def is_form(boxes: list[dict]) -> bool:
    """Boxes of an application: not a search, a job alert, a newsletter or an enquiry of a customer."""
    real = [b for b in boxes if b["input"] != "search" and not re.search(r"\b(search|keyword|filter|sort|subscribe|newsletter|job alerts?|where|what)\b", b["question"], re.I)]
    if any(b["input"] == "password" for b in real):
        return False
    name = lambda w: any(re.search(w, b["question"], re.I) or re.search(w, b["input"], re.I) for b in real)
    whole = any(b["kind"] == "file" for b in real) and name(r"e-?mail") and name(r"name")  # an application, whatever the head of the site offers to look for
    if not any(b["kind"] == "file" or HIRES.search(b["question"]) for b in real) and any(ENQUIRY.search(b["question"]) for b in boxes):
        return False  # "What's your company name? Have an idea?": for customers
    if not whole and any(SEARCH.search(b["question"]) for b in boxes):
        return False  # a page to look for jobs
    if not whole and any(re.search(r"\b((original|current|sale|regular) price|add to (cart|bag|basket)|quantity|compare)\b", b["question"], re.I) for b in boxes):
        return False  # a shop
    return len(real) >= 3 and (any(b["kind"] == "file" for b in real) or name(r"e-?mail") and name(r"name|phone|mobile")) or sum(b["kind"] != "tick" for b in real) >= 6 and name(r"e-?mail|\bname\b|phone|mobile") or len(real) >= 3 and any(b.get("must") for b in real) and any(HIRES.search(b["question"]) for b in real) \
        or any(b.get("must") and HIRES.search(b["question"]) for b in real)  # asked of an applicant and of nobody else, on a first page of its own


def resume_first(boxes: list[dict], buttons: list[dict]) -> bool:
    """A first step that takes the resume alone and goes on from there."""
    from .fill import role

    asks = [b for b in boxes if b["input"] != "search"]
    return len(asks) == 1 and asks[0]["kind"] == "file" and any(role(x) == "next" for x in buttons)


#: The first question of a form that asks one thing a screen.
FIRST = re.compile(r"\b((full|first|your|last|legal) name|e-?mail)\b", re.I)


def one_a_screen(boxes: list[dict], buttons: list[dict]) -> bool:
    """A form that asks one thing a screen ("What's your name?", Next): known only after Apply was pressed."""
    from .fill import role

    asks = [b for b in boxes if b["input"] != "search"]
    return len(asks) == 1 and asks[0]["kind"] == "text" and "?" in asks[0]["question"] and bool(FIRST.search(asks[0]["question"])) \
        and not any(b["input"] == "password" for b in boxes) and any(role(x) == "next" for x in buttons)


SEND = re.compile(r"\b(submit|send|finish|complete)\b", re.I)


def leads(b: dict) -> bool:
    """A link to another page, or a button that cannot send a form."""
    return b["link"] and b["href"].startswith("http") and "#" not in b["href"] or not b["sends"] and not SEND.search(b["text"] + " " + b["label"])


def empty(p, calm: float = 3.0) -> bool:
    """A settled page without one box, seen or unseen: nothing there could be sent."""
    p.quiet(15000)
    end = time.time() + calm
    while time.time() < end:
        for f in p.frames():
            try:
                if p.js(f, "S => S.holdsBoxes()"):
                    return False
            except Exception:  # noqa: BLE001 - cannot be looked at: not known to be empty
                return False
        p.nap(250)
    return True


def own_apply(p, title: str) -> list[dict] | None:
    """Of a list of jobs, each with its own Apply, the one beside this job's title. None: there are several, and which
    is meant cannot be told: the first would be another job."""
    want = re.sub(r"\W+", " ", title or "").strip().lower()
    hit = [b for b in p.gather("buttons") if not b["off"] and LEAD[1].match(b["text"] or b["label"] or "")]
    if len(want) < 5 or len(hit) < 2:
        return []
    out, whole, beside = [], [], set()
    for b in hit:
        said = p.js(b["frame"], "(S, a) => S.around_only(a[0], a[1])", [b["id"], [x["id"] for x in hit if x["frame"] == b["frame"]]])
        if f" {want} " in f" {re.sub(r'[^a-z0-9]+', ' ', (said or '').lower()).strip()} ":
            out.append(b)
            if want in [re.sub(r"\W+", " ", x).strip().lower() for x in said.splitlines()]:
                whole.append(b)  # "Data Engineer", and not the "Senior Data Engineer" next to it
        beside.add(re.sub(r"\W+", " ", said or "").strip().lower())
    out = whole or out
    return out if len(out) == 1 else None if len(hit) > 2 and len(beside) == len(hit) else []


def taken_down(link: str, now: str, boxes: list[dict]) -> bool:
    """The job's own address led to the page where jobs are looked for: the job is not there any more."""
    path = lambda u: re.sub(r"^https?://[^/]+|[?#].*$", "", u).strip("/")
    return bool(link) and path(link) != path(now) and any(SEARCH.search(b["question"]) for b in boxes) and not is_form(boxes) \
        and not any(x in now for x in re.findall(r"\d{5,}", link)) and bool(re.search(r"\d{5,}", link))


def ways(buttons: list[dict], at: str = "") -> list[dict]:
    """The buttons that may lead to the form, best first. Several jobs, each with its own Apply: none of them.
    ``at``: the page's address. "Apply with Acme" on acme.com is the site's own Apply, not another company's account."""
    host = re.sub(r"[^a-z0-9.]", "", (urlsplit(at).netloc or "").lower()).split(".")
    own = lambda t: (m := re.match(r"^\W*apply (?:with|on|via|through) ([\w .&-]{3,30}?)\W*$", t or "", re.I)) and re.sub(r"[^a-z0-9]", "", m[1].lower()) in host[:-1]
    live = [b for b in buttons if not b["off"] and not b["sends"] and not re.match("(mailto|tel):", b["href"] or "") and not WITH.search(b["text"] + " " + b["label"])]
    for lead in LEAD:
        hit = [b for b in live if lead.match(b["text"]) or lead is LEAD[1] and own(b["text"]) or b["label"] and not b["text"] and lead.match(b["label"])]
        if not hit:
            continue
        to = {b["href"].split("#")[0].rstrip("/") for b in hit if b["link"] and b["href"]}
        if len(to) > 2:
            return []
        return hit
    return []


def ahead_of_door(p, b: dict) -> bool:
    """The button stands before the first box that an account asks for. One after it ends that very form: on a page that is sign-up
    and application in one, "Apply" sends the application."""
    return bool(p.js(b["frame"], """(S, i) => { const e = S.el(i), w = [...document.querySelectorAll('input[type=password],input[type=email],input[type=text],input:not([type])')].find(x => x.getClientRects().length);
        return !!e && !!w && !!(e.compareDocumentPosition(w) & 4); }""", b["id"]))


def reach(page, turns: int = 7, enter=None, link: str = "", title: str = ""):
    """(page, state): "form", "sign-in", "captcha", "closed", "applied", "blocked", "no-apply" or "lost". The page can be another tab.
    ``title``: what the job is called, to find its own Apply in a list of jobs.
    ``link``: the address of the job; a site that answers it with its front page has taken the job down.
    ``enter(page)``: called once on a page that wants a sign-in; (once more when the job, opened again
    after that, still wants it); returns "in" when it is through,
    "joined" when the application itself makes the account."""
    from .fill import AGREES, Form, role

    last, opened = "", set()
    signed, back, again, known = False, False, False, list(page.context.pages)
    tried: list = []
    slow = True
    def fresh(found: list[dict]) -> list[dict]:
        """Those not pressed yet: of two that look the same the second, when the first did nothing."""
        seen, out = [], []
        for b in found:
            k = (page.url, b["text"], b["href"])
            seen.append(k)
            if seen.count(k) > tried.count(k):
                out.append(b)
        return out

    n = 0
    while n < turns:
        n += 1
        f, here = Form(page, lambda *a: None), page.url
        p: Page = f.p
        try:
            boxes: list = []
            for wait in range(24):  # pages that draw themselves late
                try:
                    boxes = p.boxes()
                    if p.greyed():  # a form that is not ready: nothing to press
                        p.nap(400)
                        continue
                    if is_form(boxes) or f.gate() or resume_first(boxes, p.gather("buttons")) or fresh(ways(p.gather("buttons"), page.url)):
                        break
                    if wait > 6 and (CLOSED.search(said := words(page)[:6000]) or APPLIED.search(said)):
                        break
                except Exception:  # noqa: BLE001 - it is going to another page
                    pass
                p.nap(400)
            f.uncover(door=bool(tried))
            boxes = p.boxes()
            if not tried and not signed and taken_down(link, page.url, boxes):
                return page, "closed"
            if is_form(boxes):
                p.nap(400)  # a first part that is about to be replaced
                if is_form(p.boxes()):
                    return page, "form"
                continue
            if resume_first(boxes, p.gather("buttons")) or tried and not f.is_door() and one_a_screen(boxes, p.gather("buttons")):
                return page, "form"
            text = words(page)[:8000]
            if APPLIED.search(text) and not f.is_door() and not ways(p.gather("buttons"), page.url):
                return page, "applied"
            if CLOSED.search(text) and not ways(p.gather("buttons"), page.url) and not (signed and link and not back):  # not of a page of the account
                return page, "closed"
            # a box to sign in at the foot of the job's page, for its staff, is no door while its own Apply was not pressed yet (2027-01-01)
            if f.is_door() and (tried or signed or not [b for b in fresh(ways(p.gather("buttons"), page.url)) if leads(b) and ahead_of_door(p, b)]):
                by_hand = [b for b in p.gather("buttons") if LEAD[0].match(b["text"])]
                if not by_hand:
                    if not enter or signed and (again or not back):
                        return page, "sign-in"
                    again = signed  # asked once more after the job was opened anew: a new account may have to sign in first
                    signed = True
                    got = enter(page)
                    if got == "joined":  # signing up is part of the application's own form
                        return page, "form"
                    if got != "in":
                        return page, "sign-in"
                    continue
            if BLOCKED.search(text) and len(text) < 2500:
                return page, "blocked"
            go, yes = fresh(ways(p.gather("buttons"), page.url)), []
            if not go and all(b["kind"] == "list" and re.search(r"\blanguage\b", b["question"], re.I) for b in boxes):  # terms to accept, with a choice of the language they are in
                go = yes = fresh([b for b in p.gather("buttons") if AGREES.match(b["text"] or b["label"]) and not b["off"]])
            if not is_form(boxes) and (title or not go):
                mine = own_apply(p, title)
                go, yes = (fresh(mine), fresh(mine)) if mine else ([], []) if mine is None and LEAD[1].match((go or [{"text": ""}])[0]["text"] or "") else (go, yes)
            if not go and tried:  # what was pressed may still be on its way, in this tab or a new one
                for _ in range(30):
                    late = [x for x in page.context.pages if x not in known]
                    more = fresh(ways(p.gather("buttons"), page.url))  # a notice to agree to first, drawn late
                    if late or more or page.url != here or is_form(p.boxes()):
                        break
                    p.nap(200)
                if late:
                    page = late[-1]
                    known.append(page)
                    keep_drawing(page)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=20000)
                    except Exception:  # noqa: BLE001 - slow, looked at anyway
                        pass
                    continue
                if more or page.url != here or is_form(p.boxes()):
                    continue
                if last.startswith("http") and last not in opened and not (signed and link and not back):  # the link was pressed and nothing came of it: its address is known
                    opened.add(last)
                    page.goto(last, wait_until="domcontentloaded", timeout=45000)
                    continue
            if re.search(r"\b(must|need to|have to|please)\b.{0,30}\b(register|sign.?in|log.?in|create an? .{0,10}account)\b.{0,60}|\bto apply\b.{0,60}\b(register|sign.?in|log.?in|create an?)\b", text, re.I) and not go:
                door = [b for want in ("sign-in", "create") for b in p.gather("buttons") if role(b) == want and b["link"] and b["href"].startswith("http") and "door" not in opened]
                if enter and not signed and door:  # only words and a link to the door
                    opened.add("door")
                    if not p.click(door[0]["frame"], door[0]["id"]):
                        page.goto(door[0]["href"], wait_until="domcontentloaded", timeout=45000)
                    p.nap(800)
                    p.quiet(8000)
                    continue
                return page, "sign-in"
            if not go and tried and not [b for b in boxes if b["kind"] != "tick" and b["input"] != "search"]:
                # a door that shows no box yet, known by what it offers: other companies' accounts, which are not used, and somewhere a way with one's own address
                offers = [b for b in p.gather("buttons") if not b["off"]]
                own = [b for b in offers if OWN_WAY.search(b["text"] or b["label"])] + [b for b in offers if role(b) == "create"]
                if [b for b in offers if OTHERS.search(b["text"] or b["label"])] or own and len(text) < 1500:
                    if not enter or signed or not own or "make" in opened:
                        return page, "sign-in"
                    opened.add("make")
                    p.click(own[0]["frame"], own[0]["id"])
                    p.nap(800)
                    p.quiet(8000)
                    continue
            if not go and not tried and not is_form(boxes):  # nothing at all yet: a slow page gets one more chance
                p.quiet(15000)
                looks, left = 0, 10
                while not (is_form(p.boxes()) or ways(p.gather("buttons"), page.url) or f.gate()):
                    if left <= 0 or looks >= 100:
                        slow = False
                        break
                    left = 10 if LOADING.search(words(page)) or any(p.ask(x, "S => S.working()") for x in p.frames()) else left - 1  # it says itself that more is to come
                    looks += 1
                    p.nap(400)
                if slow:
                    slow = False
                    continue
            if not go and p.captcha():  # many a page carries one that nobody has to solve yet
                return page, "captcha"
            if not go:
                if signed and link and not back:  # signed in, and left on a page of the account: to the job again
                    back, n, tried = True, 0, []
                    page.goto(link, wait_until="domcontentloaded", timeout=60000)
                    continue
                path = lambda u: re.sub(r"^https?://[^/]+|[?#].*$", "", u).strip("/")
                front = link and len(path(link)) > 8 and len(path(page.url)) < 4
                return page, "lost" if tried else "closed" if front else "no-apply"
            if p.greyed():
                return page, "lost"
            go = [b for b in go if leads(b) or LEAD[0].match(b["text"]) and f.is_door()] or (go if yes or empty(p) else [])  # "Submit application" is the way in on some pages, and the end of the form on most
            if not go:
                if is_form(p.boxes()):
                    continue
                return page, "lost" if tried else "no-apply"
            b = go[0]
            tried.append((page.url, b["text"], b["href"]))
            last = b["href"] or ""
            old, tabs = p.js(b["frame"], "S => { S.read(); return S.sign(); }"), list(page.context.pages)
            was = page.url
            if not p.click(b["frame"], b["id"]):  # something lies on it: put aside what can be, else pressed without the mouse
                Form(page, lambda *a: None).uncover()
                if not p.click(b["frame"], b["id"]):
                    p.js(b["frame"], "(S, i) => { const e = S.el(i); if (e) e.click(); }", b["id"])
            end = time.time() + 12
            while time.time() < end:
                p.nap(150)
                new = [x for x in page.context.pages if x not in tabs]
                if new:
                    page = new[-1]
                    known.append(page)
                    keep_drawing(page)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=20000)
                    except Exception:  # noqa: BLE001 - slow, looked at anyway
                        pass
                    break
                try:
                    if page.url != was or p.js(page.main_frame, "S => { S.read(); return S.sign(); }") != old:
                        p.nap(300)
                        break
                except Exception:  # noqa: BLE001 - on its way
                    continue
        finally:
            f.close()
    return page, "lost"
