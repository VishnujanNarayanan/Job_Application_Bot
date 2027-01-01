"""Easy Apply on LinkedIn, in the attached Edge.

The form inside the Easy Apply dialog is filled by the same userscript the
operator uses by hand (src/endpoint/static/jab.user.js), injected in its
auto-apply mode: it reads only the dialog and fills it from the endpoint's
answers, including the tailored resume. This module only moves through the
dialog: it waits for each step to be filled, refuses to go on when a field is
left unanswered (red) or LinkedIn shows an error, checks that the tailored PDF
is the selected resume, and presses Next / Review / Submit.

Nothing is guessed: an unanswered question discards the application and the
job is reported, so the answer can be added and the job retried by hand.
"""

from __future__ import annotations

import base64
import json
import os
import math
import random
import re
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import structlog

from src.autoapply import refused
from src.config import settings
from urllib.parse import quote  # a job id may hold a space ("ashby-par technology-...", 2026-12-23)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "src" / "endpoint" / "static" / "jab.user.js"
# The endpoint the userscript and bots talk to; JAB_ENDPOINT points a staging run at its own copy.
ENDPOINT = os.environ.get("JAB_ENDPOINT", "http://localhost:8000")
SHOTS = ROOT / "data" / "autoapply" / "screens"
# Per-step captures (capture_step); deleted by mistake on 2026-11-30, which
# turned every capture into a silently caught NameError.
STEPS = ROOT / "data" / "autoapply" / "steps"

# LinkedIn's 2026 pages: obfuscated classes; the apply flow is a native <dialog>.
MODAL = "dialog[open], div.jobs-easy-apply-modal, div[role='dialog']"
SCOPE = "dialog[open], .jobs-easy-apply-modal, [role='dialog']"
EASY_BUTTON = re.compile(r"^\s*easy apply(\s+to\b.*)?\s*$", re.I)
PRIMARY = re.compile(r"^(submit application|review( your application)?|continue to next step|next)$", re.I)

GM_SHIM = r"""(() => {
  window.GM_registerMenuCommand = () => {};
  window.__gm = window.__gm || {};
  window.GM_getValue = (k, d) => (k in window.__gm ? window.__gm[k] : d);
  window.GM_setValue = (k, v) => { window.__gm[k] = v; };
  window.GM_xmlhttpRequest = (o) => {
    window.__jabRequest({method: o.method, url: o.url, headers: o.headers || {}, data: o.data || null,
                         blob: o.responseType === 'blob'}).then((r) => {
      let response = r.text;
      if (r.b64 !== null) {
        const bin = atob(r.b64); const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        response = new Blob([bytes], {type: r.type || 'application/octet-stream'});
      }
      o.onload({status: r.status, responseText: r.text, response});
    }).catch((e) => o.onerror && o.onerror(e));
  };
})()"""


@dataclass
class Outcome:
    status: str            # applied | dry_run | not_easy_apply | already_applied | closed | skipped | login | error
    detail: str = ""
    screenshot: str = ""
    questions: list[str] = field(default_factory=list)
    defaults: list[str] = field(default_factory=list)   # questions answered by the never-skip defaults
    asks: list[dict] = field(default_factory=list)      # those questions in full (options, guess): asked on Telegram
    posted: str = ""       # "35 minutes ago", as the job page says (last: positional callers never reach it)
    review: list[str] = field(default_factory=list)     # the Review page, top to bottom, as pictures
    review_text: str = ""                               # and as text: every answer that was sent
    resume: str = ""       # which résumé went (#353): "verified <fingerprint>", "unread", "wrong"


def _pause(lo: float = 0.7, hi: float = 1.8) -> None:
    """A person's pace between actions."""
    time.sleep(random.uniform(lo, hi))


