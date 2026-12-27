"""Fill any box on any site (#444): by what it does when it is used, not by how it was built.

A box is clicked and what is new on the screen says what it is: a run of short texts is a list, the
numbers of a month under a month's name are a calendar, nothing is a plain text box. The answer is
put in the way that fits, and the box is read again: only one that shows the answer counts as filled.
No site's or library's own names are used here. What to answer is decided elsewhere.
"""

from __future__ import annotations

import re
import time
from datetime import date

import structlog

log = structlog.get_logger(__name__)

_JS = r"""(() => { if (window.__jf) return; const J = window.__jf = {}; let seen = new WeakSet(), marks = 0; const asked = {};
const all = (r = document, out = []) => { for (const e of r.querySelectorAll('*')) { out.push(e); if (e.shadowRoot) all(e.shadowRoot, out); } return out; };
const up = (e) => e.parentElement || (e.getRootNode().host || null);
let cut = new Map();
// Hidden by being cut away, itself or by what holds it: there for the page's program, not for the eye.
const clipped = (e) => { if (!e) return false; if (!cut.has(e)) { const s = getComputedStyle(e); cut.set(e, (s.clip !== 'auto' && /^rect\((0(px)?|1px)[, ]+(0(px)?|1px)[, ]+(0(px)?|1px)[, ]+(0(px)?|1px)\)$/.test(s.clip) && s.position !== 'static') || /^inset\((50|100)%/.test(s.clipPath) || clipped(up(e))); } return cut.get(e); };
const vis = (e) => { const b = e.getBoundingClientRect(); return b.width > 1 && b.height > 1 && (!e.checkVisibility || e.checkVisibility({opacityProperty: true, visibilityProperty: true})) && !clipped(e); };
const tx = (e) => ((e && (e.innerText ?? e.textContent)) || '').replace(/\s+/g, ' ').trim();
const mark = (e) => { if (!e.hasAttribute('data-jf')) e.setAttribute('data-jf', String(++marks)); return e.getAttribute('data-jf'); };
const byIds = (e, a) => (e.getAttribute(a) || '').split(/\s+/).filter(Boolean).map((i) => { const x = e.getRootNode().getElementById ? e.getRootNode().getElementById(i) : null; return x && x !== e && !x.contains(e) && !e.contains(x) ? tx(x) : ''; }).filter(Boolean).join(' ');
const NAT = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]),select,textarea';
const ROLE = '[role=combobox],[role=radio],[role=checkbox],[role=switch],[role=textbox],[role=spinbutton],[role=listbox],[contenteditable=true],[aria-haspopup]:not(a)';
const ASK = /^(-+ ?)?(please )?(select|choose|pick|search|type|start typing)\b|^-+$|^\W*(dd|mm|yyyy)\b/i;
// A box's own "Select..." is no question.
const HINT = /^\W*((please )?(select|choose|pick|search|type)( (one|an?|your|the|from|here|to|option|item|value|date|answer|list|search))*|dd\W*mm\W*yyyy|mm\W*dd\W*yyyy|yyyy\W*mm\W*dd|combo ?box|drop ?down|list ?box|(open|toggle)( menu)?|(date|calendar)( ?picker)?)?\W*$/i;
const FURN = 'nav,header,footer,[role=navigation],[role=banner],[role=contentinfo],[role=dialog][aria-label*=cookie i]';
const isBox = (e) => { if (e.matches(NAT) || e.matches(ROLE)) return true;
  if (e.matches('label,option,li,form,body')) return false;
  if (e.tabIndex >= 0 && !e.matches('a[href],button') && [...e.querySelectorAll('select,input')].some((x) => !choice(x) && x.type !== 'file') && ![...e.querySelectorAll(NAT + ',' + ROLE)].some((x) => vis(x) && x.tagName !== 'SELECT')) return true;
  if (!tx(e) || tx(e).length > 80) return false;
  const own = e.tabIndex >= 0 || (getComputedStyle(e).cursor === 'pointer' && up(e) && getComputedStyle(up(e)).cursor !== 'pointer');
  return own && ASK.test(tx(e)); };
const choice = (e) => ['radio', 'checkbox'].includes(e.type) || ['radio', 'checkbox', 'switch'].includes(e.getAttribute('role'));
// A native choice is often drawn by something else, itself hidden: its label is what is seen.
const seenAs = (e) => vis(e) ? e : choice(e) ? [...(e.labels || []), up(e)].find((x) => x && vis(x)) : e.type === 'file' ? e : null;
const aboves = (e, stop) => { for (let n = e, i = 0; n && i < 7; n = up(n), i++) { for (let p = n.previousElementSibling; p; p = p.previousElementSibling) {
    if (p.matches('script,style')) continue; if ([...p.querySelectorAll(NAT + ',' + ROLE)].some((x) => vis(x)) || (p.matches(NAT) && vis(p))) return ''; const t = tx(p); if (t && !HINT.test(t)) return t.slice(0, 600); }
    const own = up(n) && [...up(n).childNodes].filter((c) => c.nodeType === 3 && (c.compareDocumentPosition(n) & 4)).map((c) => c.textContent).join(' ').replace(/\s+/g, ' ').trim(); if (own && !HINT.test(own)) return own.slice(0, 600); if (stop && n === stop) break; } return ''; };
const hiddenTwin = (e) => { for (let n = e, i = 0; n && i < 4; n = up(n), i++) for (const s of [n.previousElementSibling, n.nextElementSibling, ...n.querySelectorAll('select,input')]) if (s && s !== e && s.matches('select,input') && !vis(s) && s.labels && s.labels.length) return tx(s.labels[0]); return ''; };
const labelled = (e) => [byIds(e, 'aria-labelledby'), e.labels && e.labels.length ? [...e.labels].map(tx).filter(Boolean).join(' ') : '', (e.getAttribute('aria-label') || '').trim()].find((s) => s && !HINT.test(s)) || '';
const groupOf = (e) => { for (let n = up(e), i = 0; n && i < 8; n = up(n), i++) if (n.matches('fieldset,[role=radiogroup],[role=group]')) return n;
  const same = (x) => x.name && x.name === e.name && x.type === e.type; let n = e; if (e.name) while (up(n) && !(all(n).filter(same).length > 1 && all(n).filter(same).length === all(document).filter(same).length)) n = up(n);
  if (n !== e && up(n)) return n; for (n = up(e); n && n !== document.body; n = up(n)) if (all(n).filter((x) => x !== e && choice(x) && (x.type || x.getAttribute('role')) === (e.type || e.getAttribute('role'))).length) return n; return up(e); };
const groupName = (g) => { const l = g.querySelector(':scope > legend'); return tx(l) || byIds(g, 'aria-labelledby') || g.getAttribute('aria-label') || aboves(g) || ''; };
const optText = (e) => { const l = labelled(e) || tx(e); if (l) return l; const n = e.nextSibling; return ((n && n.textContent) || '').replace(/\s+/g, ' ').trim() || tx(up(e)); };
const trap = (e) => e.tabIndex < 0 && e.getAttribute('aria-hidden') === 'true' && !choice(e) || (() => { const b = e.getBoundingClientRect(); return b.right < 0 || b.bottom + scrollY < 0; })();
const region = (e) => { let n = e; for (let i = 0; i < 4 && up(n); i++) { const p = up(n); if (p.matches('form,body,fieldset') || [...p.querySelectorAll(NAT + ',' + ROLE)].some((x) => x !== e && !e.contains(x) && !x.contains(e) && vis(x) && !n.contains(x)) || [...p.children].some((c) => c !== n && c.matches('label,legend') && vis(c)) || (asked[e.getAttribute('data-jf')] && tx(p).includes(asked[e.getAttribute('data-jf')]) && !tx(n).includes(asked[e.getAttribute('data-jf')]))) break; n = p; } return n; };
J.read = () => { cut = new Map(); const out = [], groups = new Map(), took = [];
  for (const e of all()) { if (!isBox(e) || e.disabled || e.getAttribute('aria-disabled') === 'true' || e.closest(FURN)) continue; const s = seenAs(e); if (!s || trap(e)) continue;
    if (took.some((t) => t.contains(e)) && !choice(e)) continue;
    if (choice(e)) { const g = groupOf(e); if (!groups.has(g)) { const o = {id: mark(g), kind: 'choice', els: [], options: [], checked: []}; groups.set(g, o); out.push([g, o]); }
      const o = groups.get(g); o.many = (e.type || e.getAttribute('role')) !== 'radio'; o.els.push(mark(e)); o.options.push(optText(e)); if (e.checked || e.getAttribute('aria-checked') === 'true') o.checked.push(optText(e)); o.req = o.req || e.required || e.getAttribute('aria-required') === 'true'; continue; }
    if (!e.matches(NAT)) took.push(e);
    out.push([e, {id: mark(e), kind: e.tagName === 'SELECT' ? 'select' : e.type === 'file' ? 'file' : 'box', type: (e.type || '').toLowerCase(), many: !!e.multiple || e.getAttribute('aria-multiselectable') === 'true',
      options: e.tagName === 'SELECT' ? [...e.options].map(tx) : [], placeholder: e.placeholder || (e.matches(NAT) ? '' : tx(e)), req: e.required || e.getAttribute('aria-required') === 'true'}]); }
  return out.map(([e, o]) => { if (o.kind === 'choice') { o.question = o.els.length === 1 && !groupName(e) ? o.options[0] : groupName(e); } else { o.question = labelled(e) || hiddenTwin(e) || aboves(e) || o.placeholder; asked[o.id] = o.question;
      const g = e.closest('fieldset,[role=group]'); o.section = g ? groupName(g) : ''; }
    o.required = !!o.req || /[*✱]\s*$|\brequired\b/i.test(o.question); delete o.req; if (o.kind !== 'choice') o.value = J.shown(o.id); return o; }); };
const get = J.get = (id) => all().find((e) => e.getAttribute('data-jf') === id) || null;
J.shown = (id) => { const e = get(id); if (!e) return ''; if (e.tagName === 'SELECT') return [...e.selectedOptions].map(tx).join('; ');
  const r = region(e), val = 'value' in e && e.tagName !== 'BUTTON' ? e.value || '' : '', said = r.cloneNode ? [...all(r)].filter((x) => vis(x) && !x.children.length && !x.closest('[role=option],[role=listbox],label')).map(tx) : [];
  if (!all(r).length) said.push(tx(r)); for (const x of all(r)) if (x !== e && x.matches('input:not([type=checkbox]):not([type=radio]):not([type=hidden]),textarea') && vis(x) && x.value) said.push(x.value);  // the frame around the real box
  return [val, ...said].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim(); };
J.remember = () => { cut = new Map(); seen = new WeakSet(all().filter(vis)); };
const MON = 'jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec';
J.fresh = (id) => { cut = new Map(); const box = id && get(id), own = box && region(box);
  const f = all().filter((e) => !seen.has(e) && vis(e) && e !== box); if (!f.length) return {kind: 'none', n: 0};
  const set = new Set(f), leaf = f.filter((e) => ![...e.children].some((c) => set.has(c) && tx(c)));
  const days = leaf.filter((e) => /^\d{1,2}$/.test(tx(e))), nums = new Set(days.map((e) => +tx(e)));
  if (days.length >= 28 && Array.from({length: 28}, (_, i) => i + 1).every((d) => nums.has(d))) { let pop = days[0]; while (up(pop) && !days.every((d) => pop.contains(d))) pop = up(pop);
    for (let i = 0; i < 4 && up(pop) && !J.month(pop) && up(pop) !== document.body; i++) pop = up(pop);
    while (up(pop) && set.has(up(pop)) && up(pop) !== box && !(box && up(pop).contains(box))) pop = up(pop);  // its arrows can lie beside the month
    if (J.month(pop)) return {kind: 'calendar', id: mark(pop), n: days.length}; }
  let items = f.filter((e) => e.matches('[role=option],[role=menuitem],[role=menuitemradio],[role=menuitemcheckbox],[role=treeitem],option') && tx(e));
  if (!items.length) { const by = new Map(); for (const e of f) { const p = up(e), t = tx(e); if (!p || !t || t.length > 200) continue; if (!by.has(p)) by.set(p, []); by.get(p).push(e); }
    const good = [...by.values()].filter((l) => l.length > 1 && new Set(l.map((e) => e.tagName)).size === 1); good.sort((a, b) => b.length - a.length); items = good[0] || []; }
  return items.length ? {kind: 'list', n: items.length, items: items.map((e) => ({id: mark(e), text: tx(e)}))} : {kind: 'other', n: f.length}; };
J.month = (pop) => { const parts = [...all(pop)].filter((e) => vis(e) || e.tagName === 'OPTION'), said = []; for (const e of all(pop)) { if (e.tagName === 'SELECT' && vis(e)) said.push(tx(e.selectedOptions[0])); else if (e.tagName === 'INPUT' && vis(e)) said.push(e.value); else if (vis(e) && !e.closest('select')) for (const c of e.childNodes) if (c.nodeType === 3) said.push(c.textContent); }
  const t = said.join(' ').replace(/\s+/g, ' '), m = t.match(new RegExp('\\b(' + MON + ')[a-z]*\\b', 'i')), y = t.match(/\b(19|20)\d\d\b/), s = !y && t.match(new RegExp('\\b(?:' + MON + ')[a-z]*\\W{1,3}(\\d\\d)\\b', 'i')); return m && (y || s) ? [y ? +y[0] : 2000 + +s[1], MON.split('|').indexOf(m[1].toLowerCase()) + 1] : null; };
J.monthOf = (id) => { const p = get(id); return p ? J.month(p) : null; };
J.steps = (id) => { cut = new Map(); const n = {}, p = get(id); return p ? all(p).filter((e) => vis(e) && !e.matches('select,input') && (e.matches('button,a,[role=button],[tabindex]') || getComputedStyle(e).cursor === 'pointer') && !/^\d+$/.test(tx(e)) && !/today|clear|now|^ok$|apply|cancel/i.test(tx(e)) && !new RegExp('\\b(' + MON + ')[a-z]*\\W+(19|20)?\\d\\d|^\\W*(' + MON + ')[a-z]*\\W*$|^\\W*(19|20)\\d\\d\\W*$', 'i').test(tx(e))
  && !all(e).some((c) => /^\d{1,2}$/.test(tx(c)))).filter((e, i, l) => !l.some((o) => o !== e && o.contains(e))).map((e) => { const s = [e.tagName, e.getAttribute('class'), e.getAttribute('aria-label') || e.title || tx(e)].join('|'); n[s] = (n[s] || 0) + 1; return {id: mark(e), sig: s + '|' + n[s]}; }) : []; };
J.selects = (id) => { const p = get(id); return p ? all(p).filter((e) => e.tagName === 'SELECT' && vis(e)).map((e) => ({id: mark(e), options: [...e.options].map(tx)})) : []; };
J.day = (id, d) => { const p = get(id); if (!p) return null; const set = all(p).filter((e) => vis(e) && /^\d{1,2}$/.test(tx(e)) && ![...e.children].some((c) => tx(c) === tx(e))); let on = false;
  for (const e of set) { const n = +tx(e); if (n === 1) { if (on) break; on = true; } if (on && n === d) return mark(e); } return null; };
})()"""

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")


