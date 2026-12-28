"""Oracle Recruiting career sites (#408): the way in, and the fields the userscript does not fill.

Every company runs the same page program (two versions over 38 companies, 2026-12-26), so the parts are
the same everywhere and only the questions differ:

- the way in: Apply, then the email and the terms. An email the site knows is asked for a 6-digit code
  (``mail_code``); a new one goes straight to the form. Never assumed: what the page shows decides.
- ``cx-select`` lists (their options exist only once the box is clicked), the same choice drawn as buttons
  when it has one or two options, multi-selects, and dates as three lists (month, day, year).
- the identity document, a small form of its own behind "Add national identifier".

Plain text, long answers, tick boxes and phone numbers are the userscript's.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import structlog

from src.atsapply import mail_code

log = structlog.get_logger(__name__)

APPLY = re.compile(r"^\s*(apply( now)?|edit draft|continue application)\s*$", re.I)
OUTAGE = re.compile(r"unplanned outage|planned outage|temporarily unavailable|scheduled maintenance", re.I)
APPLIED = re.compile(r"you (have )?already applied|you applied on .{4,40} for", re.I)
#: The site takes the application only once a link in its email is pressed: not sent yet.
LINK_EMAILED = re.compile(r"you.re almost done|click the link in the (email|message) to confirm"
                          r"|follow the job link in your email", re.I)
TOO_MANY = re.compile(r"maximum number of (unsuccessful )?attempts|too many attempts|try again in 30 minutes", re.I)

_EMAIL = "input[name=primary-email], input[id^=primary-email]"
#: The short form's first page (Digitide, EXL): "upload your resume, or fill out the form manually". The link
#: opens the ordinary form, which this bot fills.
_MANUALLY = ".quick-apply-flow__manually--link"
_PIN = "input.pin-code-input__input, input[id^=pin-code-]"

#: What the page shows now: one word.
_STATE_JS = """() => {
  const vis = (e) => !!(e.offsetWidth || e.offsetHeight), any = (s) => [...document.querySelectorAll(s)].some(vis);
  if (any('""" + _PIN + """')) return 'code';
  if (any('""" + _EMAIL + """')) return 'email';
  if (any('""" + _MANUALLY + """')) return 'short';
  if (/\\/apply\\/section\\//.test(location.pathname) && any('.apply-flow-block input, .apply-flow-block textarea, .apply-flow-block button')
      && !any('.apply-flow-dialog__form indeterminate-progress-bar')) return 'form';
  return ''; }"""


def state(page) -> str:
    try:
        now = page.evaluate(_STATE_JS)
        if now:
            return now
        text = page.locator("body").inner_text(timeout=4000)[:6000]
    except Exception:  # noqa: BLE001 - the page is navigating
        return ""
    if OUTAGE.search(text):
        return "down"
    if TOO_MANY.search(text):
        return "locked"
    return "applied" if APPLIED.search(text) else ""


def _until(page, wanted: tuple[str, ...], seconds: float) -> str:
    end, pressed = time.monotonic() + seconds, 0.0
    now = state(page)
    while now not in wanted and time.monotonic() < end:
        if now == "short" and time.monotonic() - pressed > 8:
            page.locator(_MANUALLY).locator("visible=true").first.click()
            pressed = time.monotonic()
        time.sleep(0.5)
        now = state(page)
    return now


def _button(page, name: re.Pattern):
    for role in ("button", "link"):
        found = page.get_by_role(role, name=name)
        for i in range(found.count()):
            if found.nth(i).is_visible() and found.nth(i).is_enabled():
                return found.nth(i)
    return None


def _tick(box) -> bool:
    """A tick box ticked by the keyboard: its real box is hidden, and a click on its words can do
    nothing (KPMG's "Current Job", 2026-12-26)."""
    if not box.is_checked():
        box.focus()
        box.press("Space")
        time.sleep(0.4)
    return box.is_checked()


def enter(page, url: str, company: str, email: str, closed: re.Pattern) -> str:
    """The job's page to its form. "form", "closed", "applied", "down", "code" (none came, or the
    site refused it), or "none"."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    apply_button = None
    for _ in range(50):
        now = state(page)
        if now in ("down", "applied"):
            return now
        if now or (apply_button := _button(page, APPLY)):
            break
        if closed.search(page.locator("body").inner_text()[:6000]):
            return "closed"
        time.sleep(0.5)
    if now == "short":  # a draft opens on it
        now = _until(page, ("form", "down"), 30)
    if not now and apply_button is None:
        return "none"
    decline = page.locator(".cookie-consent__button.decline:visible")
    if decline.count():
        decline.first.click()
        time.sleep(0.5)
    if not now:
        apply_button.click()
        for _ in range(8):  # some say something first ("Before you apply ...", Oracle itself, 2026-12-28)
            if state(page):
                break
            if (ok := _button(page, re.compile(r"^\s*(ok|okay|got it|i understand)\s*$", re.I))) is not None:
                ok.click()
                break
            time.sleep(0.5)
    now = _until(page, ("email", "form", "code", "applied", "down", "locked"), 30)
    asked = datetime.now(timezone.utc)
    if now == "email":
        if not email:
            return "none"
        box = page.locator(_EMAIL).locator("visible=true").first
        if box.input_value().strip().lower() != email.lower():
            box.click()
            box.fill("")
            box.press_sequentially(email, delay=40)
        terms = page.locator("#legal-disclaimer-checkbox")
        if terms.count() and not terms.first.is_checked():
            _tick(terms.first)
            agree = page.locator("[role=dialog]:visible").get_by_role("button", name=re.compile(r"^\s*(i )?(agree|accept)", re.I))
            if agree.count():
                agree.first.click()
                time.sleep(0.4)
        asked = datetime.now(timezone.utc)
        page.get_by_role("button", name=re.compile(r"^\s*(next|continue)\s*$", re.I)).first.click()
        now = _until(page, ("form", "code", "applied", "down", "locked"), 45)
    if now == "code":
        if not enter_code(page, company, asked):
            return "code"
        now = _until(page, ("form", "applied", "down"), 45)
    log.info("oracle_entered", company=company, state=now or "none")
    return now if now in ("form", "applied", "down", "locked") else "none"


def _new_code(page, company: str) -> datetime | None:
    """"Send New Code" pressed, and when. The site takes one a minute and shows a countdown in the
    button's place, which is also how it says a press was taken (American Express, 2026-12-26)."""
    name = re.compile(r"^\s*send new code\s*$", re.I)
    end = time.monotonic() + 75
    while (again := _button(page, name)) is None:
        if time.monotonic() > end or TOO_MANY.search(page.locator("body").inner_text()):
            return None
        time.sleep(1)
    for press in (again.click, lambda: again.press("Enter")):
        asked = datetime.now(timezone.utc)
        press()
        end = time.monotonic() + 10
        while time.monotonic() < end:
            text = page.locator("body").inner_text()
            if TOO_MANY.search(text):
                return None
            if re.search(r"ask for a new code in|new code was sent", text, re.I):
                log.info("oracle_code_sent_again", company=company)
                return asked
            time.sleep(0.4)
        if _button(page, name) is None:
            break
    log.info("oracle_code_not_sent_again", company=company)
    return None


def enter_code(page, company: str, asked: datetime) -> bool:
    """The emailed code typed in. None in time: a new one is asked for, twice at most."""
    for look in range(3):
        code = mail_code.wait_for_code(company, asked, limit_s=90)
        if code:
            break
        if look == 2 or (asked := _new_code(page, company)) is None:
            return False
    boxes = page.locator(_PIN).locator("visible=true")
    for i, part in enumerate([code] if boxes.count() == 1 else code[:boxes.count()]):
        boxes.nth(i).click()
        boxes.nth(i).fill("")
        boxes.nth(i).press_sequentially(part, delay=90)
    if state(page) == "code" and "".join(boxes.nth(i).input_value() for i in range(boxes.count())) != code:
        log.info("oracle_code_not_in", company=company)  # never pressed with something else: tries are few
        return False
    if state(page) == "code":  # some layouts go on by themselves with the last digit
        go = _button(page, re.compile(r"^\s*(verify|continue|next|confirm)\s*$", re.I))
        if go is not None:
            go.click()
    end = time.monotonic() + 30
    while time.monotonic() < end:
        if state(page) != "code":
            return True
        time.sleep(0.5)
    log.info("oracle_code_refused", company=company)
    return False


# --- the fields -----------------------------------------------------------------------------------

#: "Please provide a response" is no question: the text above it is (Goldman Sachs, 2026-12-26).
_WHOLE_JS = """const whole = (row, words) => {
  if (!/^please (provide|select|choose|enter|give|pick)( an?| your| the| one)?( (response|answer|option|value))?\\W*$/i.test(words)) return words;
  for (let e = row; e && e !== document.body; e = e.parentElement)
    for (let p = e.previousElementSibling; p; p = p.previousElementSibling) {
      const said = (p.textContent || '').replace(/\\s+/g, ' ').trim();
      if (said) return p.querySelector('input, select, textarea, button') ? words : said.slice(0, 1500) + ' ' + words;
    }
  return words; };"""

#: Every list, button choice, multi-select and date on this step, in page order. The phone's country
#: code is part of its number, and a tile's own small form is filled by the step that opened it.
_ROWS_JS = """(own) => { """ + _WHOLE_JS + """ const vis = (e) => !!(e.offsetWidth || e.offsetHeight), tx = (e) => ((e && e.textContent) || '').replace(/\\s+/g, ' ').trim();
  const out = [];
  document.querySelectorAll('[data-jab-ora]').forEach((e) => e.removeAttribute('data-jab-ora'));  // an old mark named another row
  (own ? document.querySelector('[data-jab-entry]') : document).querySelectorAll('.input-row').forEach((row) => {
    if (!vis(row) || row.querySelector('input[type=tel]') || row.querySelector('.input-row') || (!own && row.closest('.profile-item-form, [class*="tile-form"], [class*="timeline-form"], [data-jab-entry]'))) return;
    const date = row.matches('.datepicker-row'), pills = row.querySelector('ul.cx-select-pills-container');
    const multi = row.querySelector('.cx-multi-select-container, input.cx-multi-select-input'), list = row.querySelector('input[role=combobox], input.cx-select-input');
    const tick = row.querySelector('input[type=checkbox]'), plain = row.querySelector('input:not([type=checkbox]):not([type=file]), textarea');
    if (!date && !pills && !multi && !list && !(own && (tick || plain))) return;
    const label = row.querySelector('.input-row__label'), words = tx(label && (label.querySelector('.input-row__linebreak') || label)) || (row.getAttribute('aria-label') || '') || (row.querySelector('input[type=checkbox]') ? tx(row) : '');
    const asked = whole(row, words);
    const boxes = [...row.querySelectorAll('input[role=combobox], input.cx-select-input, input.cx-multi-select-input')].filter(vis);
    const kind = date ? 'date' : multi ? 'multiselect' : pills ? (pills.getAttribute('role') === 'list' ? 'button group' : 'buttons') : list ? 'list' : tick ? 'tick' : 'text';
    const block = row.closest('.apply-flow-block'), chosen = [...row.querySelectorAll('.cx-select-pill-section--selected')].map(tx);
    row.setAttribute('data-jab-ora', String(out.length));
    out.push({i: out.length, kind, label: asked, required: !!(label && label.matches('.input-row__label--required')),
      value: date ? (boxes.length && boxes.every((b) => b.value) ? boxes.map((b) => b.value).join(' ') : '')
        : multi ? [...row.querySelectorAll('.cx-multi-select-pill__value-text, .cx-multi-select-pill__value')].map(tx).filter(Boolean).join('; ')
        : pills ? chosen.join('; ') : list ? (boxes[0] ? boxes[0].value : '') : tick ? (tick.checked ? 'ticked' : '') : plain ? plain.value : '',
      options: pills ? [...pills.querySelectorAll('.cx-select-pill-section')].map(tx) : [],
      disabled: boxes.length ? boxes.every((b) => b.disabled) : false,
      group: tx(block && block.querySelector('.apply-flow-block-title, .apply-flow-block__title, h2, h3')), invalid: row.classList.contains('input-row--invalid')});
  });
  return out; }"""

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


def _options(page, box, wait_s: float = 4) -> list[str]:
    """A list's options, left open. The box is clicked, not its arrow: that opened and shut it."""
    for _ in range(2):  # another list left open takes the first click to shut
        if box.get_attribute("aria-expanded") != "true":
            box.click()
        end = time.monotonic() + wait_s / 2
        while time.monotonic() < end:
            rows = [re.sub(r"\s+", " ", t).strip() for t in _listed(page, box).all_inner_texts()]
            if any(rows):  # rows drawn before their words are not read yet (American Express' degrees)
                return rows
            time.sleep(0.25)
    return []


def _listed(page, box):
    own = box.get_attribute("aria-controls") or ""
    if own:  # Pearson's lists are grids of one cell a row
        return page.locator(f"[id='{own}'] [role=option], [id='{own}'][role=grid] [role=gridcell]")
    return page.locator("[role=listbox]:visible [role=option], .cx-select__list[role=grid]:visible [role=gridcell]")


def _pick(page, box, text: str) -> bool:
    """One option of an open list, clicked by its exact words, and read back from the box."""
    rows = _listed(page, box)
    for i in range(rows.count()):
        if re.sub(r"\s+", " ", rows.nth(i).inner_text()).strip() == text:
            rows.nth(i).scroll_into_view_if_needed()
            rows.nth(i).click()
            time.sleep(0.4)
            return True
    return False


#: A list this long is a part of what the site holds; the rest shows for what is typed (Kotak's 500 schools).
LONG_LIST = 400
_CODES = re.compile(r"\b(pin|zip|postal)( ?code)?\b", re.I)


def _match(page, forward, endpoint: str, job_id: str, f: dict) -> dict:
    searched = {**f, "options": [], "kind": "text"}
    if len(f["options"]) >= LONG_LIST and _OTHER_LISTED.search(f["label"]):  # its "Others" is not the answer yet
        return _asked(page, forward, endpoint, job_id, searched)
    # A list of PIN codes shows only the one it holds, or a part, and one code has several areas: the
    # code itself is the answer, and _area finds its row (Goldman's old 682001 stayed, 2026-12-26).
    if _CODES.search(f["label"]):
        return _asked(page, forward, endpoint, job_id, searched)
    d = _asked(page, forward, endpoint, job_id, f)
    if len(f["options"]) >= 100 and d.get("value") in (None, "", []):
        d = _asked(page, forward, endpoint, job_id, searched)
    return d


def _asked(page, forward, endpoint: str, job_id: str, f: dict) -> dict:
    kind = {"date": "date", "text": "text", "tick": "checkbox", "multiselect": "multiselect", "button group": "multiselect"}.get(f["kind"], "combobox")
    body = {"url": page.url, "job_id": job_id, "auto": True,
            "fields": [{"ref": "o0", "label": f["label"], "type": kind, "options": f["options"][:2000],
                        "required": f["required"], "group": f["group"]}]}
    r = forward({"url": f"{endpoint}/autofill/match", "method": "POST",
                 "headers": {"Content-Type": "application/json", "X-JAB": "1"}, "data": json.dumps(body)})
    return next(iter(json.loads(r.get("text") or "{}").get("decisions", [])), {}) or {}


def _fill_date(page, row, value) -> bool:
    m = re.match(r"\s*(\d{4})-(\d{1,2})(?:-(\d{1,2}))?", str(value))
    if not m or not 1 <= int(m[2]) <= 12:
        return False
    want = {"month": (_MONTHS[int(m[2]) - 1], _MONTHS[int(m[2]) - 1][:3], str(int(m[2])), m[2]),
            "day": (str(int(m[3] or 1)), (m[3] or "1").zfill(2)), "year": (m[1],)}
    boxes = row.locator("input[role=combobox], input.cx-select-input")
    for i in range(boxes.count()):
        box = boxes.nth(i)
        part = (box.get_attribute("id") or "").split("-", 1)[0]
        if part not in want:
            return False
        rows = _options(page, box)
        text = next((w for w in want[part] if w in rows), None)
        if text is None or not _pick(page, box, text) or box.input_value().strip() != text:
            box.press("Escape")  # left open, it spoiled the next list
            return False
    return bool(boxes.count())


_OTHER_LISTED = re.compile(r"school|college|university|institut|major|field of study", re.I)


def _area(rows: list[str], code: str, home: list[str] | None) -> int | None:
    """The row of a PIN code: "682011, Kochi, Kerala" before the code's other areas; where the site has
    no such row, an area the saved address names (Goldman Sachs files it under Ernakulam)."""
    of = [i for i, o in enumerate(rows) if re.match(rf"{re.escape(code)}\b", o)]
    for said in home or []:
        for i in of:
            area = re.split(r"\s*,\s*", rows[i])[1:2]
            if area and area[0] and re.search(rf"\b{re.escape(area[0])}\b", said, re.I):
                return i
    return of[0] if of else None


def _fill(page, f: dict, value, pick, own: bool = False) -> bool:
    row = page.locator(f"[data-jab-ora='{f['i']}']").first
    wanted = [str(v) for v in (value if isinstance(value, list) else [value])]
    if f["kind"] == "date":
        return _fill_date(page, row, value)
    if f["kind"] in ("buttons", "button group"):
        for w in wanted if f["kind"] == "button group" else wanted[:1]:
            k = pick(f["options"], w)
            if k is None:
                return False
            button = row.locator(".cx-select-pill-section").nth(k)
            if "--selected" not in (button.get_attribute("class") or ""):
                button.click()
                time.sleep(0.4)
        return bool(row.locator(".cx-select-pill-section--selected").count())
    box = row.locator("input[role=combobox], input.cx-select-input, input.cx-multi-select-input").first
    for w in wanted if f["kind"] == "multiselect" else wanted[:1]:
        rows = _options(page, box)
        k = _area(rows, w, f.get("home")) if _CODES.search(f["label"]) else pick(rows, w)
        if k is None:  # a long list shows its rows for what is typed
            box.fill("")
            box.press_sequentially(w[:40], delay=45)
            end = time.monotonic() + 6  # the site looks it up: 3 seconds for a PIN code (Cummins)
            while k is None and time.monotonic() < end:
                time.sleep(0.6)
                rows = _options(page, box, 1)
                k = _area(rows, w, f.get("home")) if re.fullmatch(r"\d{4,}", w) else pick(rows, w)
        if k is None and own and _OTHER_LISTED.search(f["label"]):  # a school or subject it does not know
            box.fill("")
            box.press_sequentially("Other", delay=45)
            time.sleep(1.5)
            rows = _options(page, box)
            k = next((i for i, o in enumerate(rows) if re.fullmatch(r"\W*(any )?others?\b.{0,25}", o, re.I)), None)
        if k is None or not _pick(page, box, rows[k]):
            box.press("Escape")
            return False
    if f["kind"] == "multiselect":
        box.press("Escape")
        time.sleep(0.3)
    shown = next((g for g in page.evaluate(_ROWS_JS, own) if g["label"] == f["label"] and g["kind"] == f["kind"]), None)
    return bool(shown and shown["value"])


ASK_TYPE = {"date": "date", "multiselect": "multiselect", "button group": "multiselect", "buttons": "radio", "list": "select"}


def names(page) -> set[str]:
    """The questions whose boxes are this module's, in the words the userscript has for them."""
    out: set[str] = set()
    for g in page.evaluate(_ROWS_JS, False):
        base = re.sub(r"\s+", " ", g["label"].lower()).strip(" *")
        out |= {base} | ({f"{base} {p}" for p in ("month", "day", "year")} | {"month", "day", "year"} if g["kind"] == "date" else set())
    return out


#: Filled by the site from the address or the PIN code chosen: another choice here clears the others.
_PLACES = re.compile(r"\b(country|city|town|state|district|province|region|county)\b", re.I)


def _kept(g: dict) -> bool:
    """A filled list or choice that is checked again: an earlier try's guess stayed in the site's saved
    application (Goldman's PIN code, 2026-12-26)."""
    return g["kind"] in ("list", "buttons") and g["required"] and not (_PLACES.search(g["label"]) and not re.search(r"\b(pin|zip|postal)\b|\?", g["label"], re.I))


def _same(held: str, value) -> bool:
    a, b = (re.sub(r"[^a-z0-9]+", " ", str(x).lower()).strip() for x in (held, value))
    return a == b or (b.isdigit() and a.startswith(b)) or (a.isdigit() and b.startswith(a))


def _saved(page, forward, endpoint: str, job_id: str, label: str) -> str:
    """The saved answer to a plain question ("City"), "" when there is none."""
    d = _asked(page, forward, endpoint, job_id, {"label": label, "kind": "text", "options": [], "required": True, "group": ""})
    return str(d.get("value") or "") if d.get("action") == "fill" else ""


_STATE = re.compile(r"\W*(state|province|region)( ?/ ?\w+)?\W*", re.I)
_CITY = re.compile(r"\W*(city|town)( ?(/|or) ?\w+)?\W*", re.I)


def _empty_place(page) -> None:
    """The state emptied: the site empties the city and the PIN code with it."""
    state = next((g for g in page.evaluate(_ROWS_JS, False)
                  if g["kind"] == "list" and not g["disabled"] and _STATE.fullmatch(g["label"]) and g["value"]), None)
    if state is None:
        return
    box = page.locator(f"[data-jab-ora='{state['i']}'] input[role=combobox]").first
    box.click()
    box.press("Control+a")
    box.press("Delete")
    time.sleep(0.5)
    box.press("Tab")
    time.sleep(1)


def _leave_other_place(page, job_id: str, forward, endpoint: str) -> None:
    """A draft can hold another state, and the site then lists only that state's PIN codes and cities; or
    the right PIN code with another of its areas (Kotak, 2026-12-26). The state emptied empties all
    three; they are filled anew. Once a page: a site may not know the home city at all."""
    rows = [g for g in page.evaluate(_ROWS_JS, False) if g["kind"] == "list" and not g["disabled"]]
    state = next((g for g in rows if _STATE.fullmatch(g["label"]) and g["value"]), None)
    city = next((g for g in rows if _CITY.fullmatch(g["label"]) and g["value"]), None)
    if state is None or not any(_CODES.search(g["label"]) for g in rows):
        return

    def other(g: dict | None, label: str) -> bool:
        if g is None:
            return False
        home, held = _saved(page, forward, endpoint, job_id, label).split(",")[0].strip().lower(), g["value"].strip().lower()
        if not home or home in held or held in home:
            return False
        # Goldman Sachs files the PIN code under Ernakulam: right too, when the address names it
        return label == "State" or not any(re.search(rf"\b{re.escape(held)}\b", _saved(page, forward, endpoint, job_id, q), re.I)
                                           for q in ("Address Line 1", "Address Line 2"))

    if not (other(state, "State") or other(city, "City")):
        return
    if page.evaluate("() => { const was = document.body.dataset.jabPlace; document.body.dataset.jabPlace = '1'; return !!was; }"):
        return
    _empty_place(page)
    log.info("oracle_other_place_cleared", state=state["value"], city=city["value"] if city else None)


def questions(page, job_id: str, forward, endpoint: str, pick, logger=None) -> list[dict]:
    """This step's fields one at a time in page order: read, answered, checked. The page is read again
    after each one, since an answer can reveal another. Returns what must be asked, with its options."""
    asks: dict[str, dict] = {}
    done: set[tuple] = set()
    _leave_other_place(page, job_id, forward, endpoint)
    for _ in range(60):
        rows = page.evaluate(_ROWS_JS, False)
        seen: dict[tuple, int] = {}
        f = None
        # The PIN code first: it fills the city and state, and a city chosen before it can hide it.
        for g in sorted(rows, key=lambda g: not (g["kind"] == "list" and _CODES.search(g["label"]))):  # two rows can carry the same words
            base = (g["group"], g["label"], g["kind"])
            seen[base] = seen.get(base, 0) + 1
            key = (*base, seen[base])
            if g["label"] and not g["disabled"] and key not in done and (not g["value"] or _kept(g)):
                f = g
                done.add(key)
                break
        if f is None:
            break
        ok, action, value = False, "error", None
        try:
            if f["kind"] in ("list", "multiselect"):
                box = page.locator(f"[data-jab-ora='{f['i']}'] input[role=combobox], [data-jab-ora='{f['i']}'] input.cx-multi-select-input").first
                f["options"] = _options(page, box)
                box.press("Escape")
                time.sleep(0.2)
            d = _match(page, forward, endpoint, job_id, f)
            action, value = d.get("action"), d.get("value")
            if _CODES.search(f["label"]) and value:
                f["home"] = [_saved(page, forward, endpoint, job_id, q) for q in ("City", "Address Line 1", "Address Line 2")]
            if held := f["value"]:  # the site's or an earlier try's answer: only a saved one replaces it
                if action != "fill" or value in (None, "", []) or _same(held, value):
                    continue
                log.info("oracle_replaced", question=f["label"][:80])
            if action in ("fill", "review") and value not in (None, "", []):
                ok = _fill(page, f, value, pick)
                if not ok and f.get("home"):  # the city chosen hides the code: all three anew
                    _empty_place(page)
                    f = next(({**g, "options": f["options"], "home": f["home"]} for g in page.evaluate(_ROWS_JS, False)
                              if (g["group"], g["label"], g["kind"]) == (f["group"], f["label"], f["kind"])), f)
                    ok = _fill(page, f, value, pick)
                elif held and not ok:
                    ok = _fill(page, f, held, pick)
                if not ok:  # a choice lost to a redraw: once more, by the row's new place
                    time.sleep(0.8)
                    f = next(({**g, "options": g["options"] or f["options"], "home": f.get("home")} for g in page.evaluate(_ROWS_JS, False)
                              if (g["group"], g["label"], g["kind"]) == (f["group"], f["label"], f["kind"])), f)
                    ok = _fill(page, f, value, pick)
        except Exception as exc:  # noqa: BLE001 - one field never ends the job: it is asked
            log.info("oracle_field_failed", question=f["label"][:80], error=str(exc)[:200])
        log.info("oracle_field", question=f["label"][:80], kind=f["kind"], value=str(value)[:60], filled=ok, action=action)
        ask = {"question": f["label"], "answer": None, "type": ASK_TYPE[f["kind"]], "options": f["options"][:40],
               "all_options": f["options"], "section": f["group"]}
        if f["required"] and not ok and action != "skip":
            asks[f["label"]] = ask
        elif ok and action == "review":
            asks[f["label"]] = {**ask, "answer": value if isinstance(value, list) else str(value), "doubt": True}
    return list(asks.values())


def phone(page, number: str, country_code: str) -> None:
    """The number without its country code, which has a list of its own beside it: with it the site says
    "Enter a valid number" (KPMG, 2026-12-26)."""
    code, digits = re.sub(r"\D", "", country_code), re.sub(r"\D", "", number)
    if code and digits.startswith(code) and len(digits) > 10:
        digits = digits[len(code):]
    for box in page.locator(".input-row input[type=tel]:visible").all():
        own = box.evaluate("e => [...e.closest('.input-row').querySelectorAll('input[role=combobox]')].map((x) => x.value).join('')")
        if digits and re.sub(r"\D", "", own) == code and re.sub(r"\D", "", box.input_value()) != digits:
            box.fill("")
            box.press_sequentially(digits, delay=40)
            box.press("Tab")


_ID_BLOCK = ".apply-flow-block--personal-identifying-information"
_ID_ADD = re.compile(r"^\s*add national identifier\s*$", re.I)


_TILE = "[data-profile-item-tile]"
_ENTRY_JS = """() => { const vis = (e) => !!(e.offsetWidth || e.offsetHeight);
  document.querySelectorAll('[data-jab-entry]').forEach((e) => e.removeAttribute('data-jab-entry'));
  const cancel = [...document.querySelectorAll('button')].reverse().find((b) => vis(b) && /^\\s*cancel\\s*$/i.test(b.textContent));
  for (let e = cancel && cancel.parentElement; e && e !== document.body; e = e.parentElement)
    if (e.querySelector('.input-row')) { e.setAttribute('data-jab-entry', '1'); return true; }
  return false; }"""
#: Filled where the site leaves them optional; any other optional box of an entry stays empty.
_ENTRY_OPTIONAL = re.compile(r"^(job title|major|field of study|school( name)?|(start|end) date|current job|gpa|(employer )?country|reading|writing|speaking)( (level|proficiency))?$", re.I)


def misread(kind: str, said: str, name: str) -> bool:
    """An entry the site made from the resume that is not as the resume says: the operator's job with no title
    or dates (Pearson), or the degree once more under the school's initials (Photon: "UPES", another end date)."""
    said = re.sub(r"\s+", " ", said).strip()
    if kind == "license":  # no name, and the date it was given read as its last day (Photon)
        return bool(re.match(r"(other certification|unnamed licen[cs]e)\W*(valid through|$)", said, re.I))
    if name.lower() in said.lower():
        return bool(re.search(r"\bunnamed\b", said, re.I) or kind == "experience" and re.search(r"no date provided", said, re.I))
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name) if w.lower() not in ("of", "and", "the", "for")).upper()
    return kind == "education" and len(initials) > 2 and bool(re.search(rf"\b{initials}\b", said))