def _forward(page_request: dict) -> dict:
    """The userscript's GM_xmlhttpRequest, done here (no CORS, no browser cookies)."""
    req = urllib.request.Request(page_request["url"], data=(page_request.get("data") or "").encode() or None,
                                 method=page_request.get("method") or "GET",
                                 headers=page_request.get("headers") or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body, status, ctype = r.read(), r.status, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:  # type: ignore[attr-defined]
        body, status, ctype = e.read(), e.code, e.headers.get("Content-Type", "")
    if page_request.get("blob"):
        return {"status": status, "text": "", "b64": base64.b64encode(body).decode(), "type": ctype}
    return {"status": status, "text": body.decode("utf-8", "replace"), "b64": None, "type": ctype}


#: The job each open page is on. One page serves a whole run, and a page takes ``__jabRequest`` once.
_ON_JOB: dict[int, str] = {}


def _forward_job(page):
    """:func:`_forward`, with the answers kept for this job alone (#443) in the boxes no saved answer fits.
    The job is looked up at each request: bound once, every later job of a run was given the first job's
    answers, found none of its own and waited on them (2026-12-30)."""
    from src.autoapply.reader import fill_unknown, heard, job_answers

    def forward(page_request: dict) -> dict:
        reply = _forward(page_request)
        matching = (page_request.get("url") or "").endswith("/autofill/match") and page_request.get("data")
        if matching:
            heard(page_request, reply)
        mine = job_answers(_ON_JOB.get(id(page), "")) if matching else []
        return fill_unknown(page_request, reply, mine) if mine else reply

    return forward


def on_job(page, job_id: str) -> None:
    """``page`` is on this job from now on."""
    _ON_JOB[id(page)] = job_id
    try:
        page.expose_function("__jabRequest", _forward_job(page))
    except Exception:  # noqa: BLE001 - already exposed on this page
        pass


def page_state(page) -> str:
    """What the job page offers: easy | external | applied | closed | login | unknown."""
    url = page.url
    if re.search(r"/(login|authwall|checkpoint|uas/login)", url):
        return "login"
    text = page.evaluate("() => (document.querySelector('main') || document.body).innerText.slice(0, 6000)")
    if re.search(r"no longer accepting applications", text, re.I):
        return "closed"
    if _easy_button(page) is not None:
        return "easy"
    buttons = page.evaluate("""() => [...document.querySelectorAll('button, a')].filter(b => b.offsetWidth || b.offsetHeight)
        .map(b => ((b.getAttribute('aria-label') || '') + ' ' + (b.innerText || '')).trim()).slice(0, 400)""")
    if re.search(r"\bapplied\b.{0,40}\bago\b|application submitted|you applied", text, re.I):
        return "applied"
    if any(re.search(r"^apply\b|apply on company", b.strip(), re.I) for b in buttons):
        return "external"
    return "unknown"


def _easy_button(page):
    """The job's own Easy Apply control: aria-label "Easy Apply to this job". Since 29 Nov 2026
    LinkedIn makes it a link (<a>) with the icon and "Easy Apply" inside; before, a <button>
    reading "Easy Apply". Similar-job cards are links too, but never carry that label."""
    for b in page.query_selector_all("a[aria-label], button"):
        try:
            if not b.is_visible():
                continue
            label = (b.get_attribute("aria-label") or "").strip()
            if re.match(r"^easy apply to\b", label, re.I):
                return b
            if b.evaluate("e => e.tagName") == "BUTTON" and (EASY_BUTTON.match(label) or EASY_BUTTON.match((b.inner_text() or "").strip())):
                return b
        except Exception:  # noqa: BLE001 - detached while looking
            continue
    return None


#: Finds LinkedIn's "Continue applying" control in one call: a visible button,
#: link or role=button whose text is "Continue"/"Continue applying" or whose
#: label starts "Continue applying". It is marked so Playwright clicks it.
_CONTINUE_JS = """() => {
    document.querySelectorAll('[data-jab-continue]').forEach(e => e.removeAttribute('data-jab-continue'));
    const shown = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
    for (const e of document.querySelectorAll('button, a, [role=button]')) {
        const text = (e.innerText || '').trim(), label = (e.getAttribute('aria-label') || '').trim();
        if ((/^continue( applying)?$/i.test(text) || /^continue applying/i.test(label)) && shown(e)) {
            e.setAttribute('data-jab-continue', '1');
            return true;
        }
    }
    return false;
}"""


def _through_interstitials(page) -> None:
    """LinkedIn sometimes shows a "Job search safety reminder" before the form:
    its "Continue applying" button opens the application.

    One search inside the page, not three browser round trips per button and
    link: a LinkedIn job page has hundreds of links, and this runs at every
    step, which made each step take 30 to 100 seconds (from 2026-11-30)."""
    for _ in range(2):
        try:
            if not page.evaluate(_CONTINUE_JS):
                return
            page.locator("[data-jab-continue]").first.click(timeout=5000)
        except Exception:  # noqa: BLE001 - the form goes on; a missed reminder shows up as no dialog
            return
        time.sleep(1.0)


def _modal(page):
    for sel in MODAL.split(", "):
        el = page.query_selector(sel)
        if el and el.is_visible():
            return el
    return None


def ask_unknown() -> bool:
    """A question with no saved answer holds the job and is asked on Telegram (``autoapply.ask_unknown``)."""
    return bool(settings.autoapply.get("ask_unknown", True))


def never_skip() -> bool:
    return bool(settings.autoapply.get("never_skip", True))


def _inject(page, job_id: str) -> None:
    script = (SCRIPT.read_text(encoding="utf-8").replace("__JAB_ENDPOINT__", ENDPOINT)
              .replace("__JAB_HOST__", "localhost"))
    page.evaluate("(a) => { window.__jabAutoApply = a; window.__jabPasses = 0; }",
                  {"jobId": job_id, "scope": SCOPE, "overwrite": True, "noFiles": True,
                   "neverSkip": never_skip(),
                   "years": math.ceil(float(settings.operator.get("years_experience") or 1))})
    page.evaluate(GM_SHIM)
    page.evaluate(script)


def _wait_filled(page, before: int, limit_s: float = 8.0) -> None:
    """Until the userscript has filled this step: as soon as it is done, not a fixed wait.

    It reports ``__jabBusy`` while filling. A step with nothing to fill (the
    resume list, the review) gets no pass at all, so after ~3 s without one the
    step counts as filled.
    """
    start = time.monotonic()
    while time.monotonic() - start < limit_s:
        busy, passes = page.evaluate("() => [!!window.__jabBusy, window.__jabPasses || 0]")
        if busy:
            time.sleep(0.2)
            continue
        if passes > before:
            time.sleep(0.6)  # one more look: a filled field can reveal another
            if not page.evaluate("() => !!window.__jabBusy") and page.evaluate("() => window.__jabPasses || 0") == passes:
                return
            continue
        if time.monotonic() - start > 2.0:
            return
        time.sleep(0.15)


def _problems(modal) -> list[str]:
    """Questions left unanswered (red) and LinkedIn's own error messages."""
    return modal.evaluate("""(m) => {
        const out = [];
        // A box the Job Bot outlined but the page shows answered (LinkedIn's remembered answer, a
        // radio redrawn after the click) is answered: the page, not the outline, decides.
        const answered = (e) => {
            const box = e.matches('input, select, textarea') ? e : null;
            if (box && box.type !== 'radio' && box.type !== 'checkbox') return !!(box.value || '').trim()
                && !/^(select|select an option|choose|--)/i.test(box.value.trim());
            const scope = e.closest('fieldset, [role=radiogroup], [role=group]') || e;
            return !!scope.querySelector('input:checked, [aria-checked=true], [aria-selected=true]');
        };
        for (const e of m.querySelectorAll('.jab-missing')) if (!answered(e)) out.push((e.title || '').replace(/^Job Bot:\\s*/, '') + ' | ' +
            ((e.closest('[data-test-form-element], .jobs-easy-apply-form-element, fieldset, div') || e).innerText || '').trim().slice(0, 140));
        // LinkedIn's errors -- not its confirmations ("Resume uploaded successfully" uses the same alert box).
        const errs = [...m.querySelectorAll('.artdeco-inline-feedback--error, [role=alert], [aria-live=assertive], [id^="error-message"]')];
        for (const f of m.querySelectorAll('[aria-describedby]'))
            for (const id of f.getAttribute('aria-describedby').split(/\s+/)) { const e = id && m.querySelector('#' + CSS.escape(id)); if (e) errs.push(e); }
        // LinkedIn's words in plain text too (2026: the describedby id may not exist).
        for (const e of m.querySelectorAll('p, span, div')) {
            if (e.children.length) continue;
            // LinkedIn's error wording only; never a question ("Please enter your notice period").
            if (/^(this field is required|invalid input|please enter a valid [^.]{0,40}|please (select|choose) an option|please make a selection|enter a (valid|whole|decimal) (number|value)[^.]{0,40})\.?$/i
                .test((e.innerText || '').trim())) errs.push(e);
        }
        // Which question an error is about (#290: "This field is required" alone named none): the
        // label of the one box in the smallest block holding both the error and that box.
        const owner = (e) => {
            for (let b = e.parentElement, d = 0; b && b !== m && d < 6; b = b.parentElement, d++) {
                const boxes = [...b.querySelectorAll('input:not([type=hidden]), select, textarea, [role=combobox], fieldset')];
                if (!boxes.length) continue;
                if (boxes.length > 1 && !boxes.every((x) => x.closest('fieldset') === boxes[0].closest('fieldset'))) return '';
                const x = boxes[0];
                const lab = (x.labels && x.labels[0]) || b.querySelector('label, legend');
                const t = ((lab && lab.innerText) || x.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').replace(/[*✱]\\s*$/, '').trim();
                return t.slice(0, 100);
            }
            return '';
        };
        for (const e of [...new Set(errs)]) {
            const t = (e.innerText || '').trim().split('\\n')[0].trim();
            if (!(e.offsetWidth || e.offsetHeight) || !t || /success|uploaded|saved|added/i.test(t)) continue;
            if (/please|required|invalid|enter a|select a|must|error|can.?t be|cannot be|too (long|short)|larger than|smaller than|between/i.test(t)) {
                const q = owner(e);
                out.push('LinkedIn: ' + (q ? q + ' — ' : '') + t.slice(0, 140));
            }
        }
        return [...new Set(out)]; }""")


def _today_us() -> str:
    """LinkedIn's card date, M/D/YYYY without leading zeros."""
    d = datetime.now()
    return f"{d.month}/{d.day}/{d.year}"


def _resume_step(modal) -> bool:
    """This step asks for the resume: it has an "Upload resume" control."""
    return bool(modal.evaluate("""(m) => [...m.querySelectorAll('button, label, [role=button]')]
        .some(b => (b.offsetWidth || b.offsetHeight) && /^\\s*upload resume\\s*$/i.test(b.innerText || ''))"""))


def _selected_resume(modal) -> str:
    """Text of the resume card whose radio is selected."""
    return modal.evaluate("""(m) => {
        const picked = [...m.querySelectorAll('input[type=radio]:checked, [role=radio][aria-checked=true], [aria-checked=true]')];
        for (const r of picked) {
            let card = r; for (let i = 0; card && i < 6 && !/\\.(pdf|docx?)/i.test(card.innerText || ''); i++) card = card.parentElement;
            if (card) return (card.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
        }
        return ''; }""")


_CARD_FILE_JS = """(m, pick) => {
    const radios = [...m.querySelectorAll('input[type=radio], [role=radio]')];
    const card = (r) => { let c = r; for (let i = 0; c && i < 6 && !/\\.(pdf|docx?)/i.test(c.innerText || ''); i++) c = c.parentElement; return c; };
    const link = (c) => { const a = c && c.querySelector('a[href*="ambry"]'); return a ? a.href : ''; };
    if (pick === null) {
        const on = radios.find(r => r.checked || r.getAttribute('aria-checked') === 'true');
        return on ? link(card(on)) : null;
    }
    return radios.map(r => ({href: link(card(r)), text: (card(r) && card(r).innerText || '')})); }"""

log = structlog.get_logger()

#: Which résumé each job's application carried (#353): "verified <fingerprint>" / "unread".
RESUME_SEEN: dict[str, str] = {}


def _card_file(page, href: str) -> bytes | None:
    """The file behind a résumé card (LinkedIn's own copy), or None."""
    try:
        r = page.context.request.get(href, timeout=60000)
        body = r.body() if r.ok else b""
        return body if body[:4] == b"%PDF" else None
    except Exception:  # noqa: BLE001
        return None


def selected_is_mine(page, modal, job_id: str, mine: bytes, today: str, stem: str) -> bool | None:
    """Is the selected résumé card this job's tailored PDF (#353)? Every card has the same file
    name, and several are dated today, so its file is downloaded and compared by content.

    A card LinkedIn has stored links to its file. The one just uploaded has no link yet (seen
    2026-12-24; every older card had one): selected, it is this upload. When another job's card
    is selected, the card with this job's file, or the fresh one, is selected instead.
    True: the selected card is this job's. False: it is another's and no card could be put right.
    None: its file couldn't be read (asked again until time is up)."""
    from src.resume_fingerprint import fingerprint

    want = fingerprint(mine)
    _MINE[job_id] = want
    href = modal.evaluate(_CARD_FILE_JS, None)
    if href is None:
        return None  # nothing selected yet
    if href == "":
        RESUME_SEEN[job_id] = "uploaded"  # the fresh upload, selected: checked again once sent
        return True
    data = _card_file(page, href)
    if data is None:
        RESUME_SEEN[job_id] = "unread"
        return None
    if fingerprint(data) == want:
        RESUME_SEEN[job_id] = f"verified {want}"
        return True
    log.warning("autoapply_resume_not_mine", job_id=job_id, selected=fingerprint(data), want=want)
    cards = modal.evaluate(_CARD_FILE_JS, True) or []
    radios = modal.query_selector_all("input[type=radio], [role=radio]")
    for i, c in enumerate(cards[:12]):
        text = c.get("text") or ""
        if c.get("href") == href or stem not in text or today not in text or i >= len(radios):
            continue
        if c.get("href"):
            got = _card_file(page, c["href"])
            if got is None or fingerprint(got) != want:
                continue
        try:
            radios[i].click(force=True)
        except Exception:  # noqa: BLE001
            radios[i].evaluate("e => e.click()")
        time.sleep(0.8)
        if modal.evaluate(_CARD_FILE_JS, None) == c.get("href"):
            RESUME_SEEN[job_id] = f"verified {want}" if c.get("href") else "uploaded"
            return True
    RESUME_SEEN[job_id] = "wrong"
    return False


#: This job's tailored PDF fingerprint, for the check once sent.
_MINE: dict[str, str] = {}


def sent_resume(page, job_id: str, job_url: str) -> str:
    """The résumé LinkedIn holds for an application just sent (#353): the job page's "View
    resume" file, compared by content with this job's. "verified <fp>" / "wrong <fp>" / ""."""
    from src.resume_fingerprint import fingerprint

    want = _MINE.pop(job_id, None)
    if not want:
        return ""
    look = None
    try:  # a tab of its own: the application's page is left as it is
        look = page.context.new_page()
        look.goto(job_url, wait_until="domcontentloaded", timeout=60000)
        _pause(3.0, 5.0)
        href = look.get_by_role("link", name="View resume").first.get_attribute("href", timeout=10000)
        data = _card_file(look, href) if href else None
    except Exception as exc:  # noqa: BLE001 - the application is sent; this only records it
        log.warning("autoapply_sent_resume_unread", job_id=job_id, error=str(exc)[:150])
        return ""
    finally:
        if look is not None:
            try:
                look.close()
            except Exception:  # noqa: BLE001
                pass
    if data is None:
        return ""
    got = fingerprint(data)
    if got != want:
        log.error("autoapply_sent_wrong_resume", job_id=job_id, sent=got, want=want)
        return f"wrong {got}"
    return f"verified {want}"


def upload_tailored(page, modal, job_id: str, filename: str) -> bool:
    """Upload this job's tailored PDF and make sure it is the selected resume.

    LinkedIn pre-selects the resume used last time. The "Upload resume" button
    opens the system file picker; Playwright intercepts it (no window opens) and
    the PDF is handed to its file input directly.
    """
    pdf = _forward({"url": f"{ENDPOINT}/resume/{quote(job_id, safe='')}.pdf", "blob": True})
    if pdf["status"] != 200:
        return False
    button = None
    for b in modal.query_selector_all("button, label, [role=button]"):
        if b.is_visible() and re.fullmatch(r"\s*upload resume\s*", b.inner_text() or "", re.I):
            button = b
            break
    if button is None:
        return False
    with page.expect_file_chooser(timeout=10000) as chooser:
        button.click()
    chooser.value.element.evaluate("""(el, a) => {
        const bin = atob(a.b64); const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const dt = new DataTransfer(); dt.items.add(new File([bytes], a.name, {type: 'application/pdf'}));
        el.files = dt.files; el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true}));
    }""", {"b64": pdf["b64"], "name": filename})
    stem, today = filename.rsplit(".", 1)[0], _today_us()
    mine = base64.b64decode(pdf["b64"])
    deadline = time.monotonic() + 30
    seen = False
    while time.monotonic() < deadline:  # the upload takes a moment
        time.sleep(0.3)
        chosen = _selected_resume(modal)
        if stem in chosen and today in chosen:
            # A card named and dated like it may be another job's from today (2026-12-24: right
            # after the upload LinkedIn still had the 13:16 job's card selected): checked by its
            # file's content, again until the new upload is the one selected and readable.
            seen = selected_is_mine(page, modal, job_id, mine, today, stem)
            if seen:
                return True
            time.sleep(1.5)
            continue
        # Uploaded but not selected: pick the card dated today.
        card = modal.evaluate_handle("""(m, a) => [...m.querySelectorAll('input[type=radio], [role=radio]')].find(r => {
            let c = r; for (let i = 0; c && i < 6 && !(c.innerText || '').includes(a.stem); i++) c = c.parentElement;
            return c && (c.innerText || '').includes(a.today); }) || null""", {"stem": stem, "today": today})
        el = card.as_element() if card else None
        if el is not None:
            try:
                el.click(force=True)
            except Exception:  # noqa: BLE001
                pass
    # Out of time. A card whose file LinkedIn never let us read is taken as before (its name and
    # today's date), and recorded as unread; one shown to be another job's never is.
    return seen is None


def _primary(modal):
    for b in modal.query_selector_all("button"):
        text = (b.inner_text() or "").strip()
        label = (b.get_attribute("aria-label") or "").strip()
        if b.is_visible() and b.is_enabled() and (PRIMARY.match(text) or PRIMARY.match(label)):
            return b, (text if PRIMARY.match(text) else label)
    return None, ""


def _discard(page) -> None:
    """Close the application without sending it: X, then LinkedIn's "Discard"."""
    modal = _modal(page)
    if not modal:
        return
    close = modal.query_selector("button[aria-label='Dismiss'], button[aria-label*='Close'], button[data-test-modal-close-btn]")
    if close:
        close.click()
    # LinkedIn then asks "Save this application?": wait for it and answer Discard.
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        for b in page.query_selector_all("button"):
            try:
                if b.is_visible() and (b.inner_text() or "").strip().lower() == "discard":
                    b.click()
                    time.sleep(0.5)
                    return
            except Exception:  # noqa: BLE001
                continue
        time.sleep(0.3)


def other_job(page, job_url: str) -> str:
    """The id of ANOTHER job the tab is on, or "": whatever that page shows says nothing about this
    job, and nothing may be filled or sent there (#473)."""
    def number(url: str) -> str:
        m = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d{6,})", url or "")
        return m.group(1) if m else ""

    here, mine = number(page.url), number(job_url)
    return here if here and mine and here != mine else ""