def norm(text) -> str:
    return re.sub(r"[^a-z0-9+#]+", " ", str(text or "").lower()).strip()


def _js(page, code: str, *args):
    page.evaluate(_JS)
    return page.evaluate(code, list(args))


def _at(page, mark: str):
    return page.locator(f"[data-jf='{mark}']").first


def read(page) -> list[dict]:
    """Every box on the page, in order: question, kind (box, select, choice, file), options, required, value."""
    return _js(page, "() => window.__jf.read()")


def _press(page, mark: str) -> None:
    el = _at(page, mark)
    try:
        el.scroll_into_view_if_needed(timeout=1500)
        el.click(timeout=2000)
    except Exception:  # noqa: BLE001 - something of the widget's own lies over it: pressed where it is drawn
        box = el.bounding_box(timeout=1000) if el.count() else None
        if box:
            page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def _appeared(page, mark: str, wait_s: float = 1.5) -> dict:
    """What is on the screen since ``remember``, once it has stopped changing."""
    end, last = time.monotonic() + wait_s, None
    while time.monotonic() < end:
        now = _js(page, "([m]) => window.__jf.fresh(m)", mark)
        if now["kind"] in ("list", "calendar") and last and (now["kind"], now["n"]) == (last["kind"], last["n"]):
            return now
        last = now
        time.sleep(0.12)
    return last or {"kind": "none", "n": 0}