def _drop_misread(page, block, kind: str, name: str) -> None:
    for _ in range(12):
        tiles = block.locator(_TILE)
        bad = next((tiles.nth(i) for i in range(tiles.count()) if misread(kind, tiles.nth(i).text_content() or "", name)), None)
        if bad is None:
            return
        before = tiles.count()
        bad.click()  # a timeline shows Edit and Remove only once its entry is pressed
        time.sleep(1)
        bad.evaluate("e => (e.querySelector('[class*=delete-icon]') || {click() {}}).click()")
        time.sleep(1.5)
        log.info("oracle_entry_misread", kind=kind, name=name, removed=tiles.count() < before)
        if tiles.count() >= before:
            return


def entries(page, job_id: str, forward, endpoint: str, pick) -> list[str]:
    """The operator's job and degree, where the site has a history to fill (KPMG has them declare it is
    complete). One already listed is left. Returns what a required box of an entry had no answer for."""
    left: list[str] = []
    licences = _button(page, re.compile(r"^\s*add (license|certifi\w+)\s*$", re.I))
    if licences is not None:
        _drop_misread(page, licences.locator("xpath=ancestor::*[contains(@class,'apply-flow-block--')][1]"), "license", "")
    for kind, group, of in (("experience", "Work Experience 1", "Employer Name"), ("education", "Education 1", "School Name"), ("language", "Languages 1", "")):
        add = _button(page, re.compile(rf"^\s*add {kind}\s*$", re.I))
        if add is None:
            continue
        block = add.locator("xpath=ancestor::*[contains(@class,'apply-flow-block--')][1]")
        if kind == "language":  # only where one is demanded
            name = "language"
            if block.locator(_TILE).count() or not re.search(r"at least 1|required", block.inner_text() if block.count() else "", re.I) \
                    and not (block.count() and block.locator("[class*=title][class*=required], [class*=title] [class*=required]").count()):
                continue
        else:
            # The site's own reading of the resume, left broken ("Fields to fix: 1", Kotak): put right by a true entry.
            for _ in range(4):
                bad = block.locator("[data-profile-item-invalid=true]")
                if not bad.count():
                    break
                bad.first.evaluate("e => (e.querySelector('[class*=delete-icon]') || {click() {}}).click()")  # shown only on hover
                time.sleep(1)
            named = _match(page, forward, endpoint, job_id, {"kind": "text", "label": of, "options": [], "required": True, "group": group})
            name = str(named.get("value") or "")
            if name:
                _drop_misread(page, block, kind, name)
            here = add.evaluate("e => (e.closest('.apply-flow-block') || document.body).textContent")
            if not name or name.lower() in re.sub(r"\s+", " ", here).lower():
                continue
        add.click()
        end = time.monotonic() + 10
        while not page.evaluate(_ENTRY_JS) and time.monotonic() < end:
            time.sleep(0.3)
        missing = _entry(page, job_id, forward, endpoint, pick, group)
        form = page.locator("[data-jab-entry]")
        cancel = form.get_by_role("button", name=re.compile(r"^\s*cancel\s*$", re.I))
        form.get_by_role("button", name=re.compile(rf"^\s*(add {kind}|save|done)\s*$", re.I)).last.click()
        try:
            cancel.last.wait_for(state="hidden", timeout=8000)  # the box around it can stay (Cummins)
        except Exception:  # noqa: BLE001 - it wants something else: closed again, and said
            missing = missing or [f"{kind}: the site did not take the entry"]
            cancel.last.click()
        log.info("oracle_entry", kind=kind, name=name, missing=missing)
        left += missing
    return left