def _strayed(page, job_url: str) -> Outcome | None:
    there = other_job(page, job_url)
    return Outcome("error", f"the browser tab went to another job ({there})") if there else None


def submitted(page) -> bool:
    """LinkedIn shows the application as sent: the confirmation, or the job page's
    "Application submitted" status."""
    try:
        return bool(page.evaluate(
            "() => /application (was )?sent|application submitted|you applied|applied \\d/i"
            ".test(document.body.innerText.slice(0, 30000))"))
    except Exception:  # noqa: BLE001
        return False


def _shot(page, job_id: str, tag: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^a-z0-9-]+', '-', job_id.lower())}-{tag}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:  # noqa: BLE001
        return ""


FAILURES = ROOT / "data" / "autoapply" / "failures"


def record_failure(page, job_id: str, tag: str, detail: str, questions: list[str] | None = None,
                   job_url: str = "") -> str:
    """Keep everything needed to fix a failure later (``docs/autoapply.md``, "Failures").

    data/autoapply/failures/<time>-<job>-<tag>/ gets the screenshot, the Easy Apply
    dialog's HTML (or the page's, when no dialog is open) with the Job Bot's marks
    on what it could not answer or recognise, the questions LinkedIn flagged, the
    answers the Job Bot defaulted, and its own report. One line per failure goes to
    failures/index.jsonl, which a Claude session works through. Gitignored: it
    holds the operator's own form data.
    """
    import json

    when = datetime.now()
    name = f"{when:%Y%m%d-%H%M%S}-{re.sub(r'[^a-z0-9-]+', '-', job_id.lower())}-{tag}"
    folder = FAILURES / name
    folder.mkdir(parents=True, exist_ok=True)
    info: dict = {"at": when.isoformat(timespec="seconds"), "job_id": job_id, "url": job_url or page.url,
                  "tag": tag, "detail": detail, "questions": list(questions or []), "status": "open"}
    try:
        page.screenshot(path=str(folder / "screen.png"), full_page=False)
    except Exception:  # noqa: BLE001
        pass
    try:
        modal = _modal(page)
        html = modal.evaluate("(m) => m.outerHTML") if modal is not None else page.content()
        (folder / ("dialog.html" if modal is not None else "page.html")).write_text(html)
        info["marked"] = page.evaluate("""() => [...document.querySelectorAll('.jab-missing, .jab-optional, .jab-unknown, [title^="Job Bot"]')]
            .map((e) => ({title: e.title || '', text: (e.closest('fieldset, div') || e).innerText.trim().slice(0, 200),
                          html: e.outerHTML.slice(0, 600)})).slice(0, 30)""")
        info["defaults"] = page.evaluate("() => window.__jabFallbacks || []")
        info["report"] = page.evaluate("() => window.__jabReport || null")
    except Exception as exc:  # noqa: BLE001 - keep what we have
        info["capture_error"] = str(exc)[:200]
    (folder / "failure.json").write_text(json.dumps(info, indent=1, ensure_ascii=False, default=str))
    with (FAILURES / "index.jsonl").open("a") as fh:
        fh.write(json.dumps({k: info[k] for k in ("at", "job_id", "tag", "detail", "questions")}
                            | {"folder": name, "status": "open"}, ensure_ascii=False) + "\n")
    return str(folder / "screen.png")