def probe(page, mark: str) -> dict:
    """Use the box and see what comes: {"kind": "list"/"calendar"/"other"/"none", ...}. Left open."""
    _js(page, "() => window.__jf.remember()")
    _press(page, mark)
    got = _appeared(page, mark)
    if got["kind"] not in ("list", "calendar"):
        page.keyboard.press("ArrowDown")
        again = _appeared(page, mark, 0.8)
        got = again if again["kind"] in ("list", "calendar") else got
    return got


def _shut(page) -> None:
    page.keyboard.press("Escape")
    time.sleep(0.15)


def shows(page, mark: str, want: str) -> bool:
    said = norm(_js(page, "([m]) => window.__jf.shown(m)", mark))
    return bool(norm(want)) and f" {norm(want)} " in f" {said} "


def _choose(items: list[dict], want: str) -> dict | None:
    """The option that is the answer: its exact words; else the only one that starts with or holds them."""
    w = norm(want)
    exact = [i for i in items if norm(i["text"]) == w]
    if exact:
        return exact[0]
    for test in (lambda t: t.startswith(w + " "), lambda t: f" {w} " in f" {t} "):
        some = [i for i in items if test(norm(i["text"]))]
        if len({norm(i["text"]) for i in some}) == 1:
            return some[0]
    return None