def _entry(page, job_id: str, forward, endpoint: str, pick, group: str) -> list[str]:
    """The open entry's boxes. "Current Job" goes first: it takes the end date away."""
    done: set[str] = set()
    missing: list[str] = []
    for _ in range(25):
        rows = [g for g in page.evaluate(_ROWS_JS, True) if g["label"] and g["label"] not in done and not g["disabled"]]
        f = next((g for g in rows if g["kind"] == "tick"), None) or next(iter(rows), None)
        if f is None:
            break
        done.add(f["label"])
        if f["value"] or not (f["required"] or _ENTRY_OPTIONAL.match(f["label"].strip(" *"))):
            continue
        row = page.locator(f"[data-jab-ora='{f['i']}']").first
        if f["kind"] == "list":
            box = row.locator("input[role=combobox]").first
            f["options"] = _options(page, box)
            box.press("Escape")
        d = _match(page, forward, endpoint, job_id, {**f, "label": re.sub(r"^employer (?=country|city|state)", "", f["label"], flags=re.I), "group": group})
        value, ok = d.get("value"), False
        if d.get("action") in ("fill", "review") and value not in (None, "", []):
            if f["kind"] == "tick":
                ok = value is not True or _tick(row.locator("input[type=checkbox]").first)
            elif f["kind"] == "text":
                box = row.locator("input:visible, textarea:visible").first
                box.fill(str(value))
                box.press("Tab")
                ok = bool(box.input_value())
            else:
                ok = _fill(page, f, value, pick, own=True)
        log.info("oracle_field", question=f"{group}: {f['label']}"[:80], kind=f["kind"], value=str(value)[:60], filled=ok, action=d.get("action"), **({} if ok or f["kind"] == "text" else {"options": f["options"][:40]}))
        if f["required"] and not ok:
            missing.append(f"{group}: {f['label']}")
    return missing