def _put_right(page, stuck: list[dict], fixes: list[dict], job: dict) -> bool:
    """Each refused answer replaced by another form of the same fact. False, with nothing typed, when one has none:
    the job waits for the operator anyway."""
    found = []
    for s in stuck:
        if sum(f["question"] == s["question"] for f in fixes) >= refused.MAX_CORRECTIONS or (value := refused.correct(s, job)) is None:
            return False
        found.append({"question": s["question"], "value": value, "digits": refused.digits(s)})
    if not all(page.evaluate("([q, v]) => window.__jabCorrect ? window.__jabCorrect(q, v) : false", [f["question"], f["value"]]) for f in found):
        return False
    for f in found:  # the newest for each question is the one the site took
        fixes[:] = [x for x in fixes if x["question"] != f["question"] or x["value"] != f["value"]] + [f]
    return True


def _fail(page, job_id: str, tag: str, status: str, detail: str, questions: list[str] | None = None,
          job_url: str = "") -> Outcome:
    shot = record_failure(page, job_id, tag, detail, questions, job_url)
    _discard(page)
    return Outcome(status, detail, shot, list(questions or []))


_LIMIT = re.compile(r"reached (today.s |today's |your |the )?(daily )?easy apply limit|limit easy apply submissions|"
                    r"easy apply limit for today|continue applying tomorrow", re.I)