def _typable(page, mark: str) -> bool:
    """The box, or what has the focus once it is open (a search box inside the list), takes typing."""
    return bool(page.evaluate("() => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;"
                              " return !!a && !a.readOnly && (a.matches('input:not([type=checkbox]):not([type=radio]), textarea') || a.isContentEditable); }"))


def _pick(page, mark: str, got: dict, want: str) -> bool:
    hit = _choose(got["items"], want) if got["kind"] == "list" else None
    if hit is None and _typable(page, mark):
        page.keyboard.type(want[:40], delay=25)
        time.sleep(0.4)
        end = time.monotonic() + 4  # a list fetched for what is typed
        while hit is None and time.monotonic() < end:
            got = _appeared(page, mark, 0.6)
            hit = _choose(got["items"], want) if got["kind"] == "list" else None
    for _ in range(40):  # a long list draws only the rows in view
        if hit is not None or got["kind"] != "list" or not got["items"]:
            break
        before = [i["text"] for i in got["items"]]
        _at(page, got["items"][-1]["id"]).evaluate("e => { let p = e; while (p && p.scrollHeight <= p.clientHeight + 2) p = p.parentElement; if (p) p.scrollTop += Math.max(60, p.clientHeight * .8); }")
        time.sleep(0.15)
        got = _js(page, "([m]) => window.__jf.fresh(m)", mark)
        if [i["text"] for i in got.get("items", [])] == before:
            break
        hit = _choose(got["items"], want) if got["kind"] == "list" else None
    if hit is None:
        return False
    _press(page, hit["id"])
    time.sleep(0.3)
    return shows(page, mark, hit["text"]) or shows(page, mark, want)