_AADHAAR, _PAN = re.compile(r"aadha?ar", re.I), re.compile(r"\bpan\b|permanent account number", re.I)


def wanted_documents(said: str, offered: list[str]) -> list[str]:
    """Which of the offered documents to give (operator, 2026-12-26): the ones the site names, both if
    it names both; the Aadhaar when it does not say which."""
    if not offered:
        return ["National ID"]
    named = [o for o in offered if any(d.search(o) and d.search(said) for d in (_AADHAAR, _PAN))]
    return named or [o for o in offered if _AADHAAR.search(o)] or [o for o in offered if _PAN.search(o)] or offered


def identity(page, job_id: str, forward, endpoint: str) -> list[str]:
    """The identity documents, only where the site says one is required (Zensar, 2026-12-26: "your
    application cannot be processed without it"). Returns the documents it asks for when none of the
    operator's saved ones is among them. The numbers are never logged."""
    block = page.locator(_ID_BLOCK).locator("visible=true")
    if not block.count() or not re.search(r"national identifier is required", block.first.text_content() or "", re.I):
        return []
    block, box = block.first, page.locator("input[name=nationalId]").first
    said = block.evaluate("e => { const c = e.cloneNode(true); c.querySelectorAll('button, [class*=\"profile-item\"]').forEach((x) => x.remove()); return c.textContent; }")

    def opened() -> list[str]:
        if not box.count() or not box.is_visible():
            block.get_by_role("button", name=_ID_ADD).first.click()
            box.wait_for(state="visible", timeout=10000)
        kinds = block.locator("input[name=nationalIdtype]")
        if kinds.count() and kinds.first.is_visible():
            return _options(page, kinds.first)
        return [re.sub(r"\s+", " ", t).strip() for t in block.locator("[role=radio]").all_inner_texts()]

    offered = opened()
    given: list[str] = []
    for name in wanted_documents(said, offered):
        if given:
            opened()
        d = _match(page, forward, endpoint, job_id, {"kind": "text", "label": name, "options": [], "required": True, "group": ""})
        value = str(d.get("value") or "").strip()
        # Only a saved answer for this very document: never a guess, nor a "Yes".
        if d.get("action") != "fill" or not str(d.get("source") or "").startswith("answers:") or not re.search(r"\d{4}", value):
            continue
        kinds = block.locator("input[name=nationalIdtype]")
        if kinds.count() and kinds.first.is_visible():
            _options(page, kinds.first)
            if not _pick(page, kinds.first, name):
                break
        elif offered:
            block.locator("[role=radio]").filter(has_text=name).first.click()
        box.click()
        box.fill("")
        box.press_sequentially(value, delay=40)
        block.get_by_role("button", name=_ID_ADD).last.click()
        try:
            box.wait_for(state="hidden", timeout=10000)
        except Exception:  # noqa: BLE001 - it says what is wrong with it: held for the operator
            break
        given.append(name)
    if given and box.count() and box.is_visible():  # opened for a document that is not saved
        cancel = block.get_by_role("button", name=re.compile(r"^\s*cancel\s*$", re.I))
        if cancel.count():
            cancel.first.click()
    log.info("oracle_identity", asked=offered, given=given)
    return [] if given else (offered or ["National ID"])