def limit_reached(page) -> bool:
    """LinkedIn telling us to stop: its Easy Apply limit pop-up. Only dialogs are read, never the
    page (a job description saying "try again later" is not a limit)."""
    try:
        text = page.evaluate("""() => [...document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog]')]
            .map(d => d.innerText || '').join(' \\n ').slice(0, 5000)""")
        return bool(_LIMIT.search(text))
    except Exception:  # noqa: BLE001
        return False


def _profile_companies() -> list[str]:
    from src.autofill.facts import load_facts
    from src.autofill.matcher import norm

    return [norm(w.get("company") or "") for w in load_facts().values.get("_work") or [] if w.get("company")]


def _known_company(name: str, known: list[str]) -> bool:
    from src.autofill.matcher import norm

    n = norm(name)
    return bool(n) and any(n == k or (len(n) > 3 and (n in k or k in n)) for k in known)


#: The form's entries copied from the LinkedIn profile that are open for editing: company or school, dates
#: empty?, and a school whose required Degree is empty while another education entry stays (Class 12 on
#: the profile beside the B.Tech: Blumetra and TerraTern asked for its degree, 2026-12-26).
_ENTRIES_JS = """(m) => [...m.querySelectorAll('button')].filter(b => /^\\s*delete (experience|education)\\s*$/i.test(b.innerText || '')).map((b, i) => {
        let box = b.parentElement;
        for (let k = 0; k < 8 && box && !box.querySelector('input'); k++) box = box.parentElement;
        for (let k = 0; k < 8 && box && ![...box.querySelectorAll('input')].some(x => /company|school/i.test((x.labels && x.labels[0] && x.labels[0].innerText) || x.getAttribute('aria-label') || '')); k++) box = box.parentElement;
        const ins = box ? [...box.querySelectorAll('input')] : [];
        const lab = (x) => ((x.labels && x.labels[0] && x.labels[0].innerText) || x.getAttribute('aria-label') || '').trim();
        const company = (ins.find(x => /^(company|school)/i.test(lab(x))) || {}).value || '';
        const sels = box ? [...box.querySelectorAll('select')] : [];
        const datesEmpty = sels.length > 0 && sels.some(s => s.selectedIndex <= 0 || /^(month|year)$/i.test((s.value || '').trim()));
        const degree = ins.find(x => /^degree/i.test(lab(x)));
        const others = [...m.querySelectorAll('button')].some(o => /^edit\\s+\\S/i.test(o.getAttribute('aria-label') || ''))
            || [...m.querySelectorAll('input')].some(o => o !== degree && /^degree/i.test(lab(o)) && o.value.trim());
        const noDegree = !!degree && !degree.value.trim() && (degree.required || /\\*/.test(lab(degree))) && others;
        return {i, company, datesEmpty, noDegree};
    })"""