def as_date(want) -> date | None:
    m = re.fullmatch(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*", str(want or ""))
    return date(*map(int, m.groups())) if m else None


def _date_shown(page, mark: str, d: date, picked: bool = False) -> bool:
    """``picked``: chosen on a calendar, so 05/04 is that day whichever way round it is written."""
    said = str(_js(page, "([m]) => window.__jf.shown(m)", mark)).lower()
    nums = [int(n) for n in re.findall(r"\d+", said)]
    named = re.search(r"\b(" + "|".join(m[:3] for m in _MONTHS) + r")", said)
    month_ok = _MONTHS[d.month - 1][:3] == named.group(1) if named else d.month in nums
    if named is None and not picked and d.day != d.month and d.day <= 12:  # 05/04: which is the day? the box's own format says
        order = _order(page, mark)
        if order and len(nums) >= 3:
            return [nums[order.index(k)] for k in "dmy"] in ([d.day, d.month, d.year], [d.day, d.month, d.year % 100])
        return False if order is None else month_ok and d.day in nums
    return month_ok and d.day in nums and (d.year in nums or d.year % 100 in nums)


def _format(page, mark: str) -> str:
    return _at(page, mark).evaluate("e => [e.placeholder, e.getAttribute('aria-label'), e.title, e.getAttribute('aria-placeholder'), e.parentElement && e.parentElement.innerText, e.getAttribute('data-date-format')].filter(Boolean).join(' ')")


def _order(page, mark: str) -> str | None:
    m = re.search(r"\b(d{1,2}|m{1,3}|y{2,4})[^a-z0-9]{1,3}(d{1,2}|m{1,3}|y{2,4})[^a-z0-9]{1,3}(d{1,2}|m{1,3}|y{2,4})\b", _format(page, mark), re.I)
    o = "".join(g[0].lower() for g in m.groups()) if m else ""
    return o if sorted(o) == ["d", "m", "y"] else None


def _calendar(page, mark: str, pop: str, d: date) -> bool:
    """To the month by the calendar's own controls (which way each one moves is tried, not known), then
    the day. Many draw themselves anew at every press, so a control is known by its looks, not its mark."""
    want = d.year * 12 + d.month - 1

    def here() -> str:
        if not _js(page, "([p]) => !!window.__jf.get(p)", pop):
            got = _js(page, "([m]) => window.__jf.fresh(m)", mark)
            return got["id"] if got["kind"] == "calendar" else pop
        return pop

    def at():
        m = _js(page, "([p]) => window.__jf.monthOf(p)", here())
        return m[0] * 12 + m[1] - 1 if m else None

    def steps():
        return _js(page, "([p]) => window.__jf.steps(p)", here())

    def press(sig: str, was) -> int | None:
        there = next((s["id"] for s in steps() if s["sig"] == sig), None)
        if there is None:
            return was
        _press(page, there)
        for _ in range(12):
            if at() != was:
                break
            time.sleep(0.05)
        return at()

    for n in range(len(_js(page, "([p]) => window.__jf.selects(p)", here()))):
        lists = _js(page, "([p]) => window.__jf.selects(p)", here())
        names = [norm(o) for o in lists[n]["options"]] if n < len(lists) else []
        if str(d.year) in names:
            _at(page, lists[n]["id"]).select_option(index=names.index(str(d.year)), timeout=2000)
        elif len(names) == 12:
            _at(page, lists[n]["id"]).select_option(index=d.month - 1, timeout=2000)
        time.sleep(0.2)
    moves: dict[str, int] = {}
    tried: set[str] = set()
    now = at()
    while now is not None and now != want and len(tried) < 12:  # pointing at one can reveal others
        sig = next((s["sig"] for s in steps() if s["sig"] not in tried), None)
        if sig is None:
            break
        tried.add(sig)
        after = press(sig, now)
        if after is not None and after != now:
            moves[sig] = after - now
        now = after
    for _ in range(400):
        now = at()
        if now is None or now == want:
            break
        fit = [s for s, by in moves.items() if by * (want - now) > 0 and abs(by) <= abs(want - now)]
        if not fit or press(max(fit, key=lambda s: abs(moves[s])), now) == now:
            break
    if at() != want:
        return False
    time.sleep(0.3)  # a month that slides in
    cell = _js(page, "([p, n]) => window.__jf.day(p, n)", here(), d.day)
    if cell is None:
        return False
    _press(page, cell)
    time.sleep(0.3)
    return _date_shown(page, mark, d, picked=True)


def _type(page, mark: str, text: str, keys: bool) -> None:
    el = _at(page, mark)
    if keys:
        el.click(timeout=2000)
        page.keyboard.press("Control+a")
        page.keyboard.press("Delete")
        page.keyboard.type(text, delay=20)
    else:
        el.fill(text, timeout=2000)


def _fill_date(page, box: dict, d: date) -> bool:
    mark = box["id"]
    if box.get("type") == "date":
        _at(page, mark).fill(d.isoformat())
        return _at(page, mark).input_value() == d.isoformat()
    got = probe(page, mark)
    if got["kind"] == "calendar" and _calendar(page, mark, got["id"], d):
        return True
    _shut(page)
    order = _order(page, mark)
    sep = (re.search(r"[a-z]([^a-z0-9])[a-z]", _format(page, mark), re.I) or [None, "/"])[1]
    if order is None:
        return False  # typed in an order that is not said, 05/04 could be another day
    parts = {"d": f"{d.day:02}", "m": f"{d.month:02}", "y": str(d.year)}
    for text in (sep.join(parts[k] for k in order), "".join(parts[k] for k in order)):
        try:
            _type(page, mark, text, True)
            page.keyboard.press("Tab")
            time.sleep(0.3)
            if _date_shown(page, mark, d):
                return True
        except Exception:  # noqa: BLE001 - it takes no typing
            break
    return False


def fill(page, box: dict, want) -> bool:
    """``want`` (one answer, or a list of them) into this box; True only when the box then shows it.
    A try that fails leaves no other answer behind in a box that can be emptied."""
    typed = box["kind"] == "box" and _at(page, box["id"]).evaluate("e => 'value' in e && e.tagName !== 'BUTTON'")
    was = _at(page, box["id"]).input_value() if typed else None
    if _fill(page, box, want):
        return True
    if typed:
        try:
            _shut(page)
            if _at(page, box["id"]).input_value() != was:
                _type(page, box["id"], was or "", False)
                page.keyboard.press("Tab")
                log.info("filler_put_back", question=box["question"][:80])
        except Exception:  # noqa: BLE001 - it takes no typing: the job is held by its failed box
            pass
    return False


def _fill(page, box: dict, want) -> bool:
    mark, answers = box["id"], [str(w) for w in (want if isinstance(want, list) else [want])]
    if box["kind"] == "choice":
        return _fill_choice(page, box, answers)
    if box["kind"] == "select":
        idx = [box["options"].index(h["text"]) for w in answers if (h := _choose([{"text": o} for o in box["options"]], w))]
        if len(idx) != len(answers):
            return False
        _at(page, mark).select_option(index=idx)
        return all(shows(page, mark, box["options"][i]) for i in idx)
    if box["kind"] == "file":
        return False
    d = as_date(answers[0]) if len(answers) == 1 else None
    if d:
        return _fill_date(page, box, d)
    for n, w in enumerate(answers):
        got = probe(page, mark)
        if got["kind"] == "list" or not _typable(page, mark):
            ok = _pick(page, mark, got, w)
            if not ok:
                _shut(page)
                return False
            continue
        if n or len(answers) > 1:
            ok = _pick(page, mark, got, w)
        else:
            ok = False
            for keys in (False, True):
                _js(page, "() => window.__jf.remember()")
                try:
                    _type(page, mark, w, keys)
                except Exception:  # noqa: BLE001 - it does not take text this way
                    continue
                got = _appeared(page, mark, 0.7)
                if got["kind"] == "list":  # suggestions: one of them is the answer, not the typed words
                    ok = _pick(page, mark, got, w)
                else:
                    page.keyboard.press("Tab")
                    time.sleep(0.15)
                    ok = shows(page, mark, w)
                if ok:
                    break
        if not ok:
            return False
    _shut(page)
    return all(shows(page, mark, w) for w in answers)


def _fill_choice(page, box: dict, answers: list[str]) -> bool:
    items = [{"id": m, "text": t} for m, t in zip(box["els"], box["options"], strict=True)]
    hits = [_choose(items, w) for w in answers]
    if len(items) == 1 and hits == [None] and norm(answers[0]) in ("yes", "true"):
        hits = items
    if None in hits:
        return False
    on = "e => e.checked === true || e.getAttribute('aria-checked') === 'true'"
    wanted = {h["id"] for h in hits}
    for item in items:
        el = _at(page, item["id"])
        if el.evaluate(on) == (item["id"] in wanted) or (item["id"] not in wanted and not box.get("many")):
            continue
        for way in (lambda e=el: e.click(timeout=1200), lambda e=el: e.evaluate("e => ((e.labels && e.labels[0]) || e).click()"), lambda e=el: e.press("Space")):
            try:
                way()
            except Exception:  # noqa: BLE001 - drawn by its label: the next way
                pass
            time.sleep(0.15)
            if el.evaluate(on) == (item["id"] in wanted):
                break
    return all(_at(page, i["id"]).evaluate(on) == (i["id"] in wanted) for i in items)