_ANSWERS_JS = """() => { """ + _WHOLE_JS + """ const vis = (e) => !!(e.offsetWidth || e.offsetHeight), tx = (e) => ((e && e.textContent) || '').replace(/\\s+/g, ' ').trim(), out = [];
  document.querySelectorAll('.input-row, [class~="profile-item-tile"], .apply-flow-profile-item-tile, input[type=radio]:checked').forEach((r) => {
    if (!vis(r) && r.type !== 'radio') return;
    if (r.type === 'radio') { if (!r.closest('.input-row')) out.push(tx(r.closest('fieldset') && r.closest('fieldset').querySelector('legend')) + ': ' + tx(r.labels && r.labels[0])); return; }
    if (!r.matches('.input-row')) { out.push('Entry: ' + tx(r).slice(0, 200)); return; }
    if (r.querySelector('.input-row')) return;
    const l = r.querySelector('.input-row__label'), name = tx(l && (l.querySelector('.input-row__linebreak') || l)) || r.getAttribute('aria-label') || '';
    const box = r.querySelector('input[type=checkbox]');
    const said = [...r.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=file]), textarea, select')].map((x) => x.value).filter(Boolean)
      .concat([...r.querySelectorAll('.cx-select-pill-section--selected, .cx-multi-select-pill__value-text')].map(tx), [...r.querySelectorAll('input[type=radio]:checked')].map((x) => tx(x.labels && x.labels[0]))).join(' ');
    out.push((whole(r, name) || tx(r).slice(0, 160)) + ': ' + (box && !said ? (box.checked ? 'ticked' : 'not ticked') : said || '(empty)')); });
  return out; }"""


