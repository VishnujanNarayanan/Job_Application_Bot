"""One application on a company career site, in the ATS bot's Edge (#290).

The form is filled by the same userscript the operator uses by hand
(src/endpoint/static/jab.user.js), injected in its auto-apply mode as the
LinkedIn bot does, over the whole page, and this time it uploads the job's
tailored PDF itself. This module opens the form, waits until it is filled,
refuses to send it while anything is unanswered, checks that the resume went
up, presses Submit and reads the site's confirmation.

Nothing is guessed: a question with no saved answer makes the job wait for the
operator (questions bot). A CAPTCHA, an emailed code or a login wall stops the
job and tells the operator.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import math
import re
import urllib.parse
import time

import structlog
from datetime import datetime, timezone
from pathlib import Path

from src.autofill.who_applies import asks_who_applies
from src.atsapply import demanded, sites
from src.atsapply import oracle as oracle_site
from src.autoapply.reader import asked_as
from src.autoapply.linkedin import ENDPOINT, GM_SHIM, SCRIPT, Outcome, _forward
from src.config import settings
from urllib.parse import quote  # a job id may hold a space ("ashby-par technology-...", 2026-12-23)

log = structlog.get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "data" / "atsapply"
SHOTS = BASE / "screens"
FAILURES = BASE / "failures"
APPLIED = BASE / "applied"

#: The fields a person fills: enough of them on the page means the form is open. Inside open
#: web components too (SmartRecruiters draws its form in shadow DOM).
_FIELDS_JS = """() => { const out = [];
    const visit = (r) => { out.push(...r.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea'));
        for (const h of r.querySelectorAll('*')) if (h.shadowRoot) visit(h.shadowRoot); };
    visit(document);
    return out.filter(e => e.type === 'file' || e.offsetWidth || e.offsetHeight).length; }"""

#: A cookie banner: declined where it offers that, else accepted, so it covers nothing.
_COOKIES_JS = """() => {
    const shown = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; };
    const buttons = [...document.querySelectorAll('button, [role=button], a')].filter(shown);
    // In a box saying "cookie", or named for it (Oracle's AmEx: "cookie-consent__actions", its words
    // nine boxes up).
    const inBanner = b => { for (let e = b, d = 0; e && d < 12; e = e.parentElement, d++)
        if ((/cookie/i.test(e.innerText || '') && (e.innerText || '').length < 3000)
            || /cookie|consent|onetrust|cookiebot/i.test((e.id || '') + ' ' + (typeof e.className === 'string' ? e.className : ''))) return true;
        return false; };
    const words = b => ((b.innerText || '') + ' ' + (b.getAttribute('aria-label') || '')).trim();
    for (const re of [/^(decline|reject)( all)?( cookies)?$|^(only|use) (necessary|essential)|^necessary only|^deny/i,
                      /^(accept|allow)( all)?( cookies)?$|^i (agree|accept)$|^got it$|^ok(ay)?$/i]) {
        const b = buttons.find(x => re.test(words(x)) && inBanner(x));
        if (b) { b.click(); return words(b); }
    }
    return ''; }"""


#: A job only a US citizen with a clearance can take.
US_CLEARANCE = re.compile(
    r"security clearance|government security (investigation|clearance)|\b(dod|department of defense)\b.{0,40}clearance"
    r"|\b(must|required to) (be|hold) (a )?u\.?s\.? citizen|u\.?s\.? citizenship (is )?required|public trust clearance"
    r"|\b(secret|top secret|ts/sci) clearance", re.I)


def cfg():
    return settings.atsapply


def _secrets() -> list[str]:
    """Every password in the environment, longest first."""
    found = {v for k, v in os.environ.items() if "PASSWORD" in k.upper()} | {wd_password()}
    return sorted((v for v in found if len(v or "") >= 4), key=len, reverse=True)


def _scrub(text: str) -> str:
    """``text`` without any password, as it is written or as HTML, JSON or an address writes it."""
    for secret in _secrets():
        quoted = json.dumps(secret)[1:-1]
        for form in {secret, quoted, json.dumps(quoted)[1:-1], html.escape(secret), html.escape(secret, quote=False),
                     html.escape(secret, quote=False).replace('"', "&quot;"), quote(secret), quote(secret, safe="")}:
            text = text.replace(form, "(secret)")
    return text


def _scrubbed(value):
    """``_scrub`` for everything inside a record."""
    if isinstance(value, str):
        return _scrub(value)
    if isinstance(value, dict):
        return {k: _scrubbed(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrubbed(v) for v in value]
    return value


def _type_secret(box, value: str) -> None:
    """A password typed into its box. Playwright's error quotes what it was typing, so its own
    error is dropped (not even kept as this one's cause) and ours says only what happened."""
    try:
        box.fill(value)
        return
    except Exception as exc:  # noqa: BLE001
        kind = type(exc).__name__
    raise RuntimeError(f"the password box could not be filled ({kind})")


def _safe(job_id: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", job_id.lower())


def _text(page, limit: int = 20000) -> str:
    try:
        return page.evaluate(f"() => (document.body && document.body.innerText || '').slice(0, {limit})")
    except Exception:  # noqa: BLE001 - mid-navigation
        return ""


#: The page's text plus the text inside open shadow roots: a SuccessFactors (UI5) "Success" popup
#: lives in one, so body.innerText never shows it (HCLTech, 2026-12-16: submitted, read "unconfirmed").
_DEEP_TEXT_JS = """(limit) => { const out = [document.body && document.body.innerText || ''];
  const walk = r => { for (const e of r.querySelectorAll('*')) if (e.shadowRoot) {
      const t = [...e.shadowRoot.childNodes].map(n => n.innerText || (n.nodeType === 3 ? n.textContent : '')).join(' ').trim();
      if (t) out.push(t); walk(e.shadowRoot); } };
  walk(document); return out.join('\\n').replace(/[ \\t]+/g, ' ').slice(0, limit); }"""


def _deep_text(page, limit: int = 40000) -> str:
    """``_text`` with what open shadow roots show (popups drawn by web components)."""
    try:
        return page.evaluate(_DEEP_TEXT_JS, limit)
    except Exception:  # noqa: BLE001 - mid-navigation
        return _text(page, limit)


def _inject(page, job_id: str, no_files: bool = False) -> None:
    """The userscript, over the whole page, uploading the tailored resume itself (unless
    ``no_files``: the bot uploads it, as on Workday)."""
    script = (SCRIPT.read_text(encoding="utf-8").replace("__JAB_ENDPOINT__", ENDPOINT)
              .replace("__JAB_HOST__", "localhost"))
    page.evaluate("(a) => { window.__jabAutoApply = a; window.__jabPasses = 0; }",
                  # Oracle keeps the last try's answers and its own reading of the resume: a saved answer
                  # replaces them ("Do you currently work at Cummins?" had stayed Yes, 2026-12-26).
                  {"jobId": job_id, "scope": None, "overwrite": "oraclecloud.com/" in page.url, "noFiles": bool(no_files),
                   "neverSkip": bool(cfg().get("never_skip", True)),
                   "years": math.ceil(float(settings.operator.get("years_experience") or 1))})
    page.evaluate(GM_SHIM)
    page.evaluate(script)


#: Every value on the page, web components' inner boxes too: what a pass of the userscript changes.
_VALUES_SIG_JS = """() => { const roots=[document]; for (let i=0;i<roots.length;i++) for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  return roots.flatMap(r => [...r.querySelectorAll('input, select, textarea')]).map(e => e.type === 'checkbox' || e.type === 'radio' ? (e.checked ? 1 : 0)
    : e.type === 'file' ? (e.files ? e.files.length : 0) : (e.value || '').length + ':' + (e.value || '').slice(0, 8)).join('|'); }"""


def wait_filled(page, limit_s: float | None = None, quiet_s: float = 2.5, after: int = 0) -> None:
    """Until the userscript has filled the page: at least one pass, then nothing on the page changing
    for ``quiet_s`` (a filled field can reveal another; an upload takes a moment). Passes that change
    nothing don't count: on a field it can't answer the userscript tries again every ~2 s, and
    waiting for those to stop sat out the whole limit on every page (HCLTech, 2026-12-16)."""
    limit_s = float(limit_s if limit_s is not None else cfg().get("fill_wait_seconds", 45))
    start = time.monotonic()
    last, since, asking = None, time.monotonic(), False
    # Past the limit only while the userscript is still getting on with the answers (its "beat" moved
    # in the last seconds, or it waits for the endpoint's reply): a page left early goes out with what
    # the site remembered (Ecolab, 2026-12-25). Never past three times the limit.
    while (gone := time.monotonic() - start) < limit_s or (gone < 3 * limit_s and (asking or time.monotonic() - since < 6)):
        try:
            busy, passes, asking, beat = page.evaluate(
                "() => [!!window.__jabBusy, window.__jabPasses || 0, !!window.__jabAsking, window.__jabBeat || 0]")
            sig = (page.evaluate(_VALUES_SIG_JS), beat)
        except Exception:  # noqa: BLE001 - the page is navigating
            busy, passes, asking, sig = True, 0, False, None
        if sig != last or asking:
            last, since = sig, time.monotonic()
        # Settled: nothing changed for quiet_s after a pass; a userscript still "busy" (waiting on a
        # list that never opens) holds it only 10 s more (one box's own time, FIELD_BUDGET_MS, is 8).
        elif passes >= max(1, after + 1) and time.monotonic() - since >= quiet_s + (10 if busy else 0):
            return
        time.sleep(0.25)


def answers_in(page, quiet_s: float = 1.6, limit_s: float = 120.0, stuck_s: float = 12.0) -> bool:
    """Until the userscript is at rest: no pass under way for ``quiet_s`` (it looks at a page 0.9 s after
    that last changed). A first look before the form was drawn found nothing to fill and counted as
    done: Next was pressed 5 s before the answers came, over what the site remembered (Ecolab,
    2026-12-25). A pass that gets nowhere for ``stuck_s`` (a list that never opens) is not waited for.
    Returns whether a pass was met."""
    start = calm = moved = time.monotonic()
    last, met = None, False
    while time.monotonic() - start < limit_s:
        try:
            busy, asking, beat = page.evaluate("() => [!!window.__jabBusy, !!window.__jabAsking, window.__jabBeat || 0]")
        except Exception:  # noqa: BLE001 - the page is navigating
            return met
        now = time.monotonic()
        if beat != last or asking:
            last, moved = beat, now
        if busy:
            met, calm = True, now
            if now - moved >= stuck_s:
                return met
        elif now - calm >= quiet_s:
            return met
        time.sleep(0.2)
    return met


def problems(page) -> list[str]:
    """Questions the userscript left unanswered (red) and the site's own error messages."""
    return page.evaluate("""() => {
        const out = [];
        const shown = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
        const answered = (e) => {
            const box = e.matches('input, select, textarea') ? e : null;
            if (box && box.type === 'file') return box.files && box.files.length > 0;
            if (box && box.type !== 'radio' && box.type !== 'checkbox') return !!(box.value || '').trim()
                && !/^(select|select an option|select\\.\\.\\.|choose|please select|--)/i.test(box.value.trim());
            const scope = e.closest('fieldset, [role=radiogroup], [role=group]') || e;
            return !!scope.querySelector('input:checked, [aria-checked=true], [aria-selected=true]');
        };
        for (const e of document.querySelectorAll('.jab-missing')) if (!answered(e)) out.push(
            (e.title || '').replace(/^Job Bot:\\s*/, '') + ' | ' +
            ((e.closest('fieldset, label, div') || e).innerText || '').trim().slice(0, 140));
        const errs = new Set();
        for (const e of document.querySelectorAll('[role=alert], [aria-live=assertive], .error, .error-message, .field-error, .helper-text--error, [id$="-error"], [class*="error" i]')) errs.add(e);
        for (const f of document.querySelectorAll('[aria-invalid=true][aria-describedby]'))
            for (const id of f.getAttribute('aria-describedby').split(/\\s+/)) { const e = id && document.getElementById(id); if (e) errs.add(e); }
        for (const e of errs) {
            if (!shown(e) || e.closest('#jab-panel')) continue;
            const t = (e.innerText || '').trim();
            // A banner listing every missing field runs long (Ashby's "Your form needs corrections ·
            // Missing entry for required field: <the whole question>"): read, cut for the report.
            if (!t || t.length > 1200 || /success|uploaded|saved|added/i.test(t)) continue;
            if (/required|can.?t be (blank|empty)|cannot be (blank|empty)|invalid|please (enter|select|choose|provide|fill|complete|upload|attach)|must (be|have|contain)|is not valid|too (long|short)|error|needs corrections|missing entry/i.test(t))
                out.push('Site: ' + t.replace(/\\s+/g, ' ').slice(0, 160));
        }
        return [...new Set(out)]; }""")


def empty_required(page) -> list[str]:
    """Required fields still empty, as the userscript reads them (custom dropdowns included).
    File fields are checked by ``resume_attached``."""
    fields = page.evaluate("() => window.__jabFieldsNow ? window.__jabFieldsNow() : []") or []
    return [f"Empty: {(f.get('question') or '?')[:120]}" for f in fields
            if f.get("required") and f.get("kind") != "file" and not f.get("value")]


def _upload_resume(page, job_id: str, selector: str = "input[type=file]") -> str | None:
    """The tailored PDF put in the page's first upload box by the bot itself: SuccessFactors' step-by-
    step application (HCLTech) keeps its box inside web components the userscript does not reach;
    Playwright's selectors do. Returns the fingerprint of the PDF put in, None when it failed."""
    import tempfile
    import urllib.request

    from src.resume_fingerprint import fingerprint

    try:
        with urllib.request.urlopen(f"{ENDPOINT}/resume/{quote(job_id, safe='')}.pdf", timeout=60) as r:
            data = r.read()
        path = Path(tempfile.mkdtemp()) / settings.resume_filename
        path.write_bytes(data)
        page.locator(selector).first.set_input_files(str(path), timeout=10000)
        time.sleep(2)
        # An application started before asks first: "Uploading your resume again will overwrite the
        # prefilled data... proceed?" Yes: this job's tailored resume is the one to use.
        confirm = page.locator("[accessible-role=AlertDialog]:visible, [role=alertdialog]:visible")
        if confirm.count() and "overwrite" in (confirm.first.inner_text() or "").lower():
            confirm.first.get_by_role("button", name=re.compile(r"^\s*yes\b", re.I)).first.click(timeout=5000)
        time.sleep(4)  # the site reads the file (and may prefill from it)
        return fingerprint(data)
    except Exception as exc:  # noqa: BLE001 - checked right after
        log.warning("atsapply_direct_upload_failed", job_id=job_id, error=str(exc)[:200])
        return None


_BOX_FILES_JS = """async () => {
    const roots = [document];
    for (let i = 0; i < roots.length; i++)
        for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
    const b64 = async (x) => {
        const buf = new Uint8Array(await x.arrayBuffer());
        let s = '';
        for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
        return btoa(s); };
    const boxed = [];
    for (const f of roots.flatMap(r => [...r.querySelectorAll('input[type=file]')]))
        for (const x of (f.files || []))
            if (/\\.pdf$/i.test(x.name) || x.type === 'application/pdf') boxed.push(await b64(x));
    const attached = [];
    for (const x of (window.__jabAttached || [])) attached.push(await b64(x));
    return {boxed, attached}; }"""


def resume_check(page, job_id: str) -> tuple[str, str]:
    """Is the résumé in the form's upload box this job's tailored one (#353)? Every tailored PDF
    has the same name, so the file's content is compared: its fingerprint against the job's PDF.
    ("verified", fingerprint): the box holds it. ("attached", fingerprint): the site emptied its
    box once read (Greenhouse), and what the userscript handed it was this job's. ("wrong", what
    is there): never submitted. ("unread", why): nothing to read, or the PDF couldn't be fetched."""
    import base64
    import urllib.request

    from src.resume_fingerprint import fingerprint

    try:
        found = page.evaluate(_BOX_FILES_JS) or {}
        boxed = [fingerprint(base64.b64decode(b)) for b in found.get("boxed") or []]
        attached = [fingerprint(base64.b64decode(b)) for b in found.get("attached") or []]
    except Exception as exc:  # noqa: BLE001
        return "unread", f"the upload box couldn't be read: {str(exc)[:80]}"
    if not (boxed or attached):
        return "unread", "no PDF in the upload box, none attached by the userscript"
    try:
        with urllib.request.urlopen(f"{ENDPOINT}/resume/{quote(job_id, safe='')}.pdf", timeout=60) as r:
            mine = fingerprint(r.read())
    except Exception as exc:  # noqa: BLE001
        return "unread", f"the job's PDF couldn't be fetched: {str(exc)[:80]}"
    if boxed:
        if mine in boxed:
            return "verified", mine
        return "wrong", f"the PDF in the upload box ({', '.join(boxed)}) is not this job's ({mine})"
    # The site emptied its box once it read the file (Greenhouse): what was handed to it.
    if mine in attached:
        return "attached", mine
    return "wrong", f"the PDF attached ({', '.join(attached)}) is not this job's ({mine})"


def stale_resume(text: str, stem: str, today=None) -> bool:
    """The resume shown is an older upload: every place the file's name is shown carries a date
    (SuccessFactors keeps the profile's last resume: "Name_Resume.pdf (12/16/2026)", Wipro) and
    none is today. The tailored PDF has the same name, so the name alone can't tell them apart."""
    today = today or datetime.now().date()
    dates = []
    for m in re.finditer(re.escape(stem), text or ""):
        d = re.match(r"[^\d()]{0,20}\(\s*(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\s*\)", text[m.end():])
        if d is None:
            return False  # shown without a date: nothing to tell
        a, b, y = (int(x) for x in d.groups())
        dates.append({(y, a, b), (y, b, a)})  # month first or day first
    mine = (today.year, today.month, today.day)
    return bool(dates) and not any(mine in pair for pair in dates)


def resume_attached(page, filename: str) -> bool | None:
    """Did the tailored PDF go up? True / False, or None when the page asks for no file at all."""
    stem = filename.rsplit(".", 1)[0]
    found = _resume_shown(page, stem)
    if found and stem and stale_resume(_deep_text(page), stem):
        return False
    return found


def _resume_shown(page, stem: str) -> bool | None:
    # Web components too (SmartRecruiters keeps its upload boxes and the file's name in shadow roots).
    return page.evaluate("""(stem) => {
        const roots = [document];
        for (let i = 0; i < roots.length; i++)
            for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
        const files = roots.flatMap(r => [...r.querySelectorAll('input[type=file]')]);
        if (files.some(f => f.files && [...f.files].some(x => /\\.pdf$/i.test(x.name)))) return true;
        // The page's shown text (never its scripts'), and the text inside its web components.
        const text = [document.body.innerText || '', ...roots.slice(1).map(r => r.textContent || '')].join(' ');
        if (stem && text.includes(stem)) return true;
        const asks = files.length > 0 || /\\b(resume|résumé|cv)\\b/i.test(text) && /upload|attach|drop/i.test(text);
        return asks ? false : null; }""", stem)


def captcha(page) -> bool:
    """A challenge a person must solve is on screen: a challenge window, an "I'm not a robot"
    box, or a box asking for the letters of a picture (Keka). Not the invisible reCAPTCHA badge."""
    try:
        if page.evaluate("""() => [...document.querySelectorAll('input')].some(e =>
                /captcha/i.test([e.name, e.id, e.placeholder, e.getAttribute('aria-label')].join(' '))
                && (e.offsetWidth || e.offsetHeight) && e.type !== 'hidden')"""):
            return True
    except Exception:  # noqa: BLE001
        pass
    for frame in page.frames:
        url = frame.url or ""
        checkbox = any(k in url for k in sites.CAPTCHA_BOXES) and "size=invisible" not in url
        if not checkbox and not any(k in url for k in sites.CAPTCHA_FRAMES):
            continue
        if checkbox:
            try:
                el = frame.frame_element()
                box = el.bounding_box()
                if box and box["width"] > 60 and box["height"] > 40 and el.is_visible():
                    return True
            except Exception:  # noqa: BLE001
                pass
            continue
        try:
            el = frame.frame_element()
            box = el.bounding_box()
            if box and box["width"] > 120 and box["height"] > 120 and el.is_visible():
                return True
        except Exception:  # noqa: BLE001 - the frame went away
            continue
    return False


#: SAP UI5 buttons (SuccessFactors' step-by-step application, HCLTech) read with their design after
#: the label: "Next Emphasized", "Yes Emphasized". The label is the words before it.
_UI5_STYLE = re.compile(r"\s+(emphasized|transparent|default|positive|negative|attention|accept|reject)$", re.I)


#: Every clickable control on the page (shadow roots too), read in one call: its text, label, value,
#: and whether it is shown and enabled. One by one this took ~20 s on a SuccessFactors page with
#: hundreds of links (2026-12-16).
_CONTROLS_JS = """() => { const roots=[document]; for (let i=0;i<roots.length;i++) for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  window.__jabCtl = roots.flatMap(r => [...r.querySelectorAll('button, input[type=submit], input[type=button], a[role=button], [role=button], a')]);
  return window.__jabCtl.map(e => { const shown = !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)
      && getComputedStyle(e).visibility !== 'hidden';
    const off = !!e.disabled || e.getAttribute('aria-disabled') === 'true';
    return [shown, off, !!e.closest('#jab-panel'), (e.innerText || '').trim().slice(0, 80), e.getAttribute('aria-label') || '', e.getAttribute('value') || '']; }); }"""


def _controls(page, pattern: re.Pattern) -> list[tuple[int, bool]]:
    """(index, disabled) of the shown controls whose words match ``pattern``."""
    try:
        rows = page.evaluate(_CONTROLS_JS)
    except Exception:  # noqa: BLE001 - navigating
        return []
    out = []
    for k, (shown, off, ours, *words) in enumerate(rows):
        if not shown or ours:
            continue
        if any(w and pattern.match(_UI5_STYLE.sub("", w.strip())) for w in words):
            out.append((k, off))
    return out


def find_button(page, pattern: re.Pattern):
    """The visible, enabled control whose text, label or value matches (the last one: Submit sits at the end)."""
    hits = [k for k, off in _controls(page, pattern) if not off]
    found = page.evaluate_handle("k => window.__jabCtl[k]", hits[-1]).as_element() if hits else None
    if found is None:
        # A web component's button takes its word from a slot (SmartRecruiters' <spl-button><span>Submit
        # </span></spl-button>): the shadow <button> has no text of its own, only an accessible name.
        # SmartRecruiters never submitted before this (2026-12-14: "no Submit button found", MicroStrategy).
        try:
            named = page.get_by_role("button", name=pattern)
            for i in range(named.count()):
                b = named.nth(i).element_handle(timeout=1000)
                if b and b.is_visible() and b.is_enabled() and not b.evaluate("e => !!e.closest('#jab-panel')"):
                    found = b
        except Exception:  # noqa: BLE001 - the page changed while looking
            pass
    return found


def _disabled_button(page, pattern: re.Pattern) -> bool:
    """A matching control is on the page but greyed out (Rippling greys "Apply" while it reads the resume)."""
    return any(off for _k, off in _controls(page, pattern))


def wait_for_button(page, pattern: re.Pattern, limit_s: float = 90):
    """The submit control, waiting while it is shown greyed out (the site still busy); None if absent."""
    deadline = time.time() + limit_s
    while True:
        found = find_button(page, pattern)
        if found is not None and found.get_attribute("aria-disabled") != "true":
            return found
        if time.time() > deadline or not _disabled_button(page, pattern):
            return found
        time.sleep(2)


def _shot(page, job_id: str, tag: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{datetime.now():%Y%m%d-%H%M%S}-{_safe(job_id)}-{tag}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:  # noqa: BLE001
        return ""


def question_shot(page, job_id: str, question: str) -> str:
    """The page with one question scrolled to the middle."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{datetime.now():%Y%m%d-%H%M%S%f}-{_safe(job_id)}-q.png"
    try:
        q = (question or "").strip()
        if q:
            hit = page.get_by_text(q[:80], exact=False).first
            if hit.count():
                hit.evaluate("e => e.scrollIntoView({block: 'center'})")
                time.sleep(0.3)
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:  # noqa: BLE001
        return ""


def review_lines(page) -> str:
    """Every field and what it holds now, as the userscript reads it (custom dropdowns included)."""
    fields = page.evaluate("() => window.__jabFieldsNow ? window.__jabFieldsNow() : []") or []
    lines = []
    for f in fields:
        value = f.get("value")
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        lines.append(f"{(f.get('question') or '?')[:120]}{' *' if f.get('required') else ''}: {str(value or '')[:300]}")
    return "\n".join(lines)


def record_review(page, job_id: str, max_shots: int = 8) -> tuple[list[str], str]:
    """The filled form as sent: pictures top to bottom and its text, in data/atsapply/applied/<job>/."""
    folder = APPLIED / f"{datetime.now():%Y%m%d-%H%M}-{_safe(job_id)}"
    shots: list[str] = []
    text = ""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            text = review_lines(page)
        except Exception:  # noqa: BLE001
            text = ""
        if not text.strip():
            # A review page of plain text, no boxes (Workday's Review step): its words as shown.
            text = page.evaluate("""() => { const r = document.querySelector('[data-automation-id^="applyFlow"][data-automation-id$="Page"]')
                || document.querySelector('main') || document.body; return (r.innerText || '').trim(); }""")
        (folder / "review.txt").write_text(text)
        # The Job Bot's own panel would cover the form in the pictures.
        page.evaluate("() => { const p = document.getElementById('jab-panel'); if (p) p.style.display = 'none'; window.scrollTo(0, 0); }")
        try:  # the whole page in one picture, as well
            page.screenshot(path=str(folder / "review-full.png"), full_page=True, timeout=15000)
            shots.append(str(folder / "review-full.png"))
        except Exception:  # noqa: BLE001
            pass
        for n in range(max_shots):
            time.sleep(0.3)
            path = folder / f"review-{n + 1}.png"
            page.screenshot(path=str(path), full_page=False)
            shots.append(str(path))
            moved = page.evaluate("() => { const y = window.scrollY; window.scrollBy(0, window.innerHeight * 0.85); return window.scrollY > y; }")
            if not moved:
                break
    except Exception:  # noqa: BLE001 - a missing record never stops an application
        pass
    return shots, text


_INVALID_JS = """() => {
    const shown = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
    const out = [];
    for (const e of document.querySelectorAll('form :invalid, [aria-invalid=true]')) {
        if (e.tagName === 'FORM' || e.tagName === 'FIELDSET' || e.closest('#jab-panel')) continue;
        // A dropdown's hidden helper box (react-select's requiredInput: aria-hidden, tabindex -1,
        // see-through) is "invalid" even when the dropdown is answered: never a reason.
        const tick = e.type === 'radio' || e.type === 'checkbox';
        // Hidden ticks behind a custom option box (Workable's Yes / No) count: their label or
        // group is what shows.
        if (!tick && (e.getAttribute('aria-hidden') === 'true' || e.tabIndex < 0)) continue;
        const style = getComputedStyle(e);
        if (!tick && (!shown(e) || style.opacity === '0' || style.visibility === 'hidden')) continue;
        const group = tick && e.closest('fieldset, [role=radiogroup], [role=group], label');
        if (tick && !shown(e) && !(e.labels && [...e.labels].some(shown)) && !(group && shown(group))) continue;
        const scope = e.closest('fieldset, [role=group], [role=radiogroup], label, div');
        const q = ((e.labels && e.labels[0] && e.labels[0].innerText) || (scope && scope.innerText) || e.name || '').trim();
        out.push('Invalid: ' + q.replace(/\\s+/g, ' ').slice(0, 120));
    }
    return [...new Set(out)].slice(0, 10);
}"""


def refusal(page, site: sites.Site, before: str) -> list[str]:
    """Why the site kept the application, when it did: still on the same form, its Submit button
    still there, and an error on screen, a required field empty, or a field the browser marks
    invalid. Empty when it may have gone (the caller then says "unconfirmed")."""
    try:
        if page.url.split("#")[0] != before.split("#")[0] or page.evaluate(_FIELDS_JS) < 3 \
                or find_button(page, site.submit) is None:
            return []
        reasons = problems(page) + empty_required(page)
        try:
            reasons += page.evaluate(_INVALID_JS) or []
        except Exception:  # noqa: BLE001 - a page without a form element
            pass
        return list(dict.fromkeys(reasons))
    except Exception:  # noqa: BLE001 - the page went away: not a refusal we can see
        return []


def keep_confirmation(page, job_id: str, text: str = "") -> str:
    """Proof of a sent application: data/atsapply/applied/<time>-<job>-sent/ (screenshot, page
    text, address). Returns the screenshot's path (for Telegram)."""
    folder = APPLIED / f"{datetime.now():%Y%m%d-%H%M%S}-{_safe(job_id)}-sent"
    folder.mkdir(parents=True, exist_ok=True)
    shot = folder / "confirmation.png"
    try:
        page.screenshot(path=str(shot), full_page=False)
    except Exception:  # noqa: BLE001
        shot = None
    try:
        (folder / "confirmation.txt").write_text(f"{page.url}\n\n{(text or _text(page))[:20000]}")
    except Exception:  # noqa: BLE001
        pass
    return str(shot) if shot else ""


def record_failure(page, job_id: str, tag: str, detail: str, questions: list[str] | None = None,
                   job_url: str = "") -> str:
    """Keep what is needed to fix a failure later: data/atsapply/failures/<time>-<job>-<tag>/
    (screenshot, page HTML with the Job Bot's marks, its report) and a line in index.jsonl."""
    when = datetime.now()
    name = f"{when:%Y%m%d-%H%M%S}-{_safe(job_id)}-{tag}"
    folder = FAILURES / name
    folder.mkdir(parents=True, exist_ok=True)
    info: dict = {"at": when.isoformat(timespec="seconds"), "job_id": job_id, "url": job_url or page.url,
                  "page": page.url, "tag": tag, "detail": detail, "questions": list(questions or []), "status": "open"}
    try:
        page.screenshot(path=str(folder / "screen.png"), full_page=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        (folder / "page.html").write_text(_scrub(page.content()))
        info["marked"] = page.evaluate("""() => [...document.querySelectorAll('.jab-missing, .jab-optional, .jab-unknown, .jab-unseen, [title^="Job Bot"]')]
            .map((e) => ({title: e.title || '', text: (e.closest('fieldset, div') || e).innerText.trim().slice(0, 200),
                          html: e.outerHTML.slice(0, 600)})).slice(0, 30)""")
        info["defaults"] = page.evaluate("() => window.__jabFallbacks || []")
        info["search_boxes"] = page.evaluate("() => window.__jabPromptTrace || []")  # what each list offered
    except Exception as exc:  # noqa: BLE001 - keep what we have
        info["capture_error"] = _scrub(str(exc))[:200]
    info = _scrubbed(info)
    (folder / "failure.json").write_text(json.dumps(info, indent=1, ensure_ascii=False, default=str))
    with (FAILURES / "index.jsonl").open("a") as fh:
        fh.write(json.dumps({k: info[k] for k in ("at", "job_id", "tag", "detail", "questions")}
                            | {"folder": name, "status": "open"}, ensure_ascii=False) + "\n")
    return str(folder / "screen.png")


def lever_location(page, log=None) -> bool:
    """Lever's "Current location" (#location-input) is a type-ahead: typed text alone stays
    unchosen (the hidden #selected-location keeps an empty name) and the form is refused
    (MoonPay 2026-12-10, 100ms 2026-12-08). Type the city slowly and pick the suggestion in
    India. True when a place is chosen."""
    try:
        box = page.query_selector("input#location-input")
        if box is None or not box.is_visible():
            return False
        chosen_js = """() => { const e = document.getElementById('selected-location');
            try { return (JSON.parse((e && e.value) || '{}').name || ''); } catch (x) { return ''; } }"""
        if page.evaluate(chosen_js):
            return True
        from src.autofill.facts import load_facts
        v = load_facts().values
        # The place the userscript typed (the job's city when the resume says "relocating to"),
        # else the profile's: typed by its city, chosen by the rest ("Kerala, India").
        typed = (box.input_value() or "").strip()
        parts = [x.strip() for x in typed.split(",") if x.strip()] if typed else []
        if parts:
            cands, want = [parts[0], typed], parts[1:]
        else:
            cands, want = [v.get("city"), v.get("location"), v.get("state")], [str(v.get(k) or "") for k in ("state", "country")]
        for text in dict.fromkeys(t for t in cands if t):
            box.click()
            box.fill("")
            box.type(str(text), delay=70)
            try:
                page.wait_for_selector(".dropdown-results > *", state="visible", timeout=8000)
            except Exception:  # noqa: BLE001 - "No location found": try the next wording
                continue
            for _ in range(3):
                # The list is redrawn after each key: let it settle, then click a live suggestion.
                time.sleep(1.2)
                opts = page.query_selector_all(".dropdown-results > *")
                pick = next((o for o in opts if all(w.lower() in o.inner_text().lower() for w in want if w)), None) \
                    or next((o for o in opts if "india" in o.inner_text().lower()), None) or (opts[0] if opts else None)
                if pick is None:
                    break
                try:
                    pick.click(timeout=3000)
                except Exception:  # noqa: BLE001 - replaced while clicking: look again
                    continue
                time.sleep(0.6)
                if page.evaluate(chosen_js):
                    break
            if page.evaluate(chosen_js):
                if log:
                    log.info("atsapply_lever_location", chosen=page.evaluate(chosen_js))
                return True
    except Exception as exc:  # noqa: BLE001 - left empty: the refusal names it
        if log:
            log.info("atsapply_lever_location_failed", error=str(exc)[:200])
    return False


def smartrecruiters_finish(page, log=None) -> None:
    """SmartRecruiters (web components; Playwright's CSS reaches into them):

    - "City" is a type-ahead whose typed text alone is refused ("Please provide your place of
      residence"): type the profile's city and pick its suggestion in India.
    - The resume upload makes it open Experience / Education entries filled from the resume,
      each with its own Save: an entry left open is not sent. Each is saved."""
    try:
        box = page.locator("input[role=combobox][aria-autocomplete=list]").first
        if box.count() and box.is_visible() and not re.search(r",", box.input_value() or ""):
            from src.autofill.facts import load_facts
            v = load_facts().values
            city = str(v.get("city") or "").strip()
            want = [str(v.get(k) or "").strip().lower() for k in ("state", "country")]
            if city:
                box.click()
                box.fill("")
                box.press_sequentially(city, delay=70)
                for _ in range(3):
                    time.sleep(1.5)
                    # The suggestion's words are slotted into its spl-dropdown-item: read them there.
                    opts = page.locator("spl-dropdown-item:visible")
                    texts = [(opts.nth(i), (opts.nth(i).text_content() or "").strip().lower())
                             for i in range(min(opts.count(), 12))]
                    pick = next((o for o, t in texts if t and all(w in t for w in want if w)), None) \
                        or next((o for o, t in texts if "india" in t), None)
                    if pick is None:
                        continue
                    try:
                        pick.click(timeout=3000)
                    except Exception:  # noqa: BLE001 - redrawn while clicking: look again
                        continue
                    time.sleep(0.8)
                    if "," in (box.input_value() or ""):
                        break
                if log:
                    log.info("atsapply_smartrecruiters_city", chosen=box.input_value())
    except Exception as exc:  # noqa: BLE001 - left empty: the refusal names it
        if log:
            log.info("atsapply_smartrecruiters_city_failed", error=str(exc)[:200])
    # Reading the resume redraws the form and leaves "Confirm your email" empty: type the address
    # the Email box holds.
    try:
        email, confirm = page.locator("input#email-input").first, page.locator("input#confirm-email-input").first
        if confirm.count() and confirm.is_visible() and not confirm.input_value() and email.input_value():
            confirm.click()
            confirm.press_sequentially(email.input_value(), delay=20)
            confirm.press("Tab")
    except Exception as exc:  # noqa: BLE001
        if log:
            log.info("atsapply_smartrecruiters_confirm_failed", error=str(exc)[:200])
    # An entry's Description gets the whole resume, over its 4000-character limit ("The value cannot
    # be longer than 4000 characters"): cut it at the last line that fits.
    try:
        boxes = page.locator("textarea:visible")
        for i in range(boxes.count()):
            text = boxes.nth(i).input_value() or ""
            if len(text) > 4000:
                cut = text[:3900]
                cut = cut[:cut.rfind("\n")] if "\n" in cut else cut
                boxes.nth(i).fill(cut.rstrip())
                boxes.nth(i).press("Tab")
    except Exception as exc:  # noqa: BLE001
        if log:
            log.info("atsapply_smartrecruiters_trim_failed", error=str(exc)[:200])
    # Entries opened from the resume: Save each (a later one may open only after the first closes).
    for _ in range(12):
        # By role: the button's word is slotted in from its spl-button, so it is in the name only.
        saves = page.get_by_role("button", name=re.compile(r"^\s*save\s*$", re.I))
        before = saves.count()
        if not before:
            break
        try:
            saves.first.click(timeout=3000)
            time.sleep(1.2)
            if saves.count() >= before:
                # It stayed open. An entry read from a resume project has no dates ("From: Please
                # provide start date"): no honest date exists, so the entry is dropped (Cancel);
                # the resume itself still carries the project. Any other empty box: the refusal
                # names it (#290).
                if not _sr_drop_dateless_entry(page, log):
                    break
        except Exception as exc:  # noqa: BLE001
            if log:
                log.info("atsapply_smartrecruiters_save_failed", error=str(exc)[:200])
            break


def _sr_drop_dateless_entry(page, log=None) -> bool:
    """The first open entry, if its required start date is empty: Cancel it. True if dropped."""
    try:
        start = page.locator("input.c-spl-date-picker-input[aria-required=true]:visible").first
        if not start.count() or (start.input_value() or "").strip():
            return False
        cancels = page.get_by_role("button", name=re.compile(r"^\s*cancel\s*$", re.I))
        before = cancels.count()
        if not before:
            return False
        title = page.locator("input[role=combobox]:visible").first
        name = (title.input_value() or "").strip() if title.count() else ""
        cancels.first.click(timeout=3000)
        time.sleep(1.2)
        if log:
            log.info("atsapply_smartrecruiters_entry_dropped", title=name[:80], reason="no start date")
        return cancels.count() < before
    except Exception as exc:  # noqa: BLE001 - kept: the refusal names the empty box
        if log:
            log.info("atsapply_smartrecruiters_drop_failed", error=str(exc)[:200])
        return False


#: SmartRecruiters' own questions (a later step): web components whose words are slotted in, out of
#: the userscript's reach. Each host holds its question as its text; its options are its items.
_SR_HOSTS = ("spl-autocomplete[id^=question_], spl-multiselect-autocomplete[id^=question_], spl-radio-group, spl-checkbox, "
             "spl-textarea[id^=question_], spl-input[id^=question_]:not([ariarole=combobox])")


def _sr_items(page, host) -> list[str]:
    """An autocomplete's options: open it (it lists all with no text typed), read, close. The list
    loads late: read until it shows (up to ~3 s), else clicked once more; an empty read made the
    matcher answer a CTC list with the bare figure "6" (NielsenIQ, 2026-12-23)."""
    try:
        items = page.locator("spl-dropdown-item:visible")
        out: list[str] = []
        for attempt in range(2):
            host.locator("input").first.click(timeout=3000)
            for _ in range(6):
                time.sleep(0.5)
                if items.count():
                    break
            out = [re.sub(r"\s+", " ", items.nth(i).text_content() or "").strip() for i in range(min(items.count(), 200))]
            if out:
                break
            page.keyboard.press("Escape")
            time.sleep(0.3)
        page.keyboard.press("Escape")
        time.sleep(0.3)
        return [o for o in out if o]
    except Exception:  # noqa: BLE001
        return []


def _sr_match(page, job_id: str, fields: list[dict]) -> dict[str, dict]:
    """The endpoint's decisions for SmartRecruiters fields, by ref."""
    body = {"url": page.url, "job_id": job_id, "auto": True,
            "fields": [{k: f[k] for k in ("ref", "label", "type", "options", "required")} for f in fields]}
    r = _forward_ats({"url": f"{ENDPOINT}/autofill/match", "method": "POST",
                      "headers": {"Content-Type": "application/json", "X-JAB": "1"}, "data": json.dumps(body)})
    return {d["ref"]: d for d in json.loads(r.get("text") or "{}").get("decisions", [])}


#: The form's own list of its questions (``sr-screening-questions-form``'s ``definition``):
#: id -> {label, type}. A field's text is not its question: a currency box reads "USD" (its
#: addon) and a date box its month list "Jan Feb ... Dec" (Miratech, Sopra Steria, 2026-12-23).
_SR_DEFINITION_JS = """() => { const out = {}; const walk = (root) => {
  for (const el of root.querySelectorAll('*')) {
    if (el.shadowRoot) walk(el.shadowRoot);
    if (el.tagName !== 'SR-SCREENING-QUESTIONS-FORM') continue;
    try { for (const q of JSON.parse(el.getAttribute('definition') || '{}').questions || [])
      out['question_' + q.id] = { label: q.label || '', type: q.type || '' }; } catch (e) {}
  } }; walk(document); return out; }"""


def _sr_definition(page) -> dict[str, dict]:
    try:
        return page.evaluate(_SR_DEFINITION_JS) or {}
    except Exception:  # noqa: BLE001 - labels then come from the fields' own text
        return {}


def _sr_label(host, text: str, defs: dict[str, dict]) -> str:
    """The question's label from the form's definition when the field is in it; a currency
    question names its currency ("... (in USD)"), so the salary rules convert to it."""
    d = defs.get(host.get_attribute("id") or "")
    if not d or not d.get("label"):
        return text
    label = d["label"].strip()
    if d.get("type") == "currency":
        unit = re.sub(r"\s+", " ", host.locator("[slot=after], .c-spl-number-field-input-addon").first.text_content()
                      if host.locator("[slot=after], .c-spl-number-field-input-addon").count() else "").strip()
        if unit and unit.lower() not in label.lower():
            label = f"{label} (in {unit})"
    return label


def smartrecruiters_questions(page, job_id: str, log=None, only: list[str] | None = None) -> list[dict]:
    """Read, match and fill SmartRecruiters' question components. Returns what must be asked on
    Telegram (unknown questions, unsure answers), in the userscript's fallback / doubt shape.
    ``only``: these questions and no others, when an answer came in after the page was filled. The
    rest hold their answers: filling them again spoilt right ones (Sutherland, 2026-12-26: Bachelor's
    became "Higher Degree")."""
    wanted = None if only is None else {asked_as(q) for q in only}
    hosts = page.locator(_SR_HOSTS)
    defs = _sr_definition(page)
    found = []
    for i in range(hosts.count()):
        h = hosts.nth(i)
        try:
            if not h.is_visible():
                continue
            tag = (h.evaluate("e => e.tagName") or "").lower()
            text = re.sub(r"\s+", " ", h.text_content() or "").strip()
            if not text:
                text = re.sub(r"^select\s+", "", h.get_attribute("aria-label") or "", flags=re.I).strip()
            text = _sr_label(h, text, defs)
            if not text or (wanted is not None and asked_as(text) not in wanted):
                continue
            required = h.get_attribute("required") is not None
            if tag == "spl-autocomplete":
                kind, options = "select", _sr_items(page, h)
            elif tag == "spl-multiselect-autocomplete":
                # Several picks, each a chip ("What technologies are you proficient in?", Tieto).
                kind, options = "multiselect", _sr_items(page, h)
            elif tag == "spl-radio-group":
                radios = h.locator("spl-radio")
                kind, options = "radio", [radios.nth(j).get_attribute("label") or "" for j in range(radios.count())]
            elif tag == "spl-checkbox":
                if (h.get_attribute("value") or "") == "true" or h.locator("input:checked").count():
                    continue
                kind, options = "checkbox", []
            else:
                if (h.locator("input, textarea").first.input_value() or "").strip():
                    continue
                kind, options = ("textarea" if tag == "spl-textarea" else "text"), []
            found.append({"ref": f"sr{i}", "i": i, "tag": tag, "label": text.rstrip(" *"), "type": kind,
                          "options": [o for o in options if o], "required": required})
        except Exception:  # noqa: BLE001 - a host redrawn while read: the refusal check names it
            continue
    if not found:
        return []
    decisions = _sr_match(page, job_id, found)
    asks = []
    for f in found:
        d = decisions.get(f["ref"]) or {}
        action, value = d.get("action"), d.get("value")
        if action == "skip":
            continue  # left empty on purpose ("your LinkedIn email, if applicable"): never asked
        if action not in ("fill", "review") or value in (None, "", []):
            if f["required"] or f["type"] != "checkbox":
                asks.append({"question": f["label"], "answer": None, "type": f["type"], "options": f["options"][:20]})
            continue
        ok = _sr_fill(page, hosts.nth(f["i"]), f, value, log)
        if not ok and f["type"] in ("select", "multiselect"):
            # The list read too early (or not at all): matched again against the list as it shows
            # now, and filled once more (NielsenIQ's CTC bands got the bare "6", 2026-12-23).
            listed = _sr_items(page, hosts.nth(f["i"]))
            if listed and listed != f["options"]:
                f = {**f, "options": listed}
                again = _sr_match(page, job_id, [f]).get(f["ref"]) or {}
                if again.get("action") in ("fill", "review") and again.get("value") not in (None, "", []):
                    action, value = again["action"], again["value"]
                    ok = _sr_fill(page, hosts.nth(f["i"]), f, value, log)
        if log:
            log.info("atsapply_smartrecruiters_question", question=f["label"][:80], value=str(value)[:60], filled=ok)
        if not ok:
            asks.append({"question": f["label"], "answer": None, "type": f["type"], "options": f["options"][:20],
                         "optional": not f["required"]})
        elif action == "review":
            asks.append({"question": f["label"], "answer": value if isinstance(value, list) else str(value), "type": f["type"],
                         "options": f["options"][:20], "doubt": True})
    return asks


#: SAP UI5 fields (SuccessFactors' step-by-step application, HCLTech): web components the userscript
#: does not see. Read, matched and filled here, the way a person would: what kind of field it is,
#: its real options (a list is opened and read, never typed into blind), then checked (operator,
#: 2026-12-16: "it doesn't click the dropdowns; it types BTech, which is not one of the options").
_UI5_SCAN_JS = """() => { const roots=[document]; for (let i=0;i<roots.length;i++) for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  const all = roots.flatMap(r => [...r.querySelectorAll('*')]);
  const labels = all.filter(x => /^UI5-LABEL(-XWEB|$)/.test(x.tagName));
  const kinds = {'UI5-SELECT': 'select', 'UI5-COMBOBOX': 'combobox', 'UI5-MULTI-COMBOBOX': 'multiselect', 'UI5-DATE-PICKER': 'date',
                 'UI5-INPUT': 'text', 'UI5-TEXT-AREA': 'textarea', 'UI5-TEXTAREA': 'textarea', 'UI5-CHECKBOX': 'checkbox'};
  const base = el => el.tagName.replace(/-XWEB-[A-Z-]+$/, '');  // HCLTech's scoped names: UI5-SELECT-XWEB-DYNAMIC-CONTENT
  window.__jabUi5 = all.filter(el => kinds[base(el)] && el.offsetWidth);
  return window.__jabUi5.map((el, i) => { const l = labels.find(x => el.id && x.getAttribute('for') === el.id);
    const label = ((l && l.textContent) || el.accessibleName || el.getAttribute('accessible-name') || el.getAttribute('text') || '').replace(/\\s+/g, ' ').trim();
    const opts = [...el.querySelectorAll('*')].filter(o => /^UI5-(OPTION|CB-ITEM|MCB-ITEM)(-XWEB|$)/.test(o.tagName)).map(o => (o.getAttribute('text') || o.textContent || '').trim()).filter(Boolean);
    const value = base(el) === 'UI5-CHECKBOX' ? (el.checked ? 'true' : '') : String((el.selectedOption && el.selectedOption.textContent) || el.value || '').trim();
    // A text box with a list behind an arrow (HCLTech: Title, State, Nationality; data-testid=value-help-input)
    // is a dropdown: opened and picked from, never typed into.
    const kind = base(el) === 'UI5-INPUT' && el.hasAttribute('show-suggestions') ? 'valuehelp' : kinds[base(el)];
    // Its section ("Work Experience 1", "Education 1"), read as the userscript reads it: a bare
    // "Start Date" is that job's or that school's, never the availability date (Wipro, 2026-12-16).
    const group = window.__jabGroupOf ? (window.__jabGroupOf(el) || '') : '';
    return {i, kind, label, value, group, options: opts, required: !!(el.required || (l && l.hasAttribute('required'))),
            disabled: !!(el.disabled || el.readonly), invalid: /^(Error|Negative)$/.test(el.valueState || el.getAttribute('value-state') || ''), format: el.getAttribute('format-pattern') || el.getAttribute('placeholder') || ''}; }); }"""


_UI5_ASK_TYPE = {"valuehelp": "select", "combobox": "select", "date": "text"}


def _ui5(page, i: int):
    return page.evaluate_handle("i => (window.__jabUi5 || [])[i] || null", i).as_element()


def _ui5_refind(page, label: str, wait_s: float = 15):
    """A field again after the page redrew itself (a step re-rendered: every handle gone): (index,
    element) once the field with this label is back, else (None, None)."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            for g in page.evaluate(_UI5_SCAN_JS):
                if g["label"] == label:
                    return g["i"], _ui5(page, g["i"])
        except Exception:  # noqa: BLE001 - navigating
            pass
        time.sleep(0.5)
    return None, None


def _ui5_value(page, i: int) -> str:
    return page.evaluate("""i => { const el = (window.__jabUi5 || [])[i]; if (!el) return ''; return String((el.selectedOption && el.selectedOption.textContent)
        || (/^UI5-CHECKBOX/.test(el.tagName) ? (el.checked ? 'true' : '') : el.value) || '').trim(); }""", i)


_UI5_ROWS_JS = """el => [...el.querySelectorAll('*')].filter(x => /^UI5-SUGGESTION-ITEM/.test(x.tagName)).map(x => {
    const li = x.shadowRoot && x.shadowRoot.querySelector('li[role=option]');
    return li && li.getBoundingClientRect().height > 0 ? (li.textContent || '').replace(/\\s+/g, ' ').trim() : null; })"""


def _ui5_rows(el) -> list:
    """A value-help field's list as shown now: one text per row (None for a row not drawn), read in
    one call (251 countries one by one took minutes, 2026-12-16)."""
    try:
        return el.evaluate(_UI5_ROWS_JS) or []
    except Exception:  # noqa: BLE001
        return []


def _ui5_list_items(page, el=None) -> list:
    """The rows of a list open now, drawn outside the field (UI5-SELECT / COMBOBOX popovers)."""
    items = page.locator("ui5-li:visible, ui5-li-custom:visible, [role=option]:visible")
    return [items.nth(k) for k in range(min(items.count(), 400))]


def _ui5_options(page, f: dict) -> list[str]:
    """A list's real options: its own items, or (filled on opening: State after Country) the items its
    list shows once opened by its arrow."""
    if f["options"] and f["kind"] != "valuehelp":
        return f["options"]
    try:
        el = _ui5(page, f["i"])
        _ui5_open(page, f["i"], el)
        out = [re.sub(r"\s+", " ", it.text_content() or "").strip() for it in _ui5_list_items(page, el)]
        _ui5_close(page, f["i"], el)
        return [o for o in out if o]
    except Exception:  # noqa: BLE001
        return []


def _ui5_open(page, i: int, el) -> list:
    """Open a field's list and return its rows. A value-help box (HCLTech) opens only by a real click
    on the button inside its arrow (ui5-button[slot=icon] > button.ui5-button-root); clicking the
    box, F4 or Alt+Down open nothing (inspected 2026-12-16). Anything else opens by a click on itself."""
    btn = el.query_selector("[slot=icon] button.ui5-button-root") if el is not None else None
    if btn is None:
        el.click(timeout=4000)
        time.sleep(0.8)
        return []
    rows: list = _ui5_rows(el)
    for _attempt in range(2):  # a first open can be swallowed while the page is still busy: once more
        if any(rows):
            break
        try:
            btn.click(timeout=2500)
        except Exception:  # noqa: BLE001 - covered (the cookie manager's layer): the arrow's own click
            el.evaluate("e => { const b = [...e.children].find(c => /^UI5-BUTTON/.test(c.tagName)); b && b.click(); }")
        for _ in range(25):  # the rows are drawn a moment after the list opens (State: after a fetch)
            rows = _ui5_rows(el)
            if any(rows):
                break
            time.sleep(0.2)
    return rows


def _ui5_close(page, i: int, el) -> None:
    """Shut a list left open without a pick."""
    try:
        if any(_ui5_rows(el)):
            page.keyboard.press("Escape")
            time.sleep(0.2)
    except Exception:  # noqa: BLE001
        pass


def _ui5_pick_row(el, k: int) -> None:
    """Click row ``k`` of a value-help field's open list (scrolled into view first: India is row 100)."""
    row = el.evaluate_handle(
        "(el, k) => { const it = [...el.querySelectorAll('*')].filter(x => /^UI5-SUGGESTION-ITEM/.test(x.tagName))[k];"
        " return it && it.shadowRoot && it.shadowRoot.querySelector('li[role=option]'); }", k).as_element()
    try:
        row.scroll_into_view_if_needed(timeout=3000)
        row.click(timeout=3000)
    except Exception:  # noqa: BLE001 - covered (the cookie manager's layer): the row's own click
        row.evaluate("li => li.click()")


def _country_of(countries: list[str], demonym) -> int | None:
    """A nationality list that holds countries (HCLTech): "Indian" is India, "Nigerian" Nigeria,
    the longest country the answer starts with."""
    from src.autofill.matcher import norm

    w = norm(str(demonym or ""))
    hits = [(len(norm(c)), j) for j, c in enumerate(countries) if len(norm(c)) >= 4 and w.startswith(norm(c))]
    return max(hits)[1] if hits else None


#: A bachelor's degree as written on a resume (B.Tech, BE, B.Sc, BCA, Bachelor of ...).
_BACHELOR = re.compile(r"^\s*(b\.?\s?(tech|e|sc|s|a|com|ca|ba|eng)\b|bachelor)", re.I)


def _degree_level(options: list[str], degree) -> int | None:
    """A degree answered on a list of levels (HCLTech: no B.Tech, but Graduation): a bachelor's
    picks "Bachelor..." (not an EU-only one) if listed, else "Graduation" / "Graduate"; never
    "Undergraduate" (in India that reads as still studying)."""
    if not _BACHELOR.search(str(degree or "")):
        return None
    texts = [str(o).strip() for o in options]
    for pat in (r"^bachelor(?!.*\(eu\))", r"^graduation$", r"^graduate( degree)?$"):
        j = next((k for k, t in enumerate(texts) if re.search(pat, t, re.I)), None)
        if j is not None:
            return j
    return None


def _ui5_date(value: str, fmt: str) -> str:
    """A date in the box's own pattern ("MMM d, yyyy" -> "Mar 4, 2000")."""
    from dateutil import parser as dparser

    text = str(value).strip()
    try:  # ISO (2000-03-04) is year-month-day; anything else is read day first, as written in India
        d = dparser.parse(text, dayfirst=not re.match(r"^\d{4}-\d{1,2}-\d{1,2}", text))
    except (ValueError, OverflowError):
        return str(value)
    py = (fmt or "MMM d, yyyy").replace("yyyy", "%Y").replace("MMMM", "%B").replace("MMM", "%b").replace("MM", "%m")
    py = re.sub(r"(?<!%)dd", "%d", py)
    py = re.sub(r"(?<![%a-zA-Z])d(?![a-zA-Z])", "DAY", py)
    return d.strftime(py).replace("DAY", str(d.day))


def _ui5_fill(page, f: dict, value, log=None) -> bool:
    """Fill one UI5 field the way its kind is filled, then read it back."""
    from src.autofill.matcher import norm

    i, kind = f["i"], f["kind"]
    want = value[0] if isinstance(value, list) and value else value
    try:
        el = _ui5(page, i)
        if el is None or not el.evaluate("e => e.isConnected"):
            i, el = _ui5_refind(page, f["label"])
            if el is None:
                return False
            f = dict(f, i=i)
        if kind == "valuehelp":
            # Opened by its arrow, the real rows read, the matching row clicked: never typed into
            # (operator, 2026-12-16: "it doesn't open the dropdown, it types values instead").
            rows = _ui5_open(page, i, el)
            shown = [r or "" for r in rows]
            j = None
            if any(shown) and re.search(r"education|qualification|degree", f["label"], re.I):
                # A degree level first: the matcher reads B.Tech as "Bachelor(EU)" (HCLTech, 2026-12-16).
                j = _degree_level(shown, want)
            if j is None and any(shown):
                j = _sr_pick(shown, value)
            if j is None and any(shown) and re.search(r"nationality|citizenship", f["label"], re.I):
                j = _country_of(shown, want)
            if j is None:
                if log:
                    log.info("atsapply_ui5_no_match", question=f["label"][:80], value=str(value)[:60], options=[r for r in shown if r][:12])
                _ui5_close(page, i, el)
                return False
            _ui5_pick_row(el, j)
            for _ in range(10):
                time.sleep(0.2)
                if norm(_ui5_value(page, i)) == norm(shown[j]):
                    return True
            return False
        if kind in ("select", "combobox"):
            opts = f.get("read_options") or []
            j = _sr_pick(opts, value) if opts else None
            if j is None:
                return False
            target = opts[j]
            el.click(timeout=4000)
            time.sleep(1.0)
            if kind == "combobox":  # a long list (countries, states): typed to narrow it, then the item clicked
                inner = el.evaluate_handle("e => e.shadowRoot && e.shadowRoot.querySelector('input')").as_element()
                if inner is not None:
                    inner.fill(target[:30])
                    time.sleep(1.0)
            hit = next((it for it in _ui5_list_items(page) if norm(it.text_content() or "") == norm(target)), None)
            if hit is None:
                page.keyboard.press("Escape")
                return False
            hit.click(timeout=4000)
            time.sleep(0.8)
            return norm(_ui5_value(page, i)) == norm(target)
        if kind == "date":
            text = _ui5_date(str(want), f.get("format") or "")
            # The real box is two shadows down (ui5-date-picker > ui5-input > input): Playwright's
            # query pierces them (a fill on the picker itself is refused, 2026-12-16).
            inner = el.query_selector("input")
            (inner or el).fill(text)
            (inner or el).press("Enter")
            time.sleep(0.5)
            # Read back from the box itself: the page's list of boxes can be gone by now (Wipro,
            # 2026-12-16: "reading '2' of undefined" after a good fill, and the date was asked).
            return bool(el.evaluate("e => !!e.value && e.valueState !== 'Error' && e.valueState !== 'Negative'"))
        if kind == "checkbox":
            if _ui5_value(page, i) != "true":
                el.click(timeout=4000)
            return _ui5_value(page, i) == "true"
        inner = el.query_selector("input, textarea")
        (inner or el).fill(str(want))
        (inner or el).press("Tab")
        time.sleep(0.3)
        return norm(_ui5_value(page, i)) == norm(str(want))
    except Exception as exc:  # noqa: BLE001 - asked instead
        if log:
            log.info("atsapply_ui5_fill_failed", question=f["label"][:80], error=str(exc)[:200])
        try:
            page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        return False


#: SuccessFactors' own picklists on its one-page form (Wipro): a text box that opens a list of 100
#: at a time, narrows it as letters are typed, and on losing focus takes its first suggestion
#: (2026-12-16: "India" typed, left: "British Indian Ocean Territory"). Driven here, one at a time.
_SF_PICKLISTS_JS = """() => { window.__jabPick = [...document.querySelectorAll('input.rcmpaginatedselectinput[role=combobox]')]
    .filter(e => e.offsetWidth || e.offsetHeight);
  return window.__jabPick.map((e, i) => ({i, id: e.id, list: e.getAttribute('aria-controls') || '',
    label: (e.getAttribute('aria-label') || e.title || '').replace(/\\s+/g, ' ').trim(), value: (e.value || '').trim(),
    required: e.getAttribute('aria-required') === 'true',
    group: window.__jabGroupOf ? (window.__jabGroupOf(e) || '') : '', disabled: !!(e.disabled || e.readOnly)})); }"""
_SF_LIST_JS = """(id) => { const l = document.getElementById(id); if (!l || !(l.offsetWidth || l.offsetHeight)) return null;
  return [...l.querySelectorAll('[role=option]')].filter(o => o.offsetWidth || o.offsetHeight).map(o => (o.textContent || '').replace(/\\s+/g, ' ').trim()); }"""
_SF_PRESS_JS = """(e) => { for (const t of ['mousedown', 'mouseup', 'click']) e.dispatchEvent(new MouseEvent(t, {bubbles: true})); }"""
_SF_TYPE_JS = """(e, text) => { const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  e.focus(); set.call(e, text); e.dispatchEvent(new Event('input', {bubbles: true}));
  e.dispatchEvent(new KeyboardEvent('keyup', {key: text.slice(-1) || 'Backspace', bubbles: true})); }"""
_SF_CLICK_ROW_JS = """([id, k]) => { const l = document.getElementById(id);
  const o = l && [...l.querySelectorAll('[role=option]')].filter(x => x.offsetWidth || x.offsetHeight)[k];
  if (!o) return false; for (const t of ['mousedown', 'mouseup', 'click']) o.dispatchEvent(new MouseEvent(t, {bubbles: true})); return true; }"""


def _sf_rows(page, list_id: str, wait_s: float) -> list[str]:
    """The picklist's rows once drawn (it redraws after each search: gone for a moment)."""
    deadline = time.monotonic() + wait_s
    while True:
        rows = page.evaluate(_SF_LIST_JS, list_id)
        if rows:
            return rows
        if time.monotonic() >= deadline:
            return []
        time.sleep(0.25)


def _sf_pick_value(page, box, f: dict, value) -> bool:
    """Choose ``value`` in one picklist: from its first page, else typed and picked from what it
    narrows to (the exact row, never a longer one that holds the letters); read back."""
    from src.autofill.matcher import norm

    want = value[0] if isinstance(value, list) and value else value
    rows = _sf_rows(page, f["list"], 0.5)
    j = _sr_pick(rows, value) if rows else None
    if j is None:
        box.evaluate(_SF_TYPE_JS, str(want))
        deadline = time.monotonic() + 8
        while j is None and time.monotonic() < deadline:
            time.sleep(0.4)
            rows = page.evaluate(_SF_LIST_JS, f["list"]) or []
            j = _sr_pick(rows, value) if rows else None
    if j is None:
        box.evaluate(_SF_TYPE_JS, "")  # emptied first: left typed, losing focus takes the first row
        page.keyboard.press("Escape")
        return False
    page.evaluate(_SF_CLICK_ROW_JS, [f["list"], j])
    for _ in range(10):
        time.sleep(0.2)
        if norm(box.input_value(timeout=2000)) == norm(rows[j]):
            return True
    return False


def _still_empty(asks: dict[str, dict], boxes: list[dict]) -> dict[str, dict]:
    """The questions whose box is still empty (a filled-but-unsure answer is kept to confirm)."""
    now = {g["label"].rstrip(" *"): g["value"] for g in boxes}
    return {k: a for k, a in asks.items() if a.get("doubt") or not now.get(k)}


def _sf_picklists(page, job_id: str, log=None) -> dict[str, dict]:
    """Every empty SuccessFactors picklist, in page order: its options read, its answer asked of
    the matcher, then chosen. Returns the required ones it could not answer (asked)."""
    asks: dict[str, dict] = {}
    done: set[str] = set()
    for _ in range(60):
        try:
            f = next((g for g in page.evaluate(_SF_PICKLISTS_JS) if g["label"] and not g["disabled"]
                      and not g["value"] and g["id"] not in done), None)
        except Exception:  # noqa: BLE001 - redrawing
            time.sleep(0.5)
            continue
        if f is None:
            break
        done.add(f["id"])
        label = f["label"].rstrip(" *")
        box = page.locator(f"[id='{f['id']}']").first
        try:
            # A list not drawn yet (2026-12-17: "legally authorized?" asked with no options):
            # opened again, up to 3 times.
            options = []
            for _ in range(3):
                box.evaluate(_SF_PRESS_JS)
                options = _sf_rows(page, f["list"], 4)
                if options:
                    break
                page.keyboard.press("Escape")
                time.sleep(1)
            body = {"url": page.url, "job_id": job_id, "auto": True,
                    "fields": [{"ref": "p0", "label": label, "type": "combobox", "options": options,
                                "required": f["required"], "group": f["group"]}]}
            r = _forward_ats({"url": f"{ENDPOINT}/autofill/match", "method": "POST",
                              "headers": {"Content-Type": "application/json", "X-JAB": "1"}, "data": json.dumps(body)})
            d = next(iter(json.loads(r.get("text") or "{}").get("decisions", [])), {}) or {}
            action, value = d.get("action"), d.get("value")
            ok = False
            if action in ("fill", "review") and value not in (None, "", []):
                ok = _sf_pick_value(page, box, f, value)
            else:
                page.keyboard.press("Escape")
        except Exception as exc:  # noqa: BLE001 - one field never ends the job: it is asked
            ok, action, value, options = False, "error", None, []
            if log:
                log.info("atsapply_sf_picklist_failed", question=label[:80], error=str(exc)[:200])
        if log:
            log.info("atsapply_sf_picklist", question=label[:80], value=str(value)[:60], filled=ok)
        if f["required"] and not ok and action != "skip":
            asks[label] = {"question": label, "answer": None, "type": "select", "options": options[:40]}
        elif ok and action == "review":
            asks[label] = {"question": label, "answer": value if isinstance(value, list) else str(value),
                           "type": "select", "options": options[:40], "doubt": True}
    # The page redraws a box while it is read (a new box, a new id): the new one is filled on a
    # later pass, and a question kept for the old one would be asked though answered (Wipro
    # 220937, 2026-12-17: "legally authorized?" filled Yes, and asked).
    try:
        asks = _still_empty(asks, page.evaluate(_SF_PICKLISTS_JS))
    except Exception:  # noqa: BLE001 - redrawing: the questions stand
        pass
    return asks


def norm_opt(text: str) -> bool:
    """A real row (not the "No Selection" placeholder)."""
    return bool(text) and text.strip().lower() not in ("no selection", "select", "please select")


def successfactors_questions(page, job_id: str, log=None) -> list[dict]:
    """This step's UI5 fields, one at a time in page order, the way a person does it: a list is
    opened, read, its answer clicked and checked, then the next field (operator, 2026-12-16: "go in
    the order the page gives; it opens and doesn't click"). The page is read again after each field:
    a choice redraws or unlocks the ones after it (State after Country, City after State).
    Returns what must be asked on Telegram, with the real options."""
    # Its one-page form's picklists first (Wipro), in page order.
    asks: dict[str, dict] = _sf_picklists(page, job_id, log)
    done: set[str] = set()
    # SAP's own cookie banner sits over the lower fields (2026-12-16): cleared first, like the job page's.
    try:
        page.get_by_role("button", name=re.compile(r"^\s*accept all( cookies)?\s*$", re.I)).first.click(timeout=1500)
    except Exception:  # noqa: BLE001 - no banner
        pass
    for _ in range(60):
        f = next((g for g in page.evaluate(_UI5_SCAN_JS) if g["label"] and not g["disabled"]
                  and (not g["value"] or g["invalid"]) and g["label"] not in done), None)
        if f is None:
            break
        done.add(f["label"])
        label = f["label"].rstrip(" *")
        el = _ui5(page, f["i"])
        options = f["options"]
        if f["kind"] == "valuehelp":
            try:
                options = [r for r in _ui5_open(page, f["i"], el) if r]  # left open: the answer is clicked next
            except Exception as exc:  # noqa: BLE001 - one field never ends the job: it is asked
                if log:
                    log.info("atsapply_ui5_open_failed", question=label[:80], error=str(exc)[:200])
                options = []
        elif f["kind"] in ("select", "combobox", "multiselect") and not options:
            options = _ui5_options(page, f)
        f["read_options"] = options
        kind = {"combobox": "select", "valuehelp": "select", "multiselect": "multiselect"}.get(f["kind"], f["kind"])
        body = {"url": page.url, "job_id": job_id, "auto": True,
                "fields": [{"ref": "u0", "label": label, "type": kind, "options": options, "required": f["required"],
                            "group": f.get("group") or ""}]}
        r = _forward_ats({"url": f"{ENDPOINT}/autofill/match", "method": "POST",
                          "headers": {"Content-Type": "application/json", "X-JAB": "1"}, "data": json.dumps(body)})
        d = next(iter(json.loads(r.get("text") or "{}").get("decisions", [])), {}) or {}
        action, value = d.get("action"), d.get("value")
        ask_type = _UI5_ASK_TYPE.get(f["kind"], f["kind"])
        if action not in ("fill", "review") or value in (None, "", []):
            _ui5_close(page, f["i"], el)
            if f["invalid"] and f["value"] and not f["required"]:
                # A wrong value someone put in (the userscript's "Yes" in a date box): emptied, as it
                # was; the site refuses Next while it is there.
                try:
                    box = el.query_selector("input, textarea")
                    if box is not None:
                        box.fill("")
                        box.press("Tab")
                except Exception:  # noqa: BLE001
                    pass
            if f["required"] and action != "skip":
                asks[label] = {"question": label, "answer": None, "type": ask_type, "options": options[:40]}
            continue
        ok = _ui5_fill(page, f, value, log)
        if log:
            log.info("atsapply_ui5_field", question=label[:80], kind=f["kind"], value=str(value)[:60], filled=ok)
        if not ok and f["required"]:
            asks[label] = {"question": label, "answer": None, "type": ask_type, "options": options[:40]}
        elif ok and action == "review":
            asks[label] = {"question": label, "answer": value if isinstance(value, list) else str(value),
                           "type": ask_type, "options": options[:40], "doubt": True}
    return list(asks.values())


def _sr_pick(texts: list[str], value) -> int | None:
    from src.autofill.matcher import norm
    wants = [norm(str(v)) for v in (value if isinstance(value, list) else [value])]
    opts = [norm(t) for t in texts]
    for w in wants:
        for j, o in enumerate(opts):
            if o == w:
                return j
    # Then whole words, never letters: "male" is inside "female".
    for w in wants:
        ww = set(w.split())
        if re.fullmatch(r"[\d ]+", w):
            continue  # a bare number is not the band it is written in: "2" is in "0 to 2" and "2 to 4"
        for j, o in enumerate(opts):
            if ww and o and (ww <= set(o.split()) or set(o.split()) <= ww):
                return j
    return None


def _sr_choose(page, box, items, j: int, text: str) -> bool:
    """Pick option ``j`` of an open SmartRecruiters list, and check the box shows it.

    The list's options never hold still (Tieto, 2026-12-16: "element is not stable" on every
    pick), so a plain click waits for nothing and fails, and the list left open then covers the
    next fields ("intercepts pointer events"): one bad pick took three answers with it. The
    option is clicked anyway once it has had a moment; if the box still doesn't show it, the
    option is typed and taken with the keyboard. A list is never left open."""
    from src.autofill.matcher import norm

    def took() -> bool:
        time.sleep(0.5)
        try:
            return norm(box.input_value() or "") == norm(text)
        except Exception:  # noqa: BLE001
            return False

    for force in (False, True):
        try:
            items.nth(j).click(timeout=1500, force=force)
            if took():
                return True
        except Exception:  # noqa: BLE001 - the next way is tried
            pass
    try:
        box.fill(text[:40])
        time.sleep(1.0)
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        if took():
            return True
    except Exception:  # noqa: BLE001
        pass
    page.keyboard.press("Escape")
    try:  # the keyboard may have taken another option: a wrong answer never stays in the box
        if box.input_value():
            box.fill("")
            box.press("Tab")
    except Exception:  # noqa: BLE001
        pass
    return False


def _sr_multi(page, host, value) -> bool:
    """Each answer of a multi-select picked from its list in turn; each must show as a chip."""
    from src.autofill.matcher import norm

    box, items = host.locator("input").first, page.locator("spl-dropdown-item:visible")
    ok = True
    for v in (value if isinstance(value, list) else [value]):
        box.click(timeout=3000)
        time.sleep(1.0)
        texts = [re.sub(r"\s+", " ", items.nth(k).text_content() or "").strip() for k in range(min(items.count(), 300))]
        j = _sr_pick(texts, v)
        if j is None:
            page.keyboard.press("Escape")
            ok = False
            continue
        if any(norm(t) == norm(texts[j]) for t in _sr_tags(host)):
            page.keyboard.press("Escape")  # chosen already: the list is a set of switches, a click takes it off
            continue
        for force in (False, True):
            try:
                items.nth(j).click(timeout=1500, force=force)
                break
            except Exception:  # noqa: BLE001 - the options never hold still (see _sr_choose)
                continue
        time.sleep(0.5)
        page.keyboard.press("Escape")
        time.sleep(0.3)
        ok = ok and any(norm(t).startswith(norm(texts[j])) for t in _sr_tags(host))
    return ok


#: The picks a multi-select shows: its chips (SPL-TAG) inside its shadow roots. Its plain text never
#: holds them, so a pick that took was called failed (LinkedIn's "worked at LinkedIn or Microsoft?":
#: "Not Applicable" picked, the job ended "a known answer didn't go in", 2026-12-23). A chip's words are
#: its own text or, where the site gives it none, its label (Sutherland's skill lists, 2026-12-26: read
#: as empty chips, every pick was called failed and three jobs were given up).
_SR_TAGS_JS = """h => { const roots = [h]; if (h.shadowRoot) roots.push(h.shadowRoot); const out = [];
  for (let i = 0; i < roots.length; i++) for (const el of roots[i].querySelectorAll('*')) {
    if (el.shadowRoot) roots.push(el.shadowRoot);
    if (el.tagName === 'SPL-TAG') out.push((el.textContent || '').replace(/\\s+/g, ' ').replace(/Remove[\\s\\S]*$/, '').trim() || (el.getAttribute('label') || '').trim()); }
  return out; }"""


def _sr_tags(host) -> list[str]:
    try:
        return [t for t in host.evaluate(_SR_TAGS_JS) if t]
    except Exception:  # noqa: BLE001
        return []


def _sr_fill(page, host, f: dict, value, log=None) -> bool:
    """Fill one SmartRecruiters component. A failure is logged with why (the list seen, the error),
    so a field that never fills can be fixed from the log (NielsenIQ, Tieto, 2026-12-14)."""
    def why(reason: str, **kw) -> bool:
        if log:
            log.info("atsapply_smartrecruiters_fill_failed", question=f["label"][:80], type=f["type"], tag=f.get("tag"),
                     value=str(value)[:60], reason=reason, options=[o[:40] for o in f.get("options", [])[:12]], **kw)
        return False
    try:
        if f["type"] == "radio":
            j = _sr_pick(f["options"], value)
            if j is None:
                return why("no radio matches the value")
            host.locator("spl-radio").nth(j).click(timeout=3000)
            return True
        if f["type"] == "checkbox":
            if not (str(value).lower() in ("true", "yes", "1", "checked", "on") or value is True):
                return True
            # Only when not ticked yet: the userscript ticks a required consent on its own (#331), and
            # a second click took it off again (NielsenIQ's privacy box, 2026-12-16). Then checked.
            def ticked() -> bool:
                return (host.get_attribute("value") or "") == "true" or host.locator("input:checked").count() > 0
            if ticked():
                return True
            host.click(timeout=3000)
            time.sleep(0.4)
            if not ticked():
                host.locator("input").first.check(timeout=3000, force=True)
            return ticked() or why("the box would not stay ticked")
        if f["type"] == "multiselect":
            return _sr_multi(page, host, value) or why("not every pick took")
        if f["type"] == "select":
            box = host.locator("input").first
            items = page.locator("spl-dropdown-item:visible")
            texts: list[str] = []
            # The list may not open on the first click (focus left on it by the reader), and a long
            # one opens only once typed into: click, then click again, then type the answer (LinkedIn's Gender).
            for attempt in range(3):
                if attempt < 2:
                    box.click(timeout=3000)
                else:
                    box.fill(str(value[0] if isinstance(value, list) else value)[:20])
                time.sleep(1.0)
                texts = [re.sub(r"\s+", " ", items.nth(k).text_content() or "").strip() for k in range(min(items.count(), 200))]
                if texts:
                    break
            j = _sr_pick(texts, value)
            if j is None:
                page.keyboard.press("Escape")
                return why("no listed option matches the value" if texts else "the list never opened",
                           listed=[t[:40] for t in texts[:12]])
            if asked_as(box.input_value()) == asked_as(texts[j]):
                page.keyboard.press("Escape")  # in the box already: a click on the chosen option takes it off
                return True
            return _sr_choose(page, box, items, j, texts[j]) or why("the option would not take", listed=[texts[j][:40]])
        box = host.locator("input, textarea").first
        box.click(timeout=3000)
        box.fill(str(value))
        box.press("Tab")
        return True
    except Exception as exc:  # noqa: BLE001
        try:
            page.keyboard.press("Escape")  # an open list would cover the fields after it
        except Exception:  # noqa: BLE001
            pass
        return why("error: " + str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__)


#: The AI's answers for the job being applied to ({"question", "value"}): some hold for this job only
#: and are never saved, and all of them must reach this form. Emptied when the next job starts.
_RUN_ANSWERS: list[dict] = []
#: The fact each question of this application lacks (#443), by asked_as: asked for with the ones the job waits for.
_RUN_FACTS: dict[str, dict] = {}


def with_facts(asks: list[dict]) -> list[dict]:
    """The asks a job waits for, each with the fact its answer is to be saved as."""
    return [{**a, "fact": fact} if (fact := _RUN_FACTS.get(asked_as(a.get("question") or ""))) else a for a in asks]


def _oracle_enter(page, job: dict) -> str:
    from src.autofill.facts import load_facts

    try:
        page.set_viewport_size(VIEWPORT)
    except Exception:  # noqa: BLE001 - the form is still tried
        pass
    return oracle_site.enter(page, job["apply_url"], job.get("company") or "",
                             str((load_facts().values or {}).get("email") or ""), sites.CLOSED)


def _oracle_first(page, job: dict, note: dict, log):
    """What an Oracle step needs before its questions: this job's resume in its box, wherever the
    company puts it, and the identity document. An Outcome only when the job must stop."""
    if not note.get("resume") and (box := oracle_site.resume_box(page)):
        with oracle_site.upload_saved(page, settings.resume_filename) as saved:
            mark = _upload_resume(page, job["job_id"], box)
        if not mark or not saved():
            return _fail(page, job, "resume", "skipped", "the tailored resume did not upload")
        note["resume"] = f"attached {mark}"
    from src.autofill.facts import load_facts

    known = load_facts().values or {}
    oracle_site.phone(page, str(known.get("phone") or ""), str(known.get("phone_country_code") or ""))
    if missing := oracle_site.identity(page, job["job_id"], _forward_ats, ENDPOINT):
        return _fail(page, job, "identity", "skipped", "the site requires an identity document that is not saved", missing)
    if missing := oracle_site.entries(page, job["job_id"], _forward_ats, ENDPOINT, _sr_pick):
        return _fail(page, job, "history", "skipped", "a job or degree entry could not be filled", missing)
    return None


def oracle_questions(page, job_id: str, log=None) -> list[dict]:
    return oracle_site.questions(page, job_id, _forward_ats, ENDPOINT, _sr_pick, log)


def _run_answer(question: str, f: dict):
    """This run's answer to the question, as this field takes it; None when there is none."""
    from src.autoapply.reader import fit

    return fit(_RUN_ANSWERS, question, f)


def _forward_ats(page_request: dict) -> dict:
    """The userscript's requests; a question a site refused to leave empty goes as required, and
    one with no saved answer gets the AI's answer of this run."""
    matching = (page_request.get("url") or "").endswith("/autofill/match") and page_request.get("data")
    if matching:
        page_request = dict(page_request, data=demanded.mark(page_request["data"]))
    reply = _forward(page_request)
    if matching:
        from src.autoapply.reader import heard

        heard(page_request, reply)
    if not (matching and _RUN_ANSWERS):
        return reply
    from src.autoapply.reader import fill_unknown

    return fill_unknown(page_request, reply, _RUN_ANSWERS)


def _fail(page, job: dict, tag: str, status: str, detail: str, questions: list[str] | None = None) -> Outcome:
    shot = record_failure(page, job["job_id"], tag, detail, questions, job.get("url", ""))
    return Outcome(status, detail, shot, list(questions or []))


VIEWPORT = {"width": 1280, "height": 900}
#: How long after Submit the site has to say it received the application.
CONFIRM_WAIT_S = 40.0


def _open_form(page, site: sites.Site, url: str) -> str:
    """Open the job's form. Returns "form", "closed", "login" or "none".

    The bot's Edge stays minimised, which leaves a page a viewport of a few pixels:
    forms then lay out wrongly and screenshots come out empty. The tab gets a desktop
    viewport by emulation, so no window ever appears."""
    try:
        page.set_viewport_size(VIEWPORT)
    except Exception:  # noqa: BLE001 - the form is still tried
        pass
    if site.name == "successfactors":
        _sf_switch(page, url)
    if site.name == "workday":
        return _wd_enter(page, url)
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception as exc:  # noqa: BLE001
        # The last job's page held on to the tab ("Leave site?", a late redirect): the
        # navigation is aborted, not failed. Once more, after it has let go.
        if "ERR_ABORTED" not in str(exc):
            raise
        time.sleep(1.5)
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:  # noqa: BLE001 - busy pages never go idle; the form is usually there anyway
        pass
    if resp is not None and resp.status in (404, 410):
        return "closed"
    if site.name == "successfactors":
        # Its first step may hold a single upload box: the form, however few fields it shows.
        return _sf_enter(page, url)
    for attempt in range(2):
        fields = page.evaluate(_FIELDS_JS)
        text = _text(page, 6000)
        if page.query_selector("input[type=password]") and fields < 6 or sites.LOGIN.search(text):
            return "login"
        # A closed job: Greenhouse sends us to the list of openings, whose search filters look like a
        # form; an application form always has its upload box.
        if sites.CLOSED.search(text) and (fields < 3 or not page.query_selector("input[type=file]")):
            return "closed"
        if fields >= 3:
            return "form"
        if attempt == 0:
            opener = find_button(page, site.opener)
            if opener is None:
                break
            opener.click()
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:  # noqa: BLE001
                pass
            # A form drawn by script after the click (SmartRecruiters): up to 15 s for its fields.
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and page.evaluate(_FIELDS_JS) < 3:
                time.sleep(0.5)
    return "none"


#: The job page's Apply link: "Apply now", or "Apply now »" (Swiss Re, 2026-12-23).
_SF_APPLY = re.compile(r"^\s*apply now\W*$", re.I)
#: The manual "Apply Now" item of the older layout's Apply menu (EY, 2026-12-24).
_SF_MANUAL = "#applyOption-top-manual, #applyOption-bottom-manual"
_SF_LOGIN_JS = "() => !!document.querySelector('input[type=password]:not([id^=fbclc])')"


_SF_BUSY_JS = ("() => [...document.querySelectorAll('*')].some(e => e.offsetWidth && "
               "/^\\s*Loading\\.*\\s*$/.test(e.textContent || '') && e.children.length < 3)")


#: The company's cookie-settings frame put back as new: with the bot attached it can stay unloaded
#: for good (Wipro, 2026-12-16: never navigated, "Loading..." over the form for minutes, every
#: click blocked); a fresh copy of the same frame loads and the page goes on at once.
_SF_COOKIE_FRAME_JS = """() => { const f = document.getElementById('cookiemanageriframe');
    if (!f) return false; f.replaceWith(f.cloneNode()); return true; }"""


def _sf_cookie_frame(page) -> bool:
    try:
        return bool(page.evaluate(_SF_COOKIE_FRAME_JS))
    except Exception:  # noqa: BLE001 - navigating
        return False


def _sf_unstick(page, seconds: float = 8) -> None:
    """SuccessFactors shows "Loading..." over the whole page until its hidden frames (a company's
    cookie-settings frame) have loaded. With the bot attached, Edge sometimes holds such a frame
    paused, waiting for a go that never comes (2026-12-16: the same page loaded at once in a tab
    with nothing attached). Each frame gets its go at once; then the page is waited for a few seconds
    only: the "Loading..." line can stay up for good while the form under it works (2026-12-16: the
    bot sat 30 s on it before every step)."""
    deadline = time.monotonic() + seconds
    nudged = False
    while time.monotonic() < deadline:
        try:
            if not page.evaluate(_SF_BUSY_JS):
                return
        except Exception:  # noqa: BLE001 - navigating
            pass
        if not nudged:
            for f in page.frames[1:]:
                try:
                    page.context.new_cdp_session(f).send("Runtime.runIfWaitingForDebugger")
                except Exception:  # noqa: BLE001 - a frame in the page's own process: nothing to resume
                    pass
            _sf_cookie_frame(page)
            nudged = True
        time.sleep(0.5)


#: HCLTech's first step, "1. Getting Started", alone: never the words in a job's description
#: ("Getting started with ADK" in 201571's read as the form: Apply was never clicked, 2026-12-16).
_SF_FIRST_STEP = re.compile(r"^\s*(\d+\.\s*)?getting started\s*$", re.I)


def _sf_wait(page, wanted: tuple[str, ...], seconds: float) -> str | None:
    """Which SuccessFactors page this is, once it is one of ``wanted``: the company's job page
    ("job"), the application ("form") or the sign-in ("login"); None after ``seconds``."""
    deadline = time.monotonic() + seconds
    stuck_at = time.monotonic()
    while time.monotonic() < deadline:
        try:
            # The one-page application (Wipro: "Expand all sections") or the step-by-step one
            # (HCLTech: "Job Application", "1. Getting Started", Next).
            # A step-by-step application started before reopens at the step it stopped on: its
            # "Job Application" heading is on every step.
            if "form" in wanted and (page.get_by_text("Expand all sections").count()
                                     or page.get_by_text(_SF_FIRST_STEP).count()
                                     or page.get_by_text("Job Application", exact=True).count()):
                return "form"
            if "login" in wanted and page.evaluate(_SF_LOGIN_JS):
                return "login"
            if "job" in wanted and (page.locator("#unifyApplyNowTopButton:visible").count()
                                    or page.locator(_SF_MANUAL).count()
                                    or page.locator("a[href*='/apply/']", has_text=_SF_APPLY).count()):
                return "job"
        except Exception:  # noqa: BLE001 - the page is navigating
            pass
        if time.monotonic() - stuck_at > 8:  # "Loading..." for 8 s: the cookie frame is put back new
            stuck_at = time.monotonic()
            try:
                if page.evaluate(_SF_BUSY_JS):
                    _sf_cookie_frame(page)
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.5)
    return None


def sf_password(url: str) -> str:
    """The SuccessFactors password for this company's site: each company runs its own copy with
    its own account, so ``SF_PASSWORD_<COMPANY>`` (careers.wipro.com -> SF_PASSWORD_WIPRO,
    careers.hcltech.com -> SF_PASSWORD_HCLTECH), else ``SF_PASSWORD``. Only ever from .env."""
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    parts = [p for p in host.split(".") if p not in ("www", "careers", "jobs", "com", "co", "in", "eu", "net", "org")]
    name = re.sub(r"[^A-Z0-9]", "", (parts[0] if parts else "").upper())
    return (os.environ.get(f"SF_PASSWORD_{name}", "") if name else "") or os.environ.get("SF_PASSWORD", "")


#: The company whose SuccessFactors account the Edge is signed in to (None: unknown, after a start).
_SF_SIGNED_IN: list[str | None] = [None]


def _sf_company(url: str) -> str:
    from urllib.parse import urlparse

    return (urlparse(url).hostname or "").lower()


def _sf_switch(page, url: str) -> None:
    """Signed out of SuccessFactors before a job at another company. HCLTech and Wipro share one
    SuccessFactors site (career55.sapsf.eu): signed in to one, signing in to the other ends on
    "An error occurred while processing your request" (2026-12-17: Wipro's jobs "no application
    form found" and a sign-in that hung, after HCLTech's). Its cookies cleared, each signs in
    fresh: HCLTech, Wipro, HCLTech all opened their forms."""
    company = _sf_company(url)
    if _SF_SIGNED_IN[0] == company:
        return
    try:
        cookies = [c for c in page.context.cookies() if "sapsf" in c["domain"] or "successfactors" in c["domain"]]
        for domain in sorted({c["domain"] for c in cookies}):
            page.context.clear_cookies(domain=domain)
    except Exception as exc:  # noqa: BLE001 - not signed out: the sign-in is tried as it is
        log.info("atsapply_sf_signout_failed", error=str(exc)[:200])
    _SF_SIGNED_IN[0] = company


def _sf_enter(page, url: str = "") -> str:
    """The application, from the job page; from the job page again (up to 3 times) after
    SuccessFactors' own error page ("An error occurred while processing your request") or a
    page that never stopped loading."""
    for attempt in range(3):
        where = _sf_enter_once(page, url)
        # A sign-in that did not go through (once seen: the first HCLTech job of a run, 201571,
        # and the next try went in) is tried again too, when there is a password to sign in with.
        if not url or where not in ("none", "login") or (where == "login" and not sf_password(url)):
            return where
        # Its error page, or "Loading..." that never ended (228124, 90 s): from the job page again.
        if attempt == 2:
            break
        log.info("atsapply_sf_retry", attempt=attempt + 1, where=where, error_page=bool(_SF_ERROR.search(_text(page, 3000))))
        _SF_SIGNED_IN[0] = None
        _sf_switch(page, url)
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    return where


_SF_ERROR = re.compile(r"an error occurred while processing your request", re.I)


def _sf_enter_once(page, url: str = "") -> str:
    """SAP SuccessFactors (#329): from the company's job page to the application.

    The job page (careers.wipro.com) has an "Apply now" button that opens a menu; its
    "Apply Now" (manual) item goes to the application, on the same tab. Signed in (the
    profile's Edge keeps the session across restarts), the application opens; signed out,
    the sign-in page shows: the operator's email and SF_PASSWORD from .env, if it is set,
    otherwise the job waits as "login". The application's sections start collapsed:
    "Expand all sections" shows every field for the userscript."""
    where = _sf_wait(page, ("job", "form", "login"), 30)
    if where is None:
        return "none"
    for name in ("Accept All", "Accept all", "Accept All Cookies"):
        try:
            page.get_by_role("button", name=name).first.click(timeout=1500)
            break
        except Exception:  # noqa: BLE001 - no cookie banner
            pass
    if where == "job":
        if sites.CLOSED.search(_text(page, 6000)):
            return "closed"
        if page.locator("#unifyApplyNowTopButton:visible").count():
            # Wipro: "Apply now" opens a menu; its "Apply Now" item is the manual application.
            # The menu can stay shut on a click made while the page still draws (2026-12-17).
            for _ in range(4):
                page.locator("#unifyApplyNowTopButton:visible").first.click(timeout=10000)
                try:
                    page.locator("#applyOption--manual:visible").first.click(timeout=5000)
                    break
                except Exception:  # noqa: BLE001 - not open yet
                    time.sleep(2)
            else:
                return "none"
        elif page.locator(_SF_MANUAL).count():
            # EY: "Apply now" opens a menu; its manual item does nothing until that button was clicked
            # (the page's own script fails). Both are clicked from inside the page: a cookie banner may
            # cover them. Never waited for to show: a script's click can leave the menu undrawn while its
            # item works. The plain link is there too, but hidden: it is not this layout's way in.
            item = page.locator(_SF_MANUAL).first
            item.evaluate("a => { const b = a.closest('.btn-group')?.querySelector('[data-toggle=dropdown]'); if (b) b.click(); }",
                          timeout=10000)
            item.evaluate("a => a.click()", timeout=10000)
        else:
            # HCLTech: a plain "Apply now" link. The page can leave its content drawn invisibly (only
            # the logo shows, so a mouse click lands on the empty page), and its address opened
            # directly goes to the careers home page (both seen 2026-12-16). The link is clicked from
            # inside the page: the page's own Apply action runs, covered or not.
            page.locator("a[href*='/apply/']", has_text=_SF_APPLY).first.evaluate("a => a.click()", timeout=10000)
        if _sf_wait(page, ("form", "login"), 90) is None:
            return "none"
    if page.evaluate(_SF_LOGIN_JS):
        password = sf_password(url)
        from src.autofill.facts import load_facts

        email = str((load_facts().values or {}).get("email") or "")
        if not (password and email):
            return "login"
        page.locator("input[name=username], #username").first.fill(email)
        _type_secret(page.locator("input[type=password]").first, password)
        # Not waited on: the next page can hang on "Loading..." (2026-12-17: 30 s, then the job
        # failed); _sf_wait below watches for the form.
        page.locator("input[type=password]").first.press("Enter", no_wait_after=True)
        # Enter does not always send the sign-in (HCLTech, 2026-12-16: the page stayed on Sign In):
        # still there after a few seconds, its own "Sign In" button is clicked.
        if _sf_wait(page, ("form",), 8) is None and page.evaluate(_SF_LOGIN_JS):
            for loc in (page.get_by_role("button", name=re.compile(r"^\s*sign in\s*$", re.I)),
                        page.locator("input[type=submit][value*='Sign' i], button[type=submit]")):
                try:
                    loc.first.click(timeout=4000)
                    break
                except Exception:  # noqa: BLE001 - covered (a cookie banner) or not there: the next way
                    pass
        if _sf_wait(page, ("form",), 45) is None:
            return "login"  # wrong password, or a code by email: the operator's call
    _sf_unstick(page)
    if not page.get_by_text("Expand all sections").count():
        return "form"  # the step-by-step application: nothing to expand
    # The page says "Loading..." a while after it shows; a click on "Expand all sections" before
    # that opens nothing. Clicked until the fields show (up to ~30 s).
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and page.evaluate(_FIELDS_JS) < 6:
        try:
            page.get_by_text("Expand all sections").first.click(timeout=5000)
        except Exception:  # noqa: BLE001 - still drawing
            pass
        time.sleep(3)
    return "form"


# ---------------------------------------------------------------------------
# Workday (#343): signed in with Google once in the bot's own Edge (AtsProfile-workday); each
# company's "Sign in with Google" is then a click on the operator's account. Inspected on
# Accenture, 2026-12-18 (tools/ats_inspect.py).
# ---------------------------------------------------------------------------

#: Workday's steps: My Information, My Experience, Application Questions, Voluntary
#: Disclosures, (Self Identify,) Review: Next up to 7 times.
WD_MAX_STEPS = 8
#: The form itself: its "Save and Continue" (the progress bar shows on the sign-in step too, which
#: was taken for the form and never signed in to, 2026-12-18).
WD_FORM = "[data-automation-id=pageFooterNextButton]"
#: Anything the apply flow may show next: the form, or one of the ways in.
WD_NEXT = ("[data-automation-id=pageFooterNextButton], [data-automation-id=GoogleSignInButton], "
           "[data-automation-id=SignInWithEmailButton], [data-automation-id=createAccountSubmitButton], "
           "[data-automation-id=signInSubmitButton]")
#: Workday down for every company (its Saturday maintenance, 2026-12-19: "We are experiencing a
#: service interruption"): no job's fault, never "closed"; the run stops and tries later. Only what
#: Workday says of itself, and never beside a job: an advert's "Visa sponsorship is currently
#: unavailable" or "scheduled maintenance" read as an outage kept its job first in the queue.
WD_DOWN = re.compile(r"experiencing a service interruption|your service will be restored|"
                     r"\b(workday|(the|this|our) (site|system|service|page|website)) is (temporarily |currently )?"
                     r"(unavailable|(down|offline)( for (scheduled |planned )?maintenance)?|undergoing (scheduled |planned )?maintenance)\b", re.I)
#: Workday's maintenance page by its address (a job's own address may say "Maintenance-Engineer").
WD_DOWN_PAGE = re.compile(r"^https?://[^/]+/(?:[\w-]+/)?maintenance(?:-page)?(?:\.html?)?/?(?:[?#]|$)", re.I)
#: A job's page: its title, its text, its Apply.
WD_JOB_SHOWN = ("[data-automation-id=jobPostingHeader], [data-automation-id=jobPostingDescription], "
                "[data-automation-id=adventureButton], [data-automation-id=continueButton]")
#: Already applied: Workday says so on the job page or instead of the form.
WD_APPLIED = re.compile(r"you.ve already applied|you have already applied|already (been )?submitted an application", re.I)
#: The company has moved its applications off Workday (Kraft Heinz, 2026-12-18: "Applications through
#: Workday are no longer accepted. Please Apply through Eightfold."): the form here must not be used.
WD_MOVED = re.compile(r"applications? (through|via|on) workday (are|is) no longer accepted|no longer accept(ing)? applications (through|via|on) workday", re.I)


def wd_english(url: str) -> str:
    """The job in English: Workday follows the browser's (or the account's) language otherwise."""
    m = re.match(r"(https://[^/]+)/(?:[a-z]{2}-[A-Z]{2}/)?(.*)", url)
    return f"{m.group(1)}/en-US/{m.group(2)}" if m and "myworkday" in m.group(1) else url


def _wd_wait(page, selector: str, seconds: float) -> bool:
    try:
        page.wait_for_selector(selector, timeout=seconds * 1000, state="visible")
        return True
    except Exception:  # noqa: BLE001
        return False


def _wd_click(page, selector: str) -> None:
    """Workday's own button: clicked, or from inside the page if a layer covers it (the cookie
    notice, the bot's panel: 'intercepts pointer events', Accenture's Google button, 2026-12-18)."""
    loc = page.locator(selector).first
    try:
        loc.click(timeout=4000, no_wait_after=True)
    except Exception:  # noqa: BLE001
        try:
            loc.evaluate("e => e.click()", timeout=3000)
        except Exception:  # noqa: BLE001 - gone: the click already took the page elsewhere (Google sign-in)
            pass


def _wd_cookies(page) -> None:
    """Workday's cookie notice, across the bottom of every page until answered: accepted."""
    btn = page.locator("[data-automation-id=legalNoticeAcceptButton]")
    try:
        if btn.count() and btn.first.is_visible():
            btn.first.click(timeout=3000)
            time.sleep(0.8)
    except Exception:  # noqa: BLE001
        pass


def _wd_language(page) -> None:
    """Back to English through Workday's own language menu (a page reload)."""
    if "/en-US/" in page.url:
        return
    try:
        page.locator("[data-automation-id=utilityMenuButton]").first.click(timeout=5000)
        time.sleep(1)
        page.locator("[role=menuitem], [role=option], [data-automation-id*=menuItem]").filter(
            has_text=re.compile(r"^English( \(United States\))?$")).first.click(timeout=5000)
        page.wait_for_load_state("domcontentloaded")
        time.sleep(3)
    except Exception:  # noqa: BLE001 - the form is still tried in whatever language
        pass


def _wd_google(page) -> bool:
    """Workday's "Sign in with Google": Google opens in the same tab (or a popup) and shows the
    operator's account, signed in once in this Edge. A password or a code asked = the operator's."""
    context = page.context
    before = set(context.pages)
    _wd_click(page, "[data-automation-id=GoogleSignInButton]")
    for _ in range(40):  # up to ~40 s: Google's pages, then back on Workday
        page.wait_for_timeout(1000)  # not a plain sleep: new pages and addresses are only heard of while waiting
        pages = [p for p in context.pages if p not in before and not p.is_closed()]
        g = pages[0] if pages else page
        if "accounts.google" not in g.url:
            if g is page and "myworkday" in page.url and not page.locator("[data-automation-id=GoogleSignInButton]").count():
                return True
            continue
        if g.locator("input[type=email]:visible, input[type=password], input[type=tel], input[name=totpPin]").count():
            return False  # Google wants the operator
        acct = g.locator("[data-identifier], div[data-email], li div[data-authuser]")
        if acct.count():
            try:
                acct.first.click(timeout=3000)
            except Exception:  # noqa: BLE001
                pass
            continue
        cont = g.get_by_role("button", name=re.compile(r"^(continue|allow|confirm)$", re.I))
        if cont.count():
            try:
                cont.first.click(timeout=3000)
            except Exception:  # noqa: BLE001
                pass
    return not page.locator("[data-automation-id=GoogleSignInButton]").count() and "myworkday" in page.url


#: Workday's own account pages (a company without "Sign in with Google": PUMA, 2026-12-18).
WD_CREATE = "[data-automation-id=createAccountSubmitButton]"
WD_SIGNIN = "[data-automation-id=signInSubmitButton]"
WD_VERIFY = re.compile(r"verify your (email|account)|verification (email|link)|check your (email|inbox)|confirm your email", re.I)
WD_EXISTS = re.compile(r"already (exists|in use|registered)|an account (with this email|already)", re.I)


def wd_password() -> str:
    """One password for every company's Workday account: ``WORKDAY_PASSWORD``, only ever from .env."""
    return os.environ.get("WORKDAY_PASSWORD", "")


def _wd_fill(page, auto_id: str, value: str) -> None:
    box = page.locator(f"input[data-automation-id={auto_id}]").first
    box.click(timeout=5000)
    if "password" in auto_id.lower():
        _type_secret(box, value)
    else:
        box.fill(value)


def _safe_click(loc) -> None:
    """A click that never stops the run: Workday redraws as it is pressed (Amgen's Sign In link
    timed out at 5 s and the job ended, 2026-12-18); then it is clicked from inside the page."""
    try:
        loc.click(timeout=5000, force=True, no_wait_after=True)
    except Exception:  # noqa: BLE001
        try:
            loc.evaluate("e => e.click()", timeout=3000)
        except Exception:  # noqa: BLE001 - the next round looks again
            pass


#: How each company's Workday was got into last time ({"crowe.wd12/External_Careers": "email"}).
WD_ACCOUNTS = BASE / "workday_accounts.json"
#: Longest a sign-in may take, Google's pages and Workday's loading included.
WD_SIGNIN_LIMIT_S = 150

_WD_STATE_JS = """(confirmed) => {
    const shown = (sel) => [...document.querySelectorAll(sel)].some((e) => e.offsetWidth || e.offsetHeight);
    if (shown('[data-automation-id=pageFooterNextButton]')) return 'form';
    const text = (document.body && document.body.innerText) || '';
    if (!confirmed && /verify your (email|account)|verification (email|link)|check your (email|inbox)|confirm your email/i.test(text)) return 'verify';
    if (shown('[data-automation-id=createAccountSubmitButton]')) return 'create';
    if (shown('[data-automation-id=signInSubmitButton]')) return 'signin';
    if (shown('[data-automation-id=SignInWithEmailButton]')) return 'choose';
    if (shown('[data-automation-id=GoogleSignInButton]')) return 'google';
    if (/you.ve already applied|you have already applied/i.test(text)) return 'applied';
    return 'loading';
}"""


def _wd_tenant(url: str) -> str:
    u = urllib.parse.urlparse(url)
    parts = [x for x in u.path.split("/") if x and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)]
    host = (u.hostname or "").split(".myworkday")[0]
    if "myworkdaysite" in (u.hostname or "") and parts[:1] == ["recruiting"]:
        # Shared by many companies ("wd1/wf/WellsFargoJobs"): kept as "wd1/recruiting", an account made at
        # one was taken for an account at all of them, and none was ever made (Wells Fargo, 2026-12-29).
        return "/".join([host, *parts[1:3]])
    return host + "/" + (parts[0] if parts else "")


def _wd_company(url: str) -> str:
    """Whose accounts these are: one per company, whichever of its career sites the job is on
    ("acme.wd3"; on Workday's shared myworkdaysite.com the company is in the path: "wd1/acme")."""
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").split(".myworkday")[0]
    parts = [x for x in u.path.split("/") if x and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)]
    if "myworkdaysite" in (u.hostname or "") and len(parts) > 1 and parts[0] == "recruiting":
        return f"{host}/{parts[1]}"
    return host


def _wd_accounts() -> dict:
    try:
        return json.loads(WD_ACCOUNTS.read_text()) or {}
    except (FileNotFoundError, ValueError):
        return {}


def _wd_save(known: dict) -> None:
    WD_ACCOUNTS.parent.mkdir(parents=True, exist_ok=True)
    tmp = WD_ACCOUNTS.with_suffix(".tmp")
    tmp.write_text(json.dumps(known, indent=1, sort_keys=True))
    tmp.replace(WD_ACCOUNTS)


def _wd_known(tenant: str) -> str | None:
    return _wd_accounts().get(tenant)


def _wd_remember(tenant: str, how: str) -> None:
    known = _wd_accounts()
    if known.get(tenant) != how:
        known[tenant] = how
        _wd_save(known)


#: In WD_ACCOUNTS: the companies that refused the bot's password ({"acme.wd3": {at, salt, hash}}).
#: Every further try could lock the account, so their jobs are skipped until the password in use is
#: another one (the hash says so; the password itself is never kept) or the entry is deleted.
WD_REFUSED = "_refused"
#: The page's own words for a password it does not take; and for a passing fault, which is no refusal.
WD_WRONG = re.compile(r"(wrong|incorrect|invalid|not valid|do(es)?n.t match|not recogni[sz]ed).{0,60}(password|email|user ?name|account|credential)"
                      r"|(password|email|user ?name|account|credential)\w*.{0,60}(wrong|incorrect|invalid|not valid|do(es)?n.t match|not recogni[sz]ed)"
                      r"|\blocked\b|too many (failed |sign.?in |login )?attempts", re.I)
WD_PASSING = re.compile(r"something went wrong|unexpected error|unavailable|timed? ?out|session (has )?(expired|ended)", re.I)


def _wd_hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


def _wd_is_refused(company: str) -> bool:
    """This company refused the very password in use now."""
    rec = (_wd_accounts().get(WD_REFUSED) or {}).get(company)
    if not rec or not wd_password():
        return False
    try:
        return _wd_hash(wd_password(), rec["salt"]) == rec["hash"]
    except (KeyError, TypeError, ValueError):
        return True  # an entry that can't be read still says stop


def _wd_note_refused(company: str, password: str) -> None:
    known, salt = _wd_accounts(), os.urandom(16).hex()
    known.setdefault(WD_REFUSED, {})[company] = {
        "at": datetime.now().isoformat(timespec="seconds"), "salt": salt, "hash": _wd_hash(password, salt)}
    _wd_save(known)


def _wd_clear_refused(company: str) -> None:
    known = _wd_accounts()
    if (known.get(WD_REFUSED) or {}).pop(company, None) is not None:
        if not known[WD_REFUSED]:
            del known[WD_REFUSED]
        _wd_save(known)


def _wd_state(page, wait_s: float = 20) -> str:
    """What the page asks for now, once it shows something (a blank page while Workday loads, or
    Google's pages in between, is waited through)."""
    end = time.time() + wait_s
    state = "loading"
    while time.time() < end:
        try:
            state = page.evaluate(_WD_STATE_JS)
        except Exception:  # noqa: BLE001 - mid-navigation
            state = "loading"
        if state != "loading":
            return state
        time.sleep(1)
    return state


def _wd_settled_after(page, before: str, limit_s: float = 10) -> None:
    """After an action: until the page shows another state, or an error, or ``limit_s`` passes
    (a click acted on at once read the page before it changed and was done twice)."""
    end = time.time() + limit_s
    errors = "[data-automation-id=errorMessage], [role=alert]"
    had = page.locator(errors).count()
    while time.time() < end:
        time.sleep(0.5)
        try:
            if page.evaluate(_WD_STATE_JS) != before or page.locator(errors).count() > had:
                time.sleep(0.5)
                return
            if WD_EXISTS.search(_text(page, 8000)):
                return
        except Exception:  # noqa: BLE001 - mid-navigation: changing
            return


#: What a click at the middle of Create Account would land on: the button (or the cover Workday lays
#: over it, click_filter), or something else, by its automation id.
_WD_AIM_JS = """(sel) => {
    const b = document.querySelector(sel);
    if (!b) return 'gone';
    b.scrollIntoView({block: 'center'});
    const r = b.getBoundingClientRect();
    const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    if (!at) return 'nothing';
    const cover = at.closest('[data-automation-id=click_filter]');
    if (b.contains(at) || at.contains(b) || (cover && cover.parentElement && cover.parentElement.contains(b))) return 'button';
    const named = at.closest('[data-automation-id]');
    return (named && named.getAttribute('data-automation-id')) || at.tagName.toLowerCase();
}"""


def _wd_press_create(page, log=None) -> None:
    """Create Account pressed, and what came of it logged: where the click lands once the page has
    stopped moving, whether the consent is ticked, and the site's own replies (path and status only).
    Citi, 2026-12-24: the page went from Create Account to Sign In with no account made and no
    email; the click was aimed by position, unchecked, a few lines above the Sign In link."""
    replies: list[str] = []

    def heard(r) -> None:
        try:
            if r.request.method == "POST" and "myworkday" in r.url:
                replies.append(f"{urllib.parse.urlparse(r.url).path[-60:]} {r.status}")
        except Exception:  # noqa: BLE001
            pass

    page.on("response", heard)
    try:
        aim = page.evaluate(_WD_AIM_JS, WD_CREATE)
        for _ in range(6):  # still moving (a password rule shown, a box ticked): until two looks agree
            time.sleep(0.4)
            again = page.evaluate(_WD_AIM_JS, WD_CREATE)
            if again == aim == "button":
                break
            aim = again
        tick = page.locator("input[data-automation-id=createAccountCheckbox]")
        ticked = tick.first.is_checked() if tick.count() else None
        button = page.locator(WD_CREATE).first
        if aim == "button":
            cover = button.locator("xpath=..").locator("[data-automation-id=click_filter]")
            target = cover.first if cover.count() else button
            try:
                target.click(timeout=5000, no_wait_after=True)  # waits until it is still and uncovered
            except Exception:  # noqa: BLE001
                button.evaluate("e => e.click()", timeout=3000)
        else:
            button.evaluate("e => e.click()", timeout=3000)  # covered: never a click by position
        for _ in range(16):
            if replies:
                break
            page.wait_for_timeout(500)
        if log:
            log.info("atsapply_wd_create", aim=aim, ticked=ticked, replies=replies[:6], said=_wd_said(page))
    except Exception as exc:  # noqa: BLE001 - mid-navigation: the next round looks again
        if log:
            log.info("atsapply_wd_create", error=str(exc)[:160], replies=replies[:6])
    finally:
        page.remove_listener("response", heard)


def _wd_said(page, email: str = "") -> str:
    """The message a Workday account page shows (a refusal, "verify your account"), for the log;
    the operator's address is left out."""
    try:
        said = page.evaluate("""() => [...document.querySelectorAll('[data-automation-id=errorMessage], [role=alert], '
            + '[data-automation-id=inputAlert], [data-automation-id*=alert i]')].filter((e) => e.offsetWidth)
            .map((e) => (e.innerText || '').trim()).filter((t, i, a) => t && a.indexOf(t) === i).join(' | ')""")
    except Exception:  # noqa: BLE001 - mid-navigation
        return ""
    said = re.sub(r"\s+", " ", said or "")
    return (said.replace(email, "(email)") if email else said)[:300]


def _wd_confirm(page, company: str, since: datetime, *, made: bool, log=None) -> bool:
    """The link this Workday emailed to confirm the account, opened, and the sign-in page back again. An account
    made before now had its email long ago: a new one is asked for."""
    from src.atsapply import mail_confirm
    from src.autofill.facts import load_facts

    door, host = page.url, urllib.parse.urlparse(page.url).hostname or ""
    name = company.split("/")[-1].split(".")[0]
    got = mail_confirm.wait(host, name, since) if made else None
    if not got:
        more = page.get_by_role("button", name=re.compile(r"^\W*(resend|send again|request)\b.{0,30}(verif|email|link)", re.I))
        if not more.count() or not mail_confirm.ready():
            return False
        since = datetime.now(timezone.utc)
        _wd_fill(page, "email", str((load_facts().values or {}).get("email") or ""))  # it is sent to the address there
        _safe_click(more.first)
        got = mail_confirm.wait(host, name, since)
    if not got or got[0] != "link":
        return False
    page.goto(got[1], wait_until="domcontentloaded")
    _wd_state(page)
    page.wait_for_timeout(2000)
    if log:
        log.info("atsapply_wd_confirmed", company=company)
    page.goto(door, wait_until="domcontentloaded")
    return True


def wd_sign_in(page, url: str, log=None) -> str:
    """From the page after Apply to the form, however this company's Workday asks to be signed in
    to: Google, or its own account (made with the operator's email and WORKDAY_PASSWORD, or signed
    in to). One loop: each round the page's state is read and acted on; nothing tried is taken
    for failed until the page says so, and a route that worked is kept for the company, so the
    next job there goes straight to it. Returns "form"; "verify" when the company sent an email
    to confirm the new account; "refused" when it did not take the password (remembered for the
    company: its next jobs are not tried, see WD_REFUSED); or "login" when it needs the operator otherwise (a Google password
    or code, or no way in within the limit)."""
    from src.autofill.facts import load_facts

    tenant, company = _wd_tenant(page.url or url), _wd_company(page.url or url)
    known = _wd_known(tenant)
    email, password = str((load_facts().values or {}).get("email") or ""), wd_password()
    tries: dict[str, int] = {}
    used = None

    def refused(said: str) -> str:
        """The password was sent and not taken. A passing fault of the site is not remembered."""
        if WD_PASSING.search(said) and not WD_WRONG.search(said):
            return "login"
        _wd_note_refused(company, password)
        if log:
            log.info("atsapply_wd_password_refused", company=company, said=said)
        return "refused"

    since, posted = datetime.now(timezone.utc), False
    end = time.time() + WD_SIGNIN_LIMIT_S
    while time.time() < end:
        state = _wd_state(page)
        if log:
            log.info("atsapply_wd_signin", tenant=tenant, state=state, known=known, tries=dict(tries),
                     said=_wd_said(page, email))
        if state == "form":
            if used:
                _wd_remember(tenant, used)
            if used == "email":
                _wd_clear_refused(company)
            return "form"
        shown = state
        if state == "applied":  # signed in, and the job had been applied for: nothing more is coming
            if used:
                _wd_remember(tenant, used)
            return "applied"
        if state == "verify" and posted and not tries.get("signin-sent"):
            # The link was opened, and the sign-in page still shows the old note (ABB, 2026-12-28): signed in, once.
            under = page.evaluate(_WD_STATE_JS, True)
            state = under if under in ("signin", "create", "choose") else state
        if state == "verify":
            _wd_remember(tenant, "email")  # made: the next job here signs in, never creates again
            if not posted and _wd_confirm(page, company, since, made=tries.get("create", 0) > 0 and known != "email", log=log):
                posted, known, tries, end = True, "email", {}, time.time() + WD_SIGNIN_LIMIT_S
                continue
            return "verify"  # the company's email holds a link to press
        n = tries.get(state, 0)
        tries[state] = n + 1
        google = page.locator("[data-automation-id=GoogleSignInButton]")
        # The company's own account, by email and password (operator, 2026-12-28). Google only where it is
        # the way in that worked before: the account there has no password of its own.
        if google.count() and google.first.is_visible() and known == "google" and tries.get("google", 0) < 2:
            tries["google"] = tries.get("google", 0) + 1
            if not _wd_google(page):
                return "google"  # Google wants the operator (its own sign-in, a password, a code)
            used = "google"
            continue
        if state == "google" or state == "choose" and known == "google":
            return "google"  # only Google here, or an account made with it, which has no password of its own
        if state == "choose":
            if n >= 3:
                return "login"
            _safe_click(page.locator("[data-automation-id=SignInWithEmailButton]").first)
            _wd_settled_after(page, shown)
            continue
        if not email or not password:
            return "login"
        if _wd_is_refused(company):
            return "refused"
        if state == "create":
            if known == "email" or tries.get("signin-sent", 0) == 0 and n >= 1:
                # The account exists here (known, or creating didn't take): sign in instead.
                link = page.locator("[data-automation-id=signInLink]")
                if link.count() and tries.get("to-signin", 0) < 2:
                    tries["to-signin"] = tries.get("to-signin", 0) + 1
                    _safe_click(link.first)
                    _wd_settled_after(page, shown)
                    continue
            if n >= 2:
                # Signing in was refused before an account was tried for, and none was made.
                return refused(_wd_said(page, email)) if tries.get("signin-sent", 0) else "login"
            _wd_fill(page, "email", email)
            _wd_fill(page, "password", password)
            _wd_fill(page, "verifyPassword", password)
            tick = page.locator("input[data-automation-id=createAccountCheckbox]")
            if tick.count() and not tick.first.is_checked():
                _safe_click(tick.first)
            _wd_press_create(page, log)
            used = "email"
            _wd_settled_after(page, shown)
            continue
        if state == "signin":
            sent = tries.get("signin-sent", 0)
            if sent >= 1 and tries.get("create", 0) >= 1:
                # Create Account was taken without a word, then the sign-in refused (Citi, 2026-12-24:
                # most likely an older account here with another password). Once is enough: more
                # tries could lock it.
                return refused(_wd_said(page, email))
            if sent >= 1 and known != "email" and tries.get("to-create", 0) == 0 \
                    and page.locator("[data-automation-id=createAccountLink]").count():
                # Signing in was refused and no account is known here: one is made (LSEG).
                tries["to-create"] = 1
                _safe_click(page.locator("[data-automation-id=createAccountLink]").first)
                _wd_settled_after(page, shown)
                continue
            if sent >= 2 or (sent and WD_WRONG.search(_wd_said(page, email))):
                return refused(_wd_said(page, email))  # said so once: not sent again
            tries["signin-sent"] = sent + 1
            _wd_fill(page, "email", email)
            _wd_fill(page, "password", password)
            _safe_click(page.locator(WD_SIGNIN).first)
            used = "email"
            _wd_settled_after(page, shown)
            continue
    if page.locator(WD_FORM).count():
        return "form"
    if tries.get("signin-sent", 0) and WD_WRONG.search(_wd_said(page, email)):
        return refused(_wd_said(page, email))
    return "login"


def _wd_enter(page, url: str) -> str:
    """The job page in English, Apply, Apply Manually, signed in with Google: the form."""
    if _wd_is_refused(_wd_company(url)):
        return "refused"  # the site is not even opened
    try:
        page.set_extra_http_headers({"Accept-Language": "en-US,en;q=0.9"})
    except Exception:  # noqa: BLE001
        pass
    resp = page.goto(wd_english(url), wait_until="domcontentloaded", timeout=60000)
    time.sleep(1.5)
    if WD_DOWN_PAGE.search(page.url or "") or (resp is not None and resp.status in (502, 503, 504)) \
            or (WD_DOWN.search(_text(page, 3000)) and not page.locator(WD_JOB_SHOWN).count()):
        return "down"
    if resp is not None and resp.status in (404, 410):
        return "closed"
    # A posting taken down sends you to the company's own careers site (Accenture, 2026-12-18).
    time.sleep(1.5)
    if not re.search(r"(^|\.)myworkday(jobs|site)?\.com$", urllib.parse.urlparse(page.url).hostname or ""):
        return "closed"
    _wd_wait(page, "[data-automation-id=adventureButton], [data-automation-id=continueButton], " + WD_NEXT
             + ", [data-automation-id=errorMessage]", 25)
    _wd_cookies(page)
    _wd_language(page)
    text = _text(page, 8000)
    if WD_APPLIED.search(text):
        return "applied"
    if WD_MOVED.search(text):
        return "moved"
    if page.locator(WD_FORM).count():
        return "form"  # a saved application, opened at its step
    # An application started before: "Continue Application" in place of Apply, a link to its form
    # (Accenture, 2026-12-18: the bot found no Apply and gave up on its own draft).
    resume = page.locator("[data-automation-id=continueButton]")
    apply_btn = page.locator("[data-automation-id=adventureButton]")
    if resume.count():
        href = resume.first.get_attribute("href") or ""
        if href.startswith("http"):
            page.goto(href, wait_until="domcontentloaded", timeout=60000)
        else:
            _wd_click(page, "[data-automation-id=continueButton]")
        _wd_wait(page, WD_NEXT, 30)
    elif not apply_btn.count():
        return "closed" if sites.CLOSED.search(text) or "doesn't exist" in text else "none"
    else:
        _wd_click(page, "[data-automation-id=adventureButton]")
        _wd_wait(page, "[data-automation-id=applyManually], " + WD_NEXT, 20)
    manual = page.locator("[data-automation-id=applyManually]")
    if manual.count():
        # A link to .../apply/applyManually: opened by its address, not clicked (the dialog still
        # sliding in held the click 10 s, "not stable", on Kraft Heinz).
        href = manual.first.get_attribute("href") or ""
        if href.startswith("http"):
            page.goto(href, wait_until="domcontentloaded", timeout=60000)
        else:
            manual.first.click(timeout=10000, force=True)
        _wd_wait(page, WD_NEXT, 30)
    if WD_APPLIED.search(_text(page, 8000)):
        return "applied"
    if not page.locator(WD_FORM).count():
        got = wd_sign_in(page, url, log)
        if got != "form":
            return got
        _wd_language(page)
    _wd_wait(page, WD_FORM, 25)
    if WD_APPLIED.search(_text(page, 8000)):
        return "applied"
    return "form" if page.locator(WD_FORM).count() else "none"


_WD_STEP_JS = """() => {
    const step = document.querySelector('[data-automation-id^="applyFlow"][data-automation-id$="Page"]');
    if (!step || !step.offsetWidth) return null;
    const fields = step.querySelectorAll('input, button, textarea, select, [role=listbox], fieldset').length;
    return [step.getAttribute('data-automation-id'), fields, (step.innerText || '').length].join(':');
}"""


def wd_settle(page, limit_s: float = 25) -> None:
    """Until Workday's step has drawn: its own section (applyFlow...Page) shown, holding fields or
    text, and unchanged for 1.5 s. Its grey skeleton first (Accenture's Application Questions,
    2026-12-18: read while loading, the bot found no button and gave up)."""
    end = time.monotonic() + limit_s
    last, since = None, time.monotonic()
    while time.monotonic() < end:
        try:
            sig = page.evaluate(_WD_STEP_JS)
        except Exception:  # noqa: BLE001 - navigating
            sig = None
        if sig != last:
            last, since = sig, time.monotonic()
        elif sig and not sig.endswith(":0") and time.monotonic() - since >= 1.5:
            return
        time.sleep(0.25)


def _wd_step_name(page) -> str:
    try:
        return " ".join(page.locator("[data-automation-id=progressBarActiveStep]").all_inner_texts()).strip()
    except Exception:  # noqa: BLE001
        return ""


def _wd_moved(page, before: str, limit_s: float = 40) -> bool:
    """After Next: True once the active step changes; False on an error shown, or the button
    enabled again for 4 s with no move."""
    end = time.monotonic() + limit_s
    idle_since = None
    while time.monotonic() < end:
        time.sleep(0.5)
        now = _wd_step_name(page)
        if now and now != before:
            return True
        try:
            if page.locator("[data-automation-id=errorMessage]:visible, [data-automation-id=errorBanner]:visible").count():
                return False
            btn = page.locator("[data-automation-id=pageFooterNextButton]:visible")
            ready = btn.count() and btn.first.is_enabled() and not btn.first.get_attribute("aria-disabled") == "true"
        except Exception:  # noqa: BLE001 - redrawing
            ready = False
        if ready:
            idle_since = idle_since or time.monotonic()
            if time.monotonic() - idle_since >= 4:
                return _wd_step_name(page) != before
        else:
            idle_since = None
    return _wd_step_name(page) != before


def wd_errors(page) -> list[str]:
    """Workday's own "Errors Found" list, as shown at the top of a step it refused."""
    try:
        found = page.locator("[data-automation-id=errorHeading] li:visible").all_inner_texts()
    except Exception:  # noqa: BLE001 - redrawing
        return []
    return ["Site: " + re.sub(r"\s+", " ", t).strip()[:200] for t in found if t.strip()]


#: Extra looks at a Workday step with boxes still empty, before the job is given up.
WD_LOOKS = 4
#: Times a Workday step that didn't move on is put right and Next pressed again.
WD_NEXT_ROUNDS = 3


def wd_type_lost(page) -> int:
    """Text Workday shows but did not take, typed again with real keys: Roche's page heard nothing the
    userscript put in (2026-12-25). Returns how many boxes."""
    texts = page.evaluate("() => window.__jabLost ? window.__jabLost() : []")
    done = 0
    for i, text in enumerate(texts):
        box = page.locator(f"[data-jab-lost='{i}']").first
        try:
            box.fill("", timeout=3000)
            box.press_sequentially(text, delay=8, timeout=15000)
            box.press("Tab", timeout=3000)
            done += 1
        except Exception:  # noqa: BLE001 - redrawn meanwhile: the next round sees it
            continue
    # A date shown in its parts and refused as empty (Philips' "From", 2026-12-25): each part typed again.
    parts = page.evaluate(_WD_LOST_DATES_JS)
    for i, text in enumerate(parts):
        box = page.locator(f"[data-jab-lost-date='{i}']").first
        try:
            box.focus(timeout=3000)
            box.press("Backspace", timeout=3000)
            box.press_sequentially(text, delay=60, timeout=5000)
            if i + 1 == len(parts):
                box.press("Tab", timeout=3000)
            done += 1
        except Exception:  # noqa: BLE001
            continue
    return done


#: The parts of each date Workday refuses as empty while showing it, marked; returns their digits.
_WD_LOST_DATES_JS = """() => {
    document.querySelectorAll('[data-jab-lost-date]').forEach(e => e.removeAttribute('data-jab-lost-date'));
    const out = [];
    for (const err of document.querySelectorAll('[data-automation-id=inputAlert]')) {
        if (!/required and must have a value/i.test(err.textContent)) continue;
        const field = err.closest('[data-automation-id^="formField-"]');
        for (const e of field ? field.querySelectorAll('input[role=spinbutton]') : []) {
            const v = e.value || e.getAttribute('aria-valuetext') || '';
            if (!/^\\d+$/.test(v)) continue;
            e.setAttribute('data-jab-lost-date', String(out.length));
            out.push(/Year/.test(e.getAttribute('data-automation-id') || '') ? v : v.padStart(2, '0'));
        }
    }
    return out; }"""


def _wd_press_again(page, step: str) -> bool:
    """Next pressed once more where the first press did nothing and no error shows: a list still open
    takes the first press only to close (Intel's disability list, 2026-12-24). The step and the
    button's words are read in the same breath as the press: on Review the same button is Submit."""
    return bool(page.evaluate("""step => {
        const now = [...document.querySelectorAll('[data-automation-id=progressBarActiveStep]')]
            .map(e => e.innerText).join(' ').trim();
        const b = document.querySelector('[data-automation-id=pageFooterNextButton]');
        if (!step || now !== step || !b || b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
        if (/review/i.test(now) || !/^\\s*(save and continue|next|continue)\\s*$/i.test(b.innerText || '')) return false;
        b.click(); return true;
    }""", step))


def wd_footer(page, site):
    """Workday's own footer button: Submit on the last step, else Next (Save and Continue)."""
    btn = page.locator("[data-automation-id=pageFooterNextButton]:visible")
    if not btn.count():
        return None, None
    text = (btn.first.inner_text() or "").strip()
    return (btn.first, None) if site.submit.search(text) else (None, btn.first)


def wd_open_sections(page, log, job_id: str) -> bool:
    """Workday's My Experience shows Work Experience and Education only as an "Add" button when
    empty: nothing was sent (PUMA's review: "Work Experience: No Response"; Accenture's
    "Education: No Response", 2026-12-18). Each empty one gets one entry opened for the userscript
    to fill. True when one was opened."""
    opened = False
    for title in ("Work (?:(?:or|and) Other )?Experience", "Education"):
        group = page.locator("[role=group][aria-labelledby]").filter(
            has=page.locator("h4", has_text=re.compile(rf"^\s*{title}\s*$", re.I)))
        if not group.count():
            continue
        group = group.first
        if group.locator("[role=group][aria-labelledby$='-panel']").count():
            continue  # it has an entry already
        add = group.locator("[data-automation-id=add-button]:visible")
        if not add.count():
            continue
        try:
            add.first.click(timeout=5000)
        except Exception:  # noqa: BLE001
            add.first.evaluate("e => e.click()")
        try:
            group.locator("input").first.wait_for(timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        log.info("atsapply_workday_section_opened", job_id=job_id, section=(group.locator("h4").first.text_content() or "").strip())
        opened = True
    return opened


#: The upload box and the files listed under a heading for the resume ("Resume/CV", "Upload your CV",
#: "Curriculum Vitae"), each marked for the bot. Never the box for a cover letter or other documents.
#: Returns {box, listed}: is there such a box; is the file (``stem``) listed under such a heading.
_WD_RESUME_JS = """(stem) => {
    const names = (e) => { const g = e.closest('[role=group][aria-labelledby], [data-automation-id^="formField-"]');
        if (!g) return '';
        const by = (g.getAttribute('aria-labelledby') || '').split(/\\s+/).filter(Boolean);
        const said = by.map(i => (document.getElementById(i) || {}).textContent || '').join(' ');
        const head = said.trim() ? '' : ((g.querySelector('h2, h3, h4, h5, legend, label') || {}).textContent || '');
        return [...by, g.getAttribute('data-automation-id') || '', said, head].join(' ').replace(/[-_\\/]+/g, ' '); };
    // Workday's own name for the box, whatever its heading: Philips' and Syneos' sit in an unnamed wrapper,
    // under "Upload a file" (2026-12-25).
    const cv = (e) => !!e.closest('[data-fkit-id^="resumeAttachments--"]')
        || /(^|[^a-z])(resume|r\u00e9sum\u00e9|cv|curriculum vitae|lebenslauf)(?![a-z])/i.test(names(e));
    document.querySelectorAll('[data-jab-resume]').forEach(e => e.removeAttribute('data-jab-resume'));
    const box = [...document.querySelectorAll('input[data-automation-id=file-upload-input-ref]')].find(cv);
    if (box) box.setAttribute('data-jab-resume', '1');
    const listed = [...document.querySelectorAll('[data-automation-id=file-upload-item]')]
        .some(e => (e.textContent || '').includes(stem) && cv(e));
    return {box: !!box, listed}; }"""


def wd_resume_on_review(page, limit_s: float = 8) -> bool:
    """Workday's Review names the attached resume: for an application whose earlier steps, saved
    before, this run never passed through."""
    stem = settings.resume_filename.rsplit(".", 1)[0]
    end = time.monotonic() + limit_s
    while True:
        if stem and stem in _text(page, 60000):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.5)


def wd_resume(page, job_id: str, log) -> tuple[str, str] | None:
    """Workday's Resume/CV box (on My Experience): the tailored PDF, once. The bot puts it in the
    box's own file input; Workday lists each upload ("Successfully Uploaded!") and keeps every copy,
    so a page already listing it gets none (3 copies in one Accenture application, 2026-12-18).

    None: no such box on this step. ("attached", fingerprint): this job's PDF went in and Workday
    lists it. ("unread", why): listed before this run came to it. ("failed", why): not in, so the
    application must not go on without it (#353)."""
    # Only the Resume/CV section's box: PUMA's questions page has a second one ("cover letter or
    # other documents"), which got the resume as well (2026-12-18).
    stem = settings.resume_filename.rsplit(".", 1)[0]
    found = page.evaluate(_WD_RESUME_JS, stem)
    listed = page.locator("[data-automation-id=file-upload-item]").filter(has_text=stem)
    if found["listed"] or (found["box"] and listed.count()):
        return "unread", "already listed on this job's saved application"
    if not found["box"]:
        return None
    put = _upload_resume(page, job_id, selector="input[data-jab-resume]")
    for _ in range(30 if put else 4):
        if page.locator("[data-automation-id=file-upload-item]").filter(has_text=stem).filter(
                has_text=re.compile(r"successfully uploaded", re.I)).count():
            log.info("atsapply_workday_resume", job_id=job_id, resume=put)
            return ("attached", put) if put else ("unread", "listed, but the upload reported an error")
        time.sleep(0.5)
    log.warning("atsapply_workday_resume_not_listed", job_id=job_id)
    return "failed", "Workday doesn't list the tailored resume after the upload"


WD_SKILLS = 8  # most added to one form
#: Words a skill's name may carry or not and stay the same skill ("Spark", "Apache Spark").
_SKILL_EXTRAS = frozenset("apache amazon aws microsoft google programming language software".split())


def _same_skill(a: str, b: str) -> bool:
    from src.autofill.matcher import norm

    x, y = norm(a).split(), norm(b).split()
    return x == y or bool(set(x) - _SKILL_EXTRAS) and set(x) - _SKILL_EXTRAS == set(y) - _SKILL_EXTRAS


def wd_source(page, job_id: str, log) -> str | None:
    """The "How Did You Hear About Us?" box read once more before the page is left. When it holds a source
    that is not the answer (the site's own memory of the last application), it is put right with real clicks.
    Returns the false source still there, None when all is well."""
    wrong = None
    for _ in range(3):
        try:
            wrong = page.evaluate("() => window.__jabSourceWrong ? window.__jabSourceWrong() : null")
        except Exception:  # noqa: BLE001 - the page is navigating
            return None
        if not wrong:
            return None
        log.info("atsapply_source_wrong", job_id=job_id, held=wrong["held"][:80], want=wrong["want"][:80])
        try:
            if wrong["prompt"]:
                box = page.locator('[data-automation-id="multiselectInputContainer"]:has([id="source--source"])').first
                box.locator('[data-automation-id="DELETE_charm"]').first.click(timeout=4000)
                page.wait_for_timeout(600)
                done = page.evaluate("() => window.__jabPasses || 0")
                page.evaluate("() => window.__jabRescan && window.__jabRescan(true)")
                wait_filled(page, after=done)
            else:
                page.keyboard.press("Escape")
                page.locator('[id="source--source"]').first.click(timeout=4000)
                page.get_by_role("option", name=wrong["want"], exact=True).first.click(timeout=5000)
                page.wait_for_timeout(500)
        except Exception as exc:  # noqa: BLE001 - looked at again
            log.info("atsapply_source_click_failed", job_id=job_id, error=str(exc)[:160])
            page.wait_for_timeout(800)
    try:
        wrong = page.evaluate("() => window.__jabSourceWrong ? window.__jabSourceWrong() : null")
    except Exception:  # noqa: BLE001
        return None
    return wrong["held"] if wrong else None


def wd_skills(page, job: dict, log) -> list[str]:
    """Workday's Skills box when the company requires one ("Type to Add Skills", Genpact,
    2026-12-24: left empty, the step refused): the advert's skills the operator's bullets name,
    each searched and picked only when Workday lists that very skill. Returns those added."""
    box = page.locator('[data-automation-id=formField-skills] input[data-uxi-widget-type=selectinput]')
    if not box.count() or box.first.get_attribute("aria-required") != "true":
        return []
    field = page.locator("[data-automation-id=formField-skills]").first
    chips = field.locator("[data-automation-id=selectedItem]")
    if chips.count():
        return []
    from src.autoapply import drafts

    box, added, end = box.first, [], time.monotonic() + 60
    options = page.locator("[data-automation-id=promptOption]:visible, [role=option]:visible")
    for skill in drafts.proven_skills(job["job_id"], job.get("company") or ""):
        if len(added) >= WD_SKILLS or time.monotonic() > end:
            break
        try:
            before = chips.count()
            box.click(timeout=4000)
            box.fill(skill)
            box.press("Enter")
            hit = None
            for _ in range(8):
                page.wait_for_timeout(400)
                if chips.count() > before:
                    break  # the only match: Workday picks it on Enter
                hit = next((i for i, t in enumerate(options.all_inner_texts()[:60]) if _same_skill(t, skill)), None)
                if hit is not None:
                    options.nth(hit).click(timeout=3000)
                    page.wait_for_timeout(400)
                    break
            if chips.count() > before:
                label = chips.last.locator("[data-automation-id=promptOption]")
                got = (label.first if label.count() else chips.last).inner_text()
                if _same_skill(got, skill):
                    added.append(skill)
                else:  # Workday picked something else by itself: taken out again
                    chips.last.locator("[data-automation-id=DELETE_charm]").first.click(timeout=3000)
            if box.input_value():
                box.fill("")
        except Exception as exc:  # noqa: BLE001 - the next skill
            log.info("atsapply_workday_skill_failed", skill=skill, error=str(exc)[:120])
    try:
        box.press("Escape")
        box.evaluate("e => e.blur()")
    except Exception:  # noqa: BLE001
        pass
    log.info("atsapply_workday_skills", job_id=job["job_id"], added=added)
    return added


def _is_essay(d: dict) -> bool:
    from src.autoapply import drafts

    q = {"question": d.get("question") or "", "options": d.get("options") or [], "type": d.get("type") or ""}
    return drafts.kind(q) == "essay"


def essays_text(most: int = 3, length: int = 500) -> str:
    """The essays the AI wrote in this application, for the operator's "Applied" message."""
    done = {a["question"]: str(a["value"]) for a in _RUN_ANSWERS if a.get("essay")}
    said = [f"✍️ {q[:150]}\n{v[:length]}{'…' if len(v) > length else ''}" for q, v in done.items()]
    more = f"\n\n…and {len(said) - most} more" if len(said) > most else ""
    return "\n\n".join(said[:most]) + more


def says_nothing(question: str, answer, options: list) -> str | None:
    """"NA" under "Why are you looking for a new opportunity?" is no answer; under "If yes, please explain" it is one."""
    if options or not re.fullmatch(r"\W*(n\W?a|none|nil|nothing|not applicable|unknown|not sure)\W*", str(answer), re.I):
        return None
    return "says nothing" if re.match(r"\W*(why|describe|explain|tell us|how (do|did|would|have)|what (interests|motivates|makes|draws|excites|attracts))\b", question, re.I) else None


def ai_answer(asks: list[dict], job: dict, url: str, log, practice: bool = False) -> list[dict]:
    """Each ask, essays too (operator, 2026-12-27), answered by the AI (drafts.draft: saved answers, profile, resume;
    one of the form's options), so the userscript fills it on its next pass (_RUN_ANSWERS). It is
    also saved as far as it holds (drafts.scope): for every form, for this company only, or, when it
    depends on this job or its place, not at all. A doubt (a rule's answer already in the box, not
    yet trusted) goes as it stands and is never saved: "No sponsorship needed", unsure because the
    job named no place, would answer for a job abroad. Returns the asks answered."""
    from src.autoapply import drafts, questions, reader
    from src.autofill.kinds import misfit
    from src.autofill.learn import record_submission
    from src.autofill.matcher import bare_date_box

    done, rows = [], []
    for d in asks:
        question = (d.get("question") or "").strip()
        if not question:
            continue
        q = {"question": question, "options": [str(o) for o in d.get("all_options") or d.get("options") or []],
             "type": d.get("type") or "", "section": d.get("section") or "",
             "company": job.get("company"), "jobs": [job["job_id"]]}
        k = drafts.kind(q)
        if d.get("doubt") and d.get("answer") not in (None, "", []):
            done.append(d)
            log.info("atsapply_doubt_kept", job_id=job["job_id"], question=question[:120], answer=str(d["answer"])[:80])
            continue
        if bare_date_box(question):
            # Whose date is not said: the AI answered Jabil's "To month" with the wanted pay (2026-12-26).
            log.info("atsapply_ai_skipped", job_id=job["job_id"], question=question[:120], kind="date", options=[], type=q["type"])
            continue
        read = reader.solve(q, job)
        got = read if read and read.get("answer") is not None else drafts.draft(q, job)  # k None: only from a saved fact (known_facts)
        answer = got.get("answer") if got else None
        if answer not in (None, "", []) and (why := misfit(question, None, "run:llm", answer, q["options"]) or says_nothing(question, answer, q["options"])):
            # "Yes" to "Describe it.": held against its question like any other answer, and asked once more.
            if why == "says nothing":
                read = None  # a saved "NA" is of another question ("Reason for leaving" of each past job): this one is written
            again = None if read and read.get("answer") is not None else drafts.draft({**q, "question": f"{question} (Answer all that is asked, in full.)"}, job)
            answer = again.get("answer") if again else None
            if answer in (None, "", []) or misfit(question, None, "run:llm", answer, q["options"]) or says_nothing(question, answer, q["options"]):
                log.info("atsapply_ai_misfit", job_id=job["job_id"], question=question[:120], why=why)
                answer = None
        if read and read.get("ask"):
            if answer in (None, "", []):
                _RUN_FACTS[asked_as(question)] = read["ask"]
            elif not practice:  # a practice run asks the operator nothing
                questions.ask([{**d, "options": q["options"], "answer": answer, "fact": read["ask"], "goes_on": True}], job)
        if answer in (None, "", []):
            log.info("atsapply_ai_skipped", job_id=job["job_id"], question=question[:120], kind=k,
                     options=q["options"][:12], type=q["type"])
            continue
        # From a fact: the fact is what is kept. With no fact yet: this job's answer only (#443).
        holds = "job" if read else drafts.scope(question, answer, job, url)
        if holds == "company" and not job.get("company"):
            holds = "job"  # no company to keep it for
        if holds != "job":
            rows.append({"question": question, "value": answer, "options": q["options"],
                         "type": q["type"] or ("radio" if q["options"] else "text"), "source": "", "filled": None,
                         "asked": True, "by": "llm", "company_only": holds == "company"})
        _RUN_ANSWERS.append({"question": question, "value": answer, "essay": (k == "essay" or bool(got.get("follows"))) and not read})
        if read and read.get("ask"):
            reader.assume(job["job_id"], read["ask"], answer)
        d["ai_answer"] = answer
        done.append(d)
        log.info("atsapply_ai_answered", job_id=job["job_id"], question=question[:120], answer=str(answer)[:80], holds=holds)
    if rows:
        record_submission(rows, url, job={"company": job.get("company")} if job.get("company") else None)
    return done


def _without_optional(asks: list[dict], job_id: str, log) -> list[dict]:
    """A box the site lets be empty and that won't take its answer never holds the application back
    (Sutherland's skill lists: three jobs given up over them, 2026-12-26)."""
    for d in asks:
        if d.get("optional"):
            log.info("atsapply_optional_left_empty", job_id=job_id, question=(d.get("question") or "")[:120])
    return [d for d in asks if not d.get("optional")]


def _holds(shown, want) -> bool:
    """A box shows this answer: the same words, or the site's longer form of it ("Pune" picked as
    "Pune, Maharashtra, India"); several picks, exactly those."""
    from src.autofill.matcher import norm

    got = {norm(str(x)) for x in (shown if isinstance(shown, list) else [shown])} - {""}
    asked = {norm(str(x)) for x in (want if isinstance(want, list) else [want])} - {""}
    if not got or not asked:
        # An empty box, or words norm() leaves nothing of (another script): compared as they are.
        return bool(shown) and str(shown).strip() == str(want).strip()
    if got == asked:
        return True
    if len(got) != 1 or len(asked) != 1:
        return False
    g, a = got.pop(), asked.pop()
    if re.fullmatch(r"\d+( \d+)*", a) or re.fullmatch(r"\d+( \d+)*", g):  # "1" is not "1 5", nor "10"; "15" is "15 days"
        return bool(re.fullmatch(rf"{re.escape(g)} [a-z ]+", a) or re.fullmatch(rf"{re.escape(a)} [a-z ]+", g))
    return g.startswith(a + " ")


def put_answers(page, job_id: str, answered: list[dict], read_again, log) -> list[dict]:
    """The AI's answers into their boxes, over the bot's own guess where it had made one (a filled
    box is otherwise left alone: the answer was saved and the guess was sent). Each box is then
    read: returns the questions whose box does not hold the answer, to be asked. ``read_again``
    reads and fills SmartRecruiters' and SuccessFactors' own components, returning what they still
    ask; their asks carry "component"."""
    mine = [d for d in answered if "ai_answer" in d]  # a doubt is in its box already
    given = [{"question": d.get("question") or "", "value": d["ai_answer"], "at": d.get("at") or 0}
             for d in mine if not d.get("component")]
    out: list[dict] = []
    for look in range(2):  # a pick still under way, or lost to a redraw: once more
        done = page.evaluate("() => window.__jabPasses || 0")
        page.evaluate("(a) => window.__jabRescan && window.__jabRescan(true, a)", given)
        wait_filled(page, after=done)
        shown = page.evaluate("(a) => window.__jabShows ? window.__jabShows(a) : a.map(() => [])", given)
        out = []
        for g, d, boxes in zip(given, [d for d in mine if not d.get("component")], shown, strict=True):
            # On the page no more: nothing to ask, unless a guess went in there.
            if not all(_holds(b, g["value"]) for b in boxes) or (not boxes and d.get("answer") is not None):
                out.append(d)
        if not out:
            break
    # Answered and in: a form drawn in one page (Workday) keeps its list from step to step.
    left = [d.get("question") for d in out]
    page.evaluate("(qs) => { window.__jabFallbacks = (window.__jabFallbacks || []).filter((x) => !qs.includes(x.question)); }",
                  [g["question"] for g in given if g["question"] not in left])
    parts = [d for d in mine if d.get("component")]
    if parts:
        still = {asked_as(d.get("question") or "") for d in read_again()}
        out += [d for d in parts if asked_as(d.get("question") or "") in still]
    for d in out:
        said = ", ".join(map(str, d["ai_answer"])) if isinstance(d["ai_answer"], list) else str(d["ai_answer"])
        log.info("atsapply_answer_not_in", job_id=job_id, question=(d.get("question") or "")[:120], answer=said[:80])
        # With a note it goes to the operator as a box that can't be filled, not to the AI again.
        d["answer"], d["note"] = d["ai_answer"], f"The answer “{said[:80]}” didn't go into the form's box"
    return out


PRACTICE_ONLY = Path(__file__).resolve().parents[2] / "data" / "atsapply" / "practice_only.txt"


def practice_only(job_id: str) -> None:
    """This job's saved application holds placeholders: it is never sent."""
    if not is_practice_only(job_id):
        PRACTICE_ONLY.parent.mkdir(parents=True, exist_ok=True)
        with PRACTICE_ONLY.open("a", encoding="utf-8") as f:
            f.write(job_id + "\n")


def is_practice_only(job_id: str) -> bool:
    return PRACTICE_ONLY.exists() and job_id in PRACTICE_ONLY.read_text(encoding="utf-8").split("\n")


def placeholders(page, job_id: str, asks: list[dict], kept: list[dict], log, read_again=lambda: []) -> list[dict]:
    """A placeholder in each question's box, and the question kept for the operator. Returns those
    whose box took none: the run stops there."""
    from src.autofill.matcher import norm

    put = []
    for d in asks:
        opts = [str(o) for o in d.get("all_options") or d.get("options") or [] if norm(str(o)) not in ("", "select one", "select")]
        # A personal question's placeholder says nothing: "Bisexual" had gone into Goldman's saved draft (2026-12-26).
        opts.sort(key=lambda o: not re.search(r"\b(prefer not|do(n.t| not) wish|decline|not to (say|disclose|answer))", o, re.I))
        value = opts[0] if opts else ("1" if (d.get("type") or "") == "number" else "To be confirmed")
        kept.append({k: v for k, v in d.items() if k != "ai_answer"})
        put.append({**d, "ai_answer": value})
        _RUN_ANSWERS.append({"question": d.get("question") or "", "value": value})
    log.info("atsapply_placeholders", job_id=job_id, questions=[(d.get("question") or "")[:80] for d in asks])
    return put_answers(page, job_id, put, read_again, log)


#: Most pages a form in steps may have before its Submit.
MAX_STEPS = 5
NEXT = re.compile(r"^\s*(next|continue|next step|save and continue|save & continue|proceed)\s*$", re.I)
#: What the page is now (its visible fields' ids and labels): unchanged after Next = not moved on.
_FIELDS_SIG_JS = """() => { const roots=[document]; for (let i=0;i<roots.length;i++) for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
    return roots.flatMap(r => [...r.querySelectorAll('input,select,textarea')]).filter(e => e.offsetWidth || e.offsetHeight)
        .map(e => e.id || e.name || e.type).join('|'); }"""


def find_next(page):
    """The form's "Next" (by its words, or by role when the words are slotted into a web component)."""
    b = find_button(page, NEXT)
    if b is not None:
        return b
    try:
        loc = page.get_by_role("button", name=NEXT)
        for i in range(loc.count() - 1, -1, -1):
            if loc.nth(i).is_visible() and loc.nth(i).is_enabled():
                return loc.nth(i)
    except Exception:  # noqa: BLE001
        pass
    return None


def apply(page, job: dict, *, dry_run: bool, log) -> Outcome:
    """Apply to one job (``job``: job_id, site, url, apply_url). Never guesses. The outcome says
    which résumé the form carried (``resume``, #353)."""
    if not dry_run and is_practice_only(job["job_id"]):
        return Outcome("skipped", "a practice run left placeholders in this application")
    note: dict = {}
    _RUN_ANSWERS.clear()
    _RUN_FACTS.clear()
    said = None
    try:
        outcome = _apply(page, job, dry_run=dry_run, log=log, note=note)
    except Exception as exc:  # noqa: BLE001 - passed on, unless its text holds a password
        said = _scrub(str(exc))
        if said == str(exc):
            raise
    if said is not None:
        raise RuntimeError(said)  # outside the except: the first error isn't carried along
    outcome.resume = note.get("resume", "")
    return outcome


def _apply(page, job: dict, *, dry_run: bool, log, note: dict) -> Outcome:
    job_id = job["job_id"]
    site = sites.SITES.get(sites.kind(job["site"]))
    if site is None:
        return Outcome("skipped", f"{job['site']} is not a site the ATS bot knows")
    oracle = site.name == "oracle"
    state = _oracle_enter(page, job) if oracle else _open_form(page, site, job["apply_url"])
    if state == "down":
        return Outcome("error", f"the site is down ({'outage page' if oracle else 'Workday service interruption'}); try later",
                       _shot(page, job_id, "down"))
    if state == "locked":
        return Outcome("error", "the site takes no more codes for 30 minutes; try later", _shot(page, job_id, "locked"))
    if state == "code":
        return Outcome("email_code", "the site emailed a code, and the bot could not read it or it was refused",
                       _shot(page, job_id, "code"))
    if state == "closed":
        return Outcome("closed", "the site says the job is closed", _shot(page, job_id, "closed"))
    if state == "applied":
        return Outcome("applied", "the site says this job was already applied for", _shot(page, job_id, "already-applied"))
    if state == "moved":
        return Outcome("closed", "the company takes applications elsewhere now, not on this Workday site",
                       _shot(page, job_id, "moved"))
    if state == "verify":
        return Outcome("login", "the account is made: press the link in the company's email to confirm it, then it can apply",
                       _shot(page, job["job_id"], "verify"))
    if state == "refused":
        company = _wd_company(job["apply_url"])
        return Outcome("login", "the company's Workday refused the bot's password (an older account there may have another): "
                       f"its jobs are skipped, so the account is not locked. Reset that password to the bot's, then delete "
                       f"\"{company}\" under \"{WD_REFUSED}\" in data/atsapply/workday_accounts.json; or change WORKDAY_PASSWORD",
                       _shot(page, job_id, "refused"))
    if state == "google":
        return Outcome("login", "the way in here is Google's sign-in, and the bot's browser is not signed in to Google: sign in there once",
                       _shot(page, job_id, "google"))
    if state == "login":
        return Outcome("login", "the site wants an account before applying", _shot(page, job_id, "login"))
    if state == "none":
        if captcha(page):  # a bot wall in place of the page (DataDome): a person's job, never retried
            return Outcome("captcha", "the site showed a CAPTCHA instead of the form",
                           record_failure(page, job_id, "captcha", "CAPTCHA instead of the form", job_url=job.get("url", "")))
        # A page the site flow didn't recognise may be the site saying the job is gone (HCLTech's
        # "You can't view this job because it's not available": 3 tries as "no form", 2026-12-23).
        try:
            gone = bool(sites.CLOSED.search(_text(page, 6000)))
        except Exception:  # noqa: BLE001 - the page is read as a failure below
            gone = False
        if gone:
            return Outcome("closed", "the site says the job is closed", _shot(page, job_id, "closed"))
        return _fail(page, job, "no-form", "error", "no application form found on the page")
    try:
        closed = page.evaluate(_COOKIES_JS)
        if closed:
            log.info("atsapply_cookie_banner", job_id=job_id, button=closed)
            time.sleep(0.6)
    except Exception:  # noqa: BLE001 - a banner left open is only in the way of pictures and clicks
        pass
    try:
        page.expose_function("__jabRequest", _forward_ats)
    except Exception:  # noqa: BLE001 - already exposed on this page
        pass
    workday = sites.kind(job["site"]) == "workday"
    own_files = workday or oracle
    if oracle and (failed := _oracle_first(page, job, note, log)):
        return failed
    _inject(page, job_id, no_files=own_files)
    wait_filled(page)
    # A form in steps (SmartRecruiters: details, then the company's questions): each page is filled
    # and checked like a one-page form, then "Next"; Submit only on the last one.
    for step in range(WD_MAX_STEPS if workday or oracle else MAX_STEPS):
        lever_location(page, log)
        if step == 0 and sites.kind(job["site"]) == "smartrecruiters":
            time.sleep(3)  # the resume is read, its entries opened
            smartrecruiters_finish(page, log)
            wait_filled(page, limit_s=15, quiet_s=3)
        if workday:
            wd_settle(page)
            if wd_open_sections(page, log, job_id):
                done = page.evaluate("() => window.__jabPasses || 0")
                page.evaluate("() => window.__jabRescan && window.__jabRescan()")
                wait_filled(page, after=done)
            wd_skills(page, job, log)
            got = wd_resume(page, job_id, log)
            if got and got[0] == "failed":
                return _fail(page, job, "resume", "skipped", "the tailored resume did not upload", [got[1]])
            if got and not (got[0] == "unread" and note.get("resume")):  # a step seen again keeps its first word
                note["resume"] = " ".join(got) if got[0] == "attached" else got[0]
        answers_in(page)
        if problems(page) + empty_required(page):
            # A form that redraws itself after the upload (Workable reads the resume, Greenhouse
            # reveals follow-ups) can be caught mid-change: let the userscript's next pass settle
            # before the questions are collected, so one met late is asked, not skipped (#290).
            time.sleep(3)
            wait_filled(page, limit_s=20, quiet_s=4)
        fallbacks = page.evaluate("() => window.__jabFallbacks || []")
        read_parts = {"smartrecruiters": smartrecruiters_questions, "successfactors": successfactors_questions,
                      "oracle": oracle_questions}.get(sites.kind(job["site"]))
        if read_parts:
            # Its question components: read and filled here; the userscript saw them without words.
            fallbacks = [d for d in fallbacks if (d.get("question") or "").strip()]
            extra = [dict(d, component=True) for d in read_parts(page, job_id, log)]
            seen = {(d.get("question") or "").strip().lower() for d in extra}
            if oracle:  # its lists and dates are filled by the reader, whatever the userscript made of them
                seen |= oracle_site.names(page)
            fallbacks = [d for d in fallbacks if (d.get("question") or "").strip().lower() not in seen]
            fallbacks += [d for d in extra if not d.get("doubt")]
            sr_doubts = [d for d in extra if d.get("doubt")]
        else:
            sr_doubts = []
        # Answers it filled but is unsure of (a rule's answer, an answer not yet trusted): asked once
        # on Telegram, "keep" or the operator's own, then remembered; never sent unconfirmed (#290).
        doubts = ([dict(d, doubt=True) for d in page.evaluate("() => window.__jabDoubts || []")
                   if (d.get("question") or "").strip()] + sr_doubts) if bool(cfg().get("ask_doubts", True)) else []
        if captcha(page):
            return Outcome("captcha", "the site shows a CAPTCHA", record_failure(page, job_id, "captcha", "CAPTCHA before Submit",
                                                                                 job_url=job.get("url", "")))
        # Looked for in everything asked and left empty, before any answer is worked out for it.
        human = next((q for q in [d.get("question") or "" for d in fallbacks + doubts] + empty_required(page)
                      if asks_who_applies(q)), None)
        if human is not None:
            return Outcome("captcha", "the form asks a person to show they are not a bot",
                           _shot(page, job_id, "human-check"), [human[:200]])
        # A role that needs a US security clearance or US citizenship (DoD, government contractors):
        # the operator can't honestly get through it, so it is skipped, not asked (#290).
        clearance = next((q for q in [d.get("question") or "" for d in fallbacks + doubts] + [_text(page, 30000)]
                          if US_CLEARANCE.search(q)), None)
        if clearance is not None:
            return Outcome("ineligible", "needs a US security clearance or US citizenship",
                           _shot(page, job_id, "ineligible"), [clearance[:200]])
        asks = (fallbacks if bool(cfg().get("ask_unknown", True)) else []) + doubts
        if asks and bool(cfg().get("ai_answers", True)):
            # The AI answers every question itself (operator, 2026-12-18: "other
            # questions should be answered by AI on its own ... that's the whole point"): from the
            # saved answers, the profile and the resume, one of the form's own options. Kept with
            # the saved answers (by "llm"), filled, and never asked. Essays as well (operator, 2026-12-27).
            answered = ai_answer(asks, job, page.url, log, practice=dry_run)
            if answered:
                # The boxes asked about were seen already: looked at again, now with an answer
                # (JLL 2026-12-18: answered, saved, and left empty). A question leaves the asks
                # only once its box holds the answer.
                again = {"only": [d.get("question") or "" for d in answered if "ai_answer" in d]} \
                    if read_parts is smartrecruiters_questions else {}
                stuck = put_answers(page, job_id, answered, lambda: [
                    d for d in read_parts(page, job_id, log, **again) if not d.get("doubt")] if read_parts else [], log)
                doubts = [d for d in doubts if not _is_essay(d)]
                fallbacks = [d for d in page.evaluate("() => window.__jabFallbacks || []")
                             if (d.get("question") or "").strip()] if not read_parts \
                    else [d for d in fallbacks if d not in answered]
                asks = [d for d in (fallbacks if bool(cfg().get("ask_unknown", True)) else []) + doubts
                        if (d.get("question") or "").strip().lower() not in {(x.get("question") or "").strip().lower() for x in answered}] + stuck
            else:
                asks = [d for d in asks if not d.get("doubt") or _is_essay(d)]
        asks = _without_optional(asks, job_id, log)
        if asks and dry_run and os.environ.get("JAB_PRACTICE_THROUGH"):
            # A practice run that goes on to the last step (operator, 2026-12-25): every step's questions in one
            # run, not one step's per run. Placeholders stay in the site's saved application: never sent.
            practice_only(job_id)
            kept = note.setdefault("unanswered", [])
            asks = kept if placeholders(page, job_id, asks, kept, log, *(
                [lambda: [d for d in read_parts(page, job_id, log) if not d.get("doubt")]] if oracle else [])) else []
        if asks:
            # Unknown questions and unconfirmed answers: never sent. The job waits for the operator.
            for d in asks:
                d["shot"] = question_shot(page, job_id, d.get("question") or "")
            blind = [d.get("question") or "" for d in asks
                     if (d.get("type") or "") in ("combobox", "select") and not d.get("options")]
            if blind:  # a list whose options weren't read: the page kept, to fix the reading
                record_failure(page, job_id, "options-unread", "a list's options were not read", blind, job.get("job_url") or "")
            return Outcome("waiting", f"{len(asks)} question(s) need your answer on Telegram",
                           _shot(page, job_id, "waiting"), [d.get("question") or "" for d in asks],
                           [f"{(d.get('question') or '')[:90]} → {d.get('answer') if d.get('answer') is not None else '(no guess)'}" for d in asks], asks=asks)
        left = problems(page) + empty_required(page)
        if left:
            # A pick still under way when the page was judged (Nike's "Are you willing to relocate?" was
            # left with its list open, 2026-12-24): one more look before the job is given up.
            # A long list on a slow page can need more than one (The Hartford's "How Did You Hear" was filled
            # seconds after it was given up, 2026-12-25).
            log.info("atsapply_second_look", job_id=job_id, left=left[:3])
            # On every site: Experian's name and email boxes had their answers and were still empty (2026-12-28).
            for _ in range(WD_LOOKS if workday else 1):
                done = page.evaluate("() => window.__jabPasses || 0")
                page.evaluate("() => window.__jabRescan && window.__jabRescan(true)")
                wait_filled(page, after=done)
                left = problems(page) + empty_required(page)
                if not left:
                    break
        if left:
            return _fail(page, job, "unanswered", "skipped", "a question has no stored answer", left)
        if step == 0 and resume_attached(page, settings.resume_filename) is False \
                and sites.kind(job["site"]) == "successfactors":
            _upload_resume(page, job["job_id"])
        if step == 0 and not oracle and resume_attached(page, settings.resume_filename) is False:
            return _fail(page, job, "resume", "skipped", "the tailored resume did not upload")
        if step == 0 and not own_files:  # Workday's box comes on a later step: wd_resume, above
            # Which résumé is in the box, by its content (#353): another job's never goes out.
            seen, detail = resume_check(page, job_id)
            note["resume"] = f"{seen} {detail}" if seen in ("verified", "attached") else seen
            log.info("atsapply_resume_check", job_id=job_id, result=seen, detail=detail[:160])
            if seen == "wrong":
                return _fail(page, job, "resume-wrong", "skipped", "the resume in the upload box is not this job's")
        nxt = None
        if oracle:
            note.setdefault("answers", {})[step] = oracle_site.answers(page)
        if sites.kind(job["site"]) == "successfactors":
            # The step can redraw itself after a choice (a skeleton for a few seconds): Next is
            # looked for until it is back, rather than taking its absence for the last step.
            for _ in range(20):
                nxt = find_next(page)
                if nxt is not None or find_button(page, site.submit) is not None:
                    break
                time.sleep(0.75)
        if workday and answers_in(page) and problems(page) + empty_required(page):
            wait_filled(page, limit_s=20, quiet_s=4)  # the page changed after it was judged
        if workday and (false := wd_source(page, job_id, log)):
            return _fail(page, job, "source", "error", f"the source box kept a false answer: {false[:80]}")
        if workday:
            wd_settle(page, limit_s=10)
            lost = page.evaluate("() => window.__jabRetype ? window.__jabRetype() : 0")
            if lost:  # shown in the box, but not in Workday's own copy of the form (Philips' School)
                log.info("atsapply_workday_retyped", job_id=job_id, step=step + 1, boxes=lost)
                if typed := wd_type_lost(page):
                    log.info("atsapply_workday_typed", job_id=job_id, step=step + 1, boxes=typed)
            submit, nxt = wd_footer(page, site)
            if submit is not None:
                break
        if oracle:  # one with "Next" is not the last, whatever else on it says Submit (Pearson)
            nxt = find_next(page)
        # A SuccessFactors step with "Next" is not the last: no waiting for a Submit it doesn't have.
        submit = wait_for_button(page, site.submit) if nxt is None else None
        if submit is not None:
            break
        nxt = nxt or find_next(page)
        if nxt is None:
            break
        url_before, fields_before = page.url, page.evaluate(_FIELDS_SIG_JS)
        step_before = _wd_step_name(page) if workday else None
        if sites.kind(job["site"]) == "successfactors":
            _sf_unstick(page)
        try:
            nxt.click(timeout=10000)
        except Exception:  # noqa: BLE001 - covered (a busy layer, the bot's own panel): clicked from inside
            nxt.evaluate("e => e.click()")
        log.info("atsapply_next_page", job_id=job_id, step=step + 1)
        if workday:
            # Workday saves the step first (its button greyed): moved on once the progress bar
            # shows the next step; refused only on its error, or the button back with no move
            # (Accenture, 2026-12-18: judged at 2.5 s, mid-save, as "refused").
            moved = _wd_moved(page, step_before)
            if not moved and any(sites.CLOSED.search(e) for e in wd_errors(page)):
                # Taken down while it was being filled: "the job is no longer posted" (Genpact, 2026-12-24).
                return Outcome("closed", "the site says the job is closed", _shot(page, job_id, "closed"))
            for _ in range(WD_NEXT_ROUNDS):
                if moved:
                    break
                why = problems(page)
                if why or wd_errors(page):
                    # Refused for a field (a draft's How Did You Hear looked answered and was left; JLL
                    # 2026-12-18): Workday draws it again with its error, a pass fills it, Next again.
                    # More than once: Philips' page showed no error on the first press, then two at once,
                    # for a date and the resume it had dropped (2026-12-25).
                    done = page.evaluate("() => window.__jabPasses || 0")
                    page.evaluate("() => window.__jabRescan && window.__jabRescan(true)")
                    wait_filled(page, after=done)
                    page.evaluate("() => window.__jabRetype ? window.__jabRetype() : 0")
                    if typed := wd_type_lost(page):
                        log.info("atsapply_workday_typed", job_id=job_id, step=step + 1, boxes=typed)
                    got = wd_resume(page, job_id, log)
                    if got and got[0] == "failed":
                        return _fail(page, job, "resume", "skipped", "the tailored resume did not upload", [got[1]])
                    if got and got[0] == "attached":
                        note["resume"] = " ".join(got)
                # The page may have moved on by itself meanwhile, and on Review the same button is
                # Submit: pressed only while the step and the button's words are still the same.
                pressed = _wd_press_again(page, step_before)
                if pressed:
                    log.info("atsapply_next_again", job_id=job_id, step=step + 1, why=why[:3] or ["no move, no error"])
                moved = _wd_moved(page, step_before)
                if not pressed and not moved:
                    break
            if not moved:
                return _fail(page, job, "next-refused", "skipped", "the site refused the form",
                             wd_errors(page) + problems(page) + empty_required(page))
        time.sleep(2.5)
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:  # noqa: BLE001
            pass
        if not workday and page.url == url_before and page.evaluate(_FIELDS_SIG_JS) == fields_before:
            # Still the same page: it refused to move on (a box it wants is empty).
            return _fail(page, job, "next-refused", "skipped", "the site refused the form",
                         problems(page) + empty_required(page))
        if oracle and (failed := _oracle_first(page, job, note, log)):
            return failed
        if page.evaluate("() => !window.__jabAutoApply"):
            _inject(page, job_id, no_files=own_files)  # a new document: the userscript again
            wait_filled(page)
        else:
            # The same document, the next step drawn in it (Workday): a pass over this step, and
            # the wait is for that pass, not one from the step before (Accenture's "I accept." box
            # was left as the wait ended at once on page 4, 2026-12-18).
            if workday:
                wd_settle(page)
            done = page.evaluate("() => window.__jabPasses || 0")
            page.evaluate("() => window.__jabRescan && window.__jabRescan()")
            wait_filled(page, after=done)
    if submit is None:
        return _fail(page, job, "no-submit", "error", "no Submit button found")
    if oracle and not note.get("resume"):
        return _fail(page, job, "no-resume", "skipped", "no resume is attached: no step had a resume box the bot knows")
    if workday and not note.get("resume"):
        # No step this run went through held it: a saved application opened past My Experience shows
        # it on Review. Shown nowhere, nothing is sent (the box may go by a name not known here).
        if not wd_resume_on_review(page):
            return _fail(page, job, "no-resume", "skipped", "no resume is attached to the application: no step had a "
                         "resume box the bot knows, and the review page names none")
        note["resume"] = "unread"
    review, review_text = record_review(page, job_id)
    if oracle:  # its earlier pages are gone by now: what each held was kept
        review_text = "\n".join(f"Page {i + 1}: {line}" for i, held in sorted(note.get("answers", {}).items()) for line in held)
    if dry_run and note.get("unanswered"):
        asks = note["unanswered"]
        return Outcome("waiting", f"{len(asks)} question(s) need your answer, found on every step", _shot(page, job_id, "waiting"),
                       [d.get("question") or "" for d in asks], asks=asks)
    if not dry_run and is_practice_only(job_id):  # asked again right before the press
        return Outcome("skipped", "a practice run left placeholders in this application")
    if dry_run:
        _drawn(page, lambda: submit.scroll_into_view_if_needed(timeout=10000))
        return Outcome("dry_run", "filled; stopped before Submit", _shot(page, job_id, "ready-to-submit"),
                       review=review, review_text=review_text)
    first = _deep_text(page)
    before, said_before, code_before = page.url, bool(site.success.search(first)), bool(sites.EMAIL_CODE.search(first))
    _drawn(page, lambda: submit.click(timeout=15000))
    log.info("atsapply_submitted", job_id=job_id)
    try:
        return _after_submit(page, job, site, before, said_before, code_before, review, review_text)
    except Exception as exc:  # noqa: BLE001 - it may have gone through: never retried (no double application)
        return Outcome("unconfirmed", f"pressed Submit, then: {str(exc)[:150]}", _shot(page, job_id, "unconfirmed"),
                       review=review, review_text=review_text)


def _drawn(page, act) -> None:
    """``act`` on Submit. An Edge that has stopped drawing the page (minimised, covered) never shows a button
    as still: brought up, and once more (Pearson, 2026-12-27). Never again once the press has begun."""
    try:
        act()
    except Exception as exc:  # noqa: BLE001 - only the wait before the press is tried again
        said = str(exc)
        if "to be" not in said or "stable" not in said or "performing click" in said or "click action done" in said:
            raise
        page.bring_to_front()
        act()


def _after_submit(page, job: dict, site: sites.Site, before: str, said_before: bool, code_before: bool,
                  review: list[str], review_text: str) -> Outcome:
    """What the site did with the application. Once Submit is pressed, any doubt is "unconfirmed"
    (the operator checks; never retried), so no job is applied to twice."""
    job_id = job["job_id"]
    deadline = time.monotonic() + CONFIRM_WAIT_S
    code_tried, sent_at = False, datetime.now(timezone.utc)
    while time.monotonic() < deadline:
        time.sleep(0.8)
        text = _deep_text(page)
        if site.name == "oracle":
            if oracle_site.LINK_EMAILED.search(text):  # before the thanks: it is not sent until then
                return Outcome("email_code", "not sent yet: the site emailed a link to press to finish the application",
                               record_failure(page, job_id, "email-link", "a link was emailed", job_url=job.get("url", "")),
                               review=review, review_text=review_text)
            if not code_tried and oracle_site.state(page) == "code":
                code_tried = True
                if oracle_site.enter_code(page, job.get("company") or "", sent_at):
                    deadline = time.monotonic() + CONFIRM_WAIT_S
                    continue
        # The site's words count only if they are new, or the form has gone (an advert can say
        # "thank you for your interest" before anything is sent).
        if site.success.search(page.url) or (site.success.search(text) and (
                not said_before or page.url != before or page.evaluate(_FIELDS_JS) < 3)):
            return Outcome("applied", "submitted; the site confirmed it", keep_confirmation(page, job_id, text),
                           review=review, review_text=review_text)
        if not code_before and sites.EMAIL_CODE.search(text):
            return Outcome("email_code", "the site emailed a code to confirm the application",
                           record_failure(page, job_id, "email-code", "a code was emailed", job_url=job.get("url", "")),
                           review=review, review_text=review_text)
        if captcha(page):
            return Outcome("captcha", "the site showed a CAPTCHA after Submit",
                           record_failure(page, job_id, "captcha", "CAPTCHA after Submit", job_url=job.get("url", "")))
    left = refusal(page, site, before)
    if left:
        # Still on the form with its Submit button, and the site says why (an error, a required
        # field left empty, a field the browser calls invalid): it was not sent. Tried again
        # once the cause is fixed; never "unconfirmed" (#290: DataMark and Snowflake were refused,
        # reported as "no confirmation" and never retried).
        # A question left empty as optional that the site wants after all: required from now on,
        # so the retry fills a saved answer or asks it on the questions bot.
        try:
            fields = page.evaluate("() => window.__jabFieldsNow ? window.__jabFieldsNow() : []") or []
        except Exception:  # noqa: BLE001
            fields = []
        wanted = demanded.flagged(fields, left)
        if wanted:
            demanded.note(wanted, job_id)
            left = left + [f"Now required: {q[:120]}" for q in wanted]
        return _fail(page, job, "rejected", "skipped", "the site refused the form", left)
    return Outcome("unconfirmed", "pressed Submit but saw no confirmation",
                   record_failure(page, job_id, "no-confirm", "pressed Submit but saw no confirmation",
                                  job_url=job.get("url", "")), review=review, review_text=review_text)