def _dateless_left(modal) -> bool:
    """Is a copied entry without dates, or a school without its degree, still in the form (it couldn't be deleted)?"""
    try:
        return any(e["datesEmpty"] or e["noDegree"] for e in modal.evaluate(_ENTRIES_JS))
    except Exception:  # noqa: BLE001
        return False


CLICK_MS = 15000


def _press(button) -> None:
    """Click, and when the click can't get through in time, click it in the page itself: a minimised
    Edge draws slowly, and one deletion took 12-28 s where a click was given 5 (2026-12-26)."""
    try:
        button.click(timeout=CLICK_MS)
    except Exception:  # noqa: BLE001
        button.evaluate("e => e.click()", timeout=10000)


def _remove_unknown_jobs(page, job_id: str, log) -> int:
    """LinkedIn copies jobs and schools from the operator's LinkedIn profile into the form. One the bot's
    profile doesn't know, with its dates left empty, can't be filled honestly: it is removed
    (Delete experience, then Remove), as the operator does by hand. LinkedIn: "This will not
    affect your LinkedIn profile or future applications". Returns how many were removed."""
    find = _ENTRIES_JS
    modal = _modal(page)
    if modal is None:
        return 0
    known = None
    removed = 0
    for _ in range(10):
        entries = modal.evaluate(find)
        if not entries:
            break
        if known is None:
            known = _profile_companies()
        # The operator's rule: a copied job without dates goes, whatever the company (the ones
        # LinkedIn has dates for stay). Filling it from the profile proved unreliable.
        target = next((e for e in entries if e["datesEmpty"] or e["noDegree"]), None)
        if target is None:
            break
        try:
            _press(page.locator(MODAL).first.get_by_role(
                "button", name=re.compile(r"^\s*delete (experience|education)\s*$", re.I)).nth(target["i"]))
            _press(page.get_by_role("button", name=re.compile(r"^\s*remove\s*$", re.I)).last)
        except Exception as exc:  # noqa: BLE001 - leave it; the step fails and is tried again
            log.warning("autoapply_remove_job_failed", job_id=job_id, company=target["company"], error=str(exc)[:200])
            break
        removed += 1
        log.info("autoapply_removed_dateless_entry", job_id=job_id, name=target["company"])
        time.sleep(0.8)
        modal = _modal(page) or modal
    return removed