def answers(page) -> list[str]:
    """Every box on this step with what it holds, for the record of what was sent."""
    try:
        return page.evaluate(_ANSWERS_JS)
    except Exception:  # noqa: BLE001 - the record only
        return []


# --- the résumé -------------------------------------------------------------------------------------

_RESUME_JS = """() => { const f = [...document.querySelectorAll('input[type=file]')].find((e) => {
    const said = [(e.labels && e.labels[0] && e.labels[0].textContent) || '', e.getAttribute('aria-label') || '', (e.closest('label, [class*=attachment-upload], [class*=file-upload]') || {}).textContent || ''].join(' ');
    return /resume|r\\u00e9sum\\u00e9|\\bcv\\b/i.test(said) && !/cover letter/i.test((e.labels && e.labels[0] && e.labels[0].textContent) || e.getAttribute('aria-label') || ''); });
  if (f) f.setAttribute('data-jab-resume', '1'); return !!f; }"""


def resume_box(page) -> str | None:
    """The résumé's own upload box on this step, as a selector (never the cover letter's). One kept
    from an earlier application is taken out first: it is another job's."""
    old = page.get_by_role("button", name=re.compile(r"^\s*remove (resume|r\u00e9sum\u00e9|cv)\s*$", re.I))
    if old.count() and old.first.is_visible():
        old.first.click()
        time.sleep(1.5)
        sure = page.locator("[role=dialog]:visible, [role=alertdialog]:visible").get_by_role("button", name=re.compile(r"^\s*(yes|remove|ok|delete)", re.I))
        if sure.count():
            sure.first.click()
            time.sleep(1.5)
    return "[data-jab-resume]" if page.evaluate(_RESUME_JS) else None


@contextmanager
def upload_saved(page, filename: str, wait_s: float = 25):
    """Whether the site took the file: its own answer that it saved it (Zensar's first page never shows
    the name), or the name listed on the page. Asked after the upload."""
    replies: list[int] = []

    def heard(r) -> None:
        if r.request.method == "POST" and "/attachments" in r.url.lower():
            replies.append(r.status)

    def saved() -> bool:
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            if replies:
                return 200 <= replies[-1] < 300
            if filename.lower() in (page.locator("body").inner_text() or "").lower():
                return True
            page.wait_for_timeout(400)  # lets the replies in
        return False

    result: list[bool] = []
    page.on("response", heard)
    try:
        yield lambda: result[0]
        result.append(saved())
    finally:
        page.remove_listener("response", heard)