def _question_shot(page, job_id: str, question: str) -> str:
    """A picture of one question as LinkedIn shows it: the question scrolled to the middle of
    the dialog, and the whole dialog photographed (a cut-out rectangle came out garbled in a
    scrolling dialog). "" when none could be taken."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{datetime.now():%Y%m%d-%H%M%S%f}-{re.sub(r'[^a-z0-9-]+', '-', job_id.lower())}-q.png"
    try:
        modal = page.locator(MODAL).first
        q = question.strip()
        if q:
            hit = modal.locator(f"[aria-label={json.dumps(q)}]").first
            if not hit.count():
                hit = modal.get_by_text(q[:80], exact=False).first
            if hit.count():
                hit.evaluate("e => e.scrollIntoView({block: 'center'})")
                time.sleep(0.3)
        modal.screenshot(path=str(path), timeout=5000)
        return str(path)
    except Exception:  # noqa: BLE001
        return ""

APPLIED = ROOT / "data" / "autoapply" / "applied"


def record_review(page, job_id: str, max_shots: int = 6) -> tuple[list[str], str]:
    """The Review page as sent: pictures top to bottom (the dialog scrolls) and its whole text,
    kept in data/autoapply/applied/<job>/ (gitignored) and sent with the Applied message."""
    folder = APPLIED / f"{datetime.now():%Y%m%d-%H%M}-{re.sub(r'[^a-z0-9-]+', '-', job_id.lower())}"
    shots: list[str] = []
    text = ""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        modal = page.locator(MODAL).first
        text = modal.inner_text(timeout=5000)
        (folder / "review.txt").write_text(text)
        # The part of the dialog that scrolls.
        box = modal.evaluate_handle("""(m) => [...m.querySelectorAll('*')].find(e => e.scrollHeight > e.clientHeight + 40
            && /(auto|scroll)/.test(getComputedStyle(e).overflowY)) || m""")
        box.evaluate("e => { e.scrollTop = 0; }")
        for n in range(max_shots):
            time.sleep(0.3)
            path = folder / f"review-{n + 1}.png"
            modal.screenshot(path=str(path), timeout=5000)
            shots.append(str(path))
            moved = box.evaluate("e => { const t = e.scrollTop; e.scrollTop = t + e.clientHeight * 0.85; return e.scrollTop > t; }")
            if not moved:
                break
        box.evaluate("e => { e.scrollTop = e.scrollHeight; }")  # the Submit button in view again
    except Exception:  # noqa: BLE001 - a missing record never stops an application
        pass
    return shots, text


def capture_step(page, job_id: str, step: int, button: str) -> None:
    """Before pressing a button: a screenshot of the dialog, its text as read, and every field the
    form-filler found (question, kind, options, value now, where the answer came from). Kept per
    job in data/autoapply/steps/ (gitignored) to compare what was shown with what was read.
    Switched off with autoapply.capture_steps: false."""
    if not bool(settings.autoapply.get("capture_steps", True)):
        return
    import json as _json

    try:
        folder = STEPS / f"{datetime.now():%Y%m%d}-{re.sub(r'[^a-z0-9-]+', '-', job_id.lower())}"
        folder.mkdir(parents=True, exist_ok=True)
        moment = button if button == "arrived" else f"before-{button}"
        stem = folder / f"{datetime.now():%H%M%S}-{step:02d}-{re.sub(r'[^a-z0-9]+', '-', moment.lower()).strip('-')[:36]}"
        modal = page.locator(MODAL).first
        try:
            modal.screenshot(path=str(stem) + ".png", timeout=5000)
        except Exception:  # noqa: BLE001
            page.screenshot(path=str(stem) + ".png")
        text = page.evaluate("""() => [...document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog]')]
            .map(d => d.innerText || '').join('\\n-----\\n')""")
        (stem.with_suffix(".txt")).write_text(text or "")
        fields = page.evaluate("() => window.__jabFieldsNow ? window.__jabFieldsNow() : []")
        (stem.with_suffix(".json")).write_text(_json.dumps({"url": page.url, "button": button, "step": step,
                                                            "fields": fields}, indent=1, ensure_ascii=False))
    except Exception:  # noqa: BLE001 - a missed capture never stops an application
        pass


def _signature(modal) -> str:
    """What the step shows: if pressing Next leaves it unchanged, LinkedIn refused it."""
    try:
        return modal.evaluate("(m) => (m.innerText || '').replace(/\\s+/g, ' ').slice(0, 2000)")
    except Exception:  # noqa: BLE001
        return ""


def easy_apply(page, job_id: str, job_url: str, *, dry_run: bool, log, job: dict | None = None) -> Outcome:
    RESUME_SEEN.pop(job_id, None)
    _MINE.pop(job_id, None)
    out = _easy_apply(page, job_id, job_url, dry_run=dry_run, log=log, job=job)
    out.resume = RESUME_SEEN.pop(job_id, "")
    if out.status == "applied":
        # What the employer got, read back from LinkedIn's copy: the only exact check once sent.
        out.resume = sent_resume(page, job_id, job_url) or out.resume
    _MINE.pop(job_id, None)
    if not out.posted:
        out.posted = _POSTED.get(job_id, "")
    return out


_POSTED: dict[str, str] = {}


def _easy_apply(page, job_id: str, job_url: str, *, dry_run: bool, log, job: dict | None = None) -> Outcome:
    """Open the job and apply with Easy Apply. Never guesses; discards on doubt."""
    page.goto(job_url, wait_until="domcontentloaded", timeout=60000)
    _pause(2.0, 4.0)
    if limit_reached(page):
        return Outcome("rate_limited", "LinkedIn says the Easy Apply limit is reached")
    try:
        top = page.evaluate("() => (document.body.innerText || '').slice(0, 5000)")
        m = re.search(r"(Reposted )?\b\d+\s+(second|minute|hour|day|week|month|year)s?\s+ago", top, re.I)
        _POSTED[job_id] = m.group(0) if m else ""
    except Exception:  # noqa: BLE001
        pass
    state = page_state(page)
    if (lost := _strayed(page, job_url)) is not None:
        return lost
    if state == "applied":
        return Outcome("already_applied")
    if state != "easy":
        return Outcome(state if state in ("login", "closed") else "not_easy_apply",
                       "apply happens on the company site" if state == "external" else "")
    on_job(page, job_id)
    button = _easy_button(page)
    if button is None:
        return Outcome("not_easy_apply", "no Easy Apply button")
    button.click()
    # Either the application opens, or a "Job search safety reminder" comes first.
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        _through_interstitials(page)
        m = _modal(page)
        if m is not None and m.query_selector("button") and _primary(m)[0] is not None:
            break
        time.sleep(0.4)
    _pause(0.6, 1.2)
    _pause()
    _inject(page, job_id)
    filename = settings.resume_filename
    retypes, retyped = 0, False
    fixes: list[dict] = []  # refused answers put right (src/autoapply/refused.py)
    pictured: list[str] = []  # a screenshot per unknown question, in __jabFallbacks order
    for step in range(25):
        if (lost := _strayed(page, job_url)) is not None:
            return lost
        _through_interstitials(page)  # the safety reminder can come up at any step
        modal = _modal(page)
        if modal is None:
            shot = record_failure(page, job_id, "closed", "the Easy Apply dialog closed unexpectedly", job_url=job_url)
            return Outcome("error", "the Easy Apply dialog closed unexpectedly", shot)
        if not retyped:
            capture_step(page, job_id, step, "arrived")  # as LinkedIn showed it, before the bot touches it
        if _resume_step(modal):
            # Nothing to answer here: upload the tailored resume straight away.
            if not upload_tailored(page, modal, job_id, filename):
                return _fail(page, job_id, "resume", "skipped", "could not upload and select the tailored resume", job_url=job_url)
        else:
            _remove_unknown_jobs(page, job_id, log)
            before = page.evaluate("() => window.__jabPasses || 0")
            _wait_filled(page, before if step else -1)  # moves on as soon as the step is filled; 8 s at most
            # Questions met on this step with no saved answer: picture each while it's on screen.
            fbs = page.evaluate("() => window.__jabFallbacks || []")
            for fb in fbs[len(pictured):]:
                pictured.append(_question_shot(page, job_id, fb.get("question") or ""))
        _pause(0.2, 0.5)
        if limit_reached(page):
            shot = record_failure(page, job_id, "limit", "LinkedIn says the Easy Apply limit is reached", job_url=job_url)
            _discard(page)
            return Outcome("rate_limited", "LinkedIn says the Easy Apply limit is reached", shot)
        problems = _problems(modal)
        if problems and all(p.startswith("LinkedIn:") for p in problems):
            if retyped:
                # LinkedIn's old "Invalid input" stays until Next is pressed: press it again.
                problems = []
            elif retypes < 8 and page.evaluate("() => window.__jabNextForm ? window.__jabNextForm() : 0"):
                # LinkedIn rejected an answer's form ("15 days" where it wants 15): the next
                # equivalent form is typed in, and Next is pressed again.
                retypes += 1
                retyped = True
                log.info("autoapply_retyped", job_id=job_id, step=step, problems=problems[:3])
                time.sleep(0.6)
                continue
            else:
                if _dateless_left(modal):
                    # Its empty dates are what LinkedIn wants: nothing to ask the operator ("From"
                    # held 17 jobs, 2026-12-16 to 26). The job is tried again.
                    return _fail(page, job_id, "dateless", "error", "a profile entry without dates or degree couldn't be deleted", problems, job_url)
                stuck = page.evaluate("() => window.__jabStuck ? window.__jabStuck() : []")
                if stuck and _put_right(page, stuck, fixes, {**(job or {}), "job_id": job_id}):
                    retyped = True
                    time.sleep(0.6)
                    continue
                if stuck:
                    # Every form we have was rejected: ask the operator (the job waits).
                    for st in stuck:
                        st["shot"] = _question_shot(page, job_id, st["question"])
                    shot = record_failure(page, job_id, "rejected", "LinkedIn rejected every form of an answer",
                                          [f"{s['question']} (tried {', '.join(s['tried'])}; LinkedIn: {s['said']})"
                                           for s in stuck], job_url)
                    _discard(page)
                    return Outcome("waiting", "LinkedIn rejected every form of an answer", shot,
                                   [s["question"] for s in stuck], asks=[
                                       {"question": s["question"], "answer": None, "type": "text", "options": [],
                                        "note": f"LinkedIn said “{s['said']}” to: {', '.join(s['tried'])}",
                                        "tried": s["tried"], "said": s["said"], "max_chars": s.get("max_chars") or 0,
                                        "shot": s.get("shot", "")}
                                       for s in stuck])
        if problems and ask_unknown():
            # A question it must not guess (#290) holds this step: the job waits now and the questions
            # met so far go to the operator; any on later steps are asked once these are answered.
            fallbacks = page.evaluate("() => window.__jabFallbacks || []")
            if any(d.get("answer") is None for d in fallbacks):
                shot = _shot(page, job_id, "waiting")
                _discard(page)
                for d, pic in zip(fallbacks, pictured):
                    d["shot"] = pic
                return Outcome("waiting", f"{len(fallbacks)} question(s) need your answer on Telegram", shot,
                               [d["question"] for d in fallbacks],
                               [f"{d['question'][:90]} → {d['answer'] if d['answer'] is not None else '(no guess)'}"
                                for d in fallbacks], asks=fallbacks)
        if problems:
            return _fail(page, job_id, "unanswered", "skipped", refused.why(problems), problems, job_url)
        btn, label = _primary(modal)
        if btn is None:
            return _fail(page, job_id, "stuck", "error", "no Next / Review / Submit button found", job_url=job_url)
        if re.match(r"submit application", label, re.I):
            fallbacks = page.evaluate("() => window.__jabFallbacks || []")
            defaults = [f"{d['question'][:90]} → {d['answer'] if d['answer'] is not None else '(no guess)'}" for d in fallbacks]
            if fallbacks and ask_unknown():
                # Questions with no saved answer: not sent with guesses. The job waits, unapplied,
                # and the questions go to the operator on Telegram (src/autoapply/questions.py).
                shot = _shot(page, job_id, "waiting")
                _discard(page)
                for d, pic in zip(fallbacks, pictured):
                    d["shot"] = pic
                return Outcome("waiting", f"{len(fallbacks)} question(s) need your answer on Telegram",
                               shot, [d["question"] for d in fallbacks], defaults, asks=fallbacks)
            if fixes:  # the steps with these boxes were passed: the site took them
                refused.accepted(fixes, job or {})
                fixes = []
            review, review_text = record_review(page, job_id)
            if dry_run:
                shot = _shot(page, job_id, "ready-to-submit")
                _discard(page)
                return Outcome("dry_run", "filled; stopped before Submit", shot, defaults=defaults,
                               review=review, review_text=review_text)
            capture_step(page, job_id, step, label)
            if (lost := _strayed(page, job_url)) is not None:
                return lost
            btn.click()
            for _ in range(30):
                time.sleep(0.5)
                if submitted(page) and not other_job(page, job_url):
                    shot = _shot(page, job_id, "sent")
                    # Close LinkedIn's "application sent" box. It may vanish on its own while
                    # we click: the application is already sent, so nothing here may fail it.
                    for sel in ("button[aria-label='Dismiss']", "button:has-text('Done')"):
                        try:
                            b = page.query_selector(sel)
                            if b and b.is_visible():
                                b.click(timeout=3000)
                                break
                        except Exception:  # noqa: BLE001
                            pass
                    return Outcome("applied", "Easy Apply submitted", shot, defaults=defaults,
                                   review=review, review_text=review_text)
            shot = record_failure(page, job_id, "no-confirm", "pressed Submit but saw no confirmation", job_url=job_url)
            return Outcome("error", "pressed Submit but saw no confirmation", shot)
        log.info("autoapply_step", job_id=job_id, step=step, button=label)
        capture_step(page, job_id, step, label)
        seen = _signature(modal)
        retyped = False
        btn.click()
        # On to the next step as soon as it shows (3 s at most), not after a fixed pause.
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            time.sleep(0.15)
            m = _modal(page)
            if m is None or _signature(m) != seen:
                break
        _pause(0.2, 0.5)
        # Next refused (an error LinkedIn shows in a way we don't read yet): the step is unchanged.
        if step and _modal(page) is not None and _signature(_modal(page)) == seen:
            time.sleep(1.0)
            m = _modal(page)
            if m is not None and _signature(m) == seen and _problems(m):
                retyped = False
                continue  # LinkedIn flagged an answer: the top of the loop retypes it or asks
            if m is not None and _signature(m) == seen:
                return _fail(page, job_id, "next-refused", "error",
                             f"LinkedIn did not move past this step after {label}", _problems(m), job_url)
    return _fail(page, job_id, "too-many-steps", "error", "more than 15 steps", job_url=job_url)
