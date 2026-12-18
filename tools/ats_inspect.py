"""Walk a job application step by step and record every page, never pressing Submit.

The operator's inspector-first rule (2026-12-16): before building a bot for a new form, an
automatic inspection records each step: a screenshot, the raw HTML, and every field (its real
component, label, whether it is required, its value, and a dropdown's real options, opened and
read). Built for Workday (#343); works on any multi-step form.

    python -m tools.ats_inspect URL --profile workday --port 9245 [--fill JOB_ID] [--steps 10]

--fill runs the Job Bot userscript on each step (as the apply bot does, dry: nothing is sent)
so the form can move on; without it the walk stops at the first step that wants answers.
Output: data/atsapply/inspect/<time>-<host>/<n>-<step>.{png,html,json} and summary.json.
The walk stops at the page with Submit; Submit is never clicked.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
OUT_ROOT = ROOT / "data" / "atsapply" / "inspect"

SUBMIT = re.compile(r"^\s*(submit( application)?|send application|apply now)\s*$", re.I)
NEXT = re.compile(r"^\s*(save and continue|next|continue|save & continue)\s*$", re.I)

#: Every control on the page, shadow roots included: what it is, its label, required, value.
FIELDS_JS = r"""() => {
  const roots=[document]; for (let i=0;i<roots.length;i++) for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  const all = roots.flatMap(r => [...r.querySelectorAll('input, select, textarea, button[aria-haspopup], [role=combobox], [role=listbox], [role=radiogroup], [role=checkbox], [contenteditable=true]')]);
  const shown = e => !!(e.offsetWidth || e.offsetHeight || (e.type === 'file'));
  const byId = id => roots.map(r => r.getElementById ? r.getElementById(id) : null).find(Boolean);
  const labelOf = e => {
    const ids = (e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    const t = ids.map(i => (byId(i) || {}).innerText || '').join(' ').trim();
    if (t) return t;
    if (e.id) { const l = roots.flatMap(r => [...r.querySelectorAll('label')]).find(l => l.htmlFor === e.id); if (l) return l.innerText.trim(); }
    const fs = e.closest('fieldset'); const lg = fs && fs.querySelector('legend');
    if (lg && (e.type === 'radio' || e.type === 'checkbox')) return lg.innerText.trim() + ' :: ' + ((e.closest('label') || e.parentElement).innerText || '').trim();
    const wrap = e.closest('[data-automation-id^=formField], [data-automation-id$=FormField], .css-1dbjc4n, div');
    return (e.getAttribute('aria-label') || (wrap && wrap.querySelector('label') ? wrap.querySelector('label').innerText : '') || e.name || e.placeholder || '').trim();
  };
  // Only the form: never the header's language or account menus (opening the language menu to
  // read its "options" switched Workday to Dutch, 2026-12-18).
  const page = e => !e.closest('header, [data-automation-id=header], [data-automation-id=utilityButtonBar], [data-automation-id=navigationContainer], [data-automation-id=footerContainer], [data-automation-id=legalNotice]')
    && !/^(utilityMenuButton|hammyMenuIcon|accountSettingsButton|settingsButton)$/.test(e.getAttribute('data-automation-id') || '');
  return all.filter(shown).filter(page).filter(e => !(e.tagName === 'UL' && e.closest('[data-automation-id=multiSelectContainer]'))).map((e, i) => {
    const auto = e.getAttribute('data-automation-id') || (e.closest('[data-automation-id]') || {getAttribute: () => ''}).getAttribute('data-automation-id') || '';
    const label = labelOf(e).replace(/\s+/g, ' ').slice(0, 200);
    return {i, tag: e.tagName, type: e.type || e.getAttribute('role') || '', automation_id: auto, id: e.id || '', name: e.name || '',
            label, required: !!(e.required || e.getAttribute('aria-required') === 'true' || /\*\s*$/.test(label)),
            value: e.type === 'checkbox' || e.type === 'radio' ? !!e.checked
                 : e.closest('[data-automation-id=multiSelectContainer]')   // Workday's picker: its chips, not the search box
                   ? [...e.closest('[data-automation-id=multiSelectContainer]').querySelectorAll('[data-automation-id=selectedItem]')].map(x => x.innerText.trim()).join('; ')
                 : String(e.value || e.innerText || '').trim().slice(0, 120),
            haspopup: e.getAttribute('aria-haspopup') || '', options: e.tagName === 'SELECT' ? [...e.options].map(o => o.text.trim()).slice(0, 60) : []};
  });
}"""

BUTTONS_JS = r"""() => [...document.querySelectorAll('button, a[role=button], input[type=submit]')]
  .filter(b => b.offsetWidth).map(b => ({text: (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().slice(0, 60),
     automation_id: b.getAttribute('data-automation-id') || ''}))"""

ERRORS_JS = r"""() => [...document.querySelectorAll('[data-automation-id=errorMessage], [data-automation-id*=error i], [role=alert], [aria-invalid=true]')]
  .filter(e => e.offsetWidth).map(e => (e.innerText || e.getAttribute('aria-label') || e.getAttribute('data-automation-id') || '').trim().slice(0, 200)).filter(Boolean)"""

STEP_JS = r"""() => { const a = document.querySelector('[data-automation-id=progressBarActiveStep]');
  const h = document.querySelector('h2, h1');
  return ((a && a.innerText) || (h && h.innerText) || document.title || '').replace(/\s+/g, ' ').trim().slice(0, 80); }"""


def _options(page, fields: list[dict]) -> None:
    """Open each dropdown that hides its options (a button with a list, a combobox) and read them."""
    for f in fields:
        if f["tag"] == "SELECT" or not (f["haspopup"] in ("listbox", "true") or f["type"] == "combobox"):
            continue
        try:
            el = page.evaluate_handle(
                "i => { const roots=[document]; for (let k=0;k<roots.length;k++) for (const e of roots[k].querySelectorAll('*')) if (e.shadowRoot) roots.push(e.shadowRoot);"
                " return roots.flatMap(r => [...r.querySelectorAll('input, select, textarea, button[aria-haspopup], [role=combobox], [role=listbox], [role=radiogroup], [role=checkbox], [contenteditable=true]')])"
                ".filter(e => !!(e.offsetWidth || e.offsetHeight || e.type === 'file'))"
                ".filter(e => !e.closest('header, [data-automation-id=header], [data-automation-id=utilityButtonBar], [data-automation-id=navigationContainer], [data-automation-id=footerContainer], [data-automation-id=legalNotice]')"
                " && !/^(utilityMenuButton|hammyMenuIcon|accountSettingsButton|settingsButton)$/.test(e.getAttribute('data-automation-id') || ''))[i]; }", f["i"]).as_element()
            if el is None:
                continue
            el.click(timeout=3000)
            time.sleep(1.0)
            f["options"] = page.evaluate(
                "() => [...document.querySelectorAll('[role=option], [data-automation-id=promptOption], [data-automation-id=menuItem]')]"
                ".filter(o => o.offsetWidth).map(o => (o.innerText || '').trim()).filter(Boolean).slice(0, 80)")
            page.keyboard.press("Escape")
            time.sleep(0.4)
        except Exception as exc:  # noqa: BLE001 - recorded, the walk goes on
            f["options_error"] = str(exc)[:120]


def _snap(page, out: Path, n: int, note: str = "") -> dict:
    step = page.evaluate(STEP_JS) or f"step{n}"
    slug = re.sub(r"[^a-z0-9]+", "-", step.lower()).strip("-")[:40] or "step"
    base = out / f"{n:02d}-{slug}"
    try:
        page.screenshot(path=str(base.with_suffix(".png")), full_page=True, timeout=15000)
    except Exception:  # noqa: BLE001 - a minimised window: the viewport at least
        try:
            page.screenshot(path=str(base.with_suffix(".png")), timeout=8000)
        except Exception:  # noqa: BLE001
            pass
    base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
    fields = page.evaluate(FIELDS_JS)
    _options(page, fields)
    info = {"n": n, "step": step, "url": page.url, "note": note, "fields": fields,
            "buttons": page.evaluate(BUTTONS_JS), "errors": page.evaluate(ERRORS_JS)}
    base.with_suffix(".json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"[{n}] {step}: {len(fields)} fields, {sum(f['required'] for f in fields)} required, "
          f"errors={len(info['errors'])}  -> {base.name}", flush=True)
    return info


def _button(page, pattern: re.Pattern):
    for loc in (page.locator("[data-automation-id=pageFooterNextButton]"),
                page.get_by_role("button", name=pattern)):
        try:
            if loc.count() and loc.first.is_visible():
                return loc.first
        except Exception:  # noqa: BLE001
            continue
    return None


def google_sign_in(page, context, log=print) -> bool:
    """Workday's "Sign in with Google": the operator's account, chosen in Google's window (the
    Edge profile is signed in to Google once by the operator). True once back on the form."""
    btn = page.locator("[data-automation-id=GoogleSignInButton]")
    if not btn.count():
        return False
    try:
        with context.expect_page(timeout=10000) as popup_info:
            btn.first.click()
        pop = popup_info.value
    except Exception:  # noqa: BLE001 - Google opened in the same tab
        pop = page
    pop.wait_for_load_state("domcontentloaded")
    log("google sign-in at", pop.url[:90])
    time.sleep(2)
    for sel in ("[data-identifier]", "div[role=link][data-email]", "li div[data-authuser]"):
        if pop.locator(sel).count():
            pop.locator(sel).first.click()
            break
    for _ in range(20):  # a "Continue" consent page, once per company
        if pop.is_closed() or (pop is page and "myworkdayjobs" in page.url):
            break
        cont = pop.get_by_role("button", name=re.compile(r"^(continue|allow|confirm)$", re.I))
        if cont.count():
            cont.first.click()
        time.sleep(1)
    log("google sign-in: popup", "closed" if pop.is_closed() else f"still open at {pop.url[:80]}")
    time.sleep(4)
    return not page.locator("[data-automation-id=GoogleSignInButton]").count()


def english(url: str) -> str:
    """Workday follows the browser's language (an Edge set to Dutch got nl-NL): ask for en-US."""
    m = re.match(r"(https://[^/]+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?(.*)", url)
    return f"{m.group(1)}/en-US/{m.group(2)}" if m else url


def settle(page, selector: str = "", timeout_s: float = 25) -> None:
    """Wait for the page to finish drawing: the selector if given, then no loading spinner."""
    if selector:
        try:
            page.wait_for_selector(selector, timeout=timeout_s * 1000)
        except Exception:  # noqa: BLE001 - recorded by the snapshot that follows
            pass
    for _ in range(int(timeout_s * 2)):
        if not page.locator("[data-automation-id=loadingSpinner], [role=progressbar][aria-busy=true]").count():
            break
        time.sleep(0.5)
    time.sleep(1.5)


def compare(opened: dict, filled: dict) -> list[dict]:
    """Field by field: the value as opened, after the fill, and whether a required one is still empty."""
    before = {(f["automation_id"], f["id"], f["label"]): f for f in opened["fields"]}
    rows = []
    for f in filled["fields"]:
        if f["tag"] == "BUTTON" and not f["haspopup"]:
            continue
        b = before.get((f["automation_id"], f["id"], f["label"]), {})
        empty = f["value"] in ("", False, "Select One", "select one")
        rows.append({"label": f["label"], "kind": f"{f['tag']}/{f['type']}", "automation_id": f["automation_id"],
                     "required": f["required"], "before": b.get("value"), "after": f["value"],
                     "status": ("MISSING" if f["required"] and empty else "filled" if not empty and b.get("value") != f["value"]
                                else "already" if not empty else "empty")})
    return rows


def walk(page, context, url: str, out: Path, *, fill_job: str | None, max_steps: int) -> list[dict]:
    page.set_extra_http_headers({"Accept-Language": "en-US,en;q=0.9"})
    if url == "here":  # go on from the step the tab is on now
        return walk_steps(page, out, [], fill_job=fill_job, max_steps=max_steps)
    page.goto(english(url), wait_until="domcontentloaded", timeout=60000)
    settle(page, "[data-automation-id=adventureButton], [data-automation-id=progressBar]")
    if "/en-US/" not in page.url:  # still another language: Workday's own language menu
        print("language:", page.url.split("/")[3], "-> switching to English in Workday's menu")
        page.locator("[data-automation-id=utilityMenuButton]").first.click()
        time.sleep(1)
        page.locator("[role=menuitem], [role=option], [data-automation-id*=menuItem]").filter(
            has_text=re.compile(r"^English( \(United States\))?$")).first.click()
        page.wait_for_load_state("domcontentloaded")
        settle(page, "[data-automation-id=adventureButton]")
    print("page:", page.url)
    cookies = page.locator("[data-automation-id=legalNoticeAcceptButton]")
    if cookies.count():
        cookies.first.click()
        time.sleep(1)
    steps = []
    apply = page.locator("[data-automation-id=adventureButton]")
    if apply.count():
        steps.append(_snap(page, out, len(steps), "job page"))
        apply.first.click()
        settle(page, "[data-automation-id=applyManually]", 10)
        manual = page.locator("[data-automation-id=applyManually]")
        steps.append(_snap(page, out, len(steps), "apply options"))
        if manual.count():
            manual.first.click()
            settle(page, "[data-automation-id=GoogleSignInButton], [data-automation-id=SignInWithEmailButton], "
                         "[data-automation-id=pageFooterNextButton]")
    if page.locator("[data-automation-id=GoogleSignInButton]").count():
        steps.append(_snap(page, out, len(steps), "sign in"))
        google_sign_in(page, context)
        settle(page, "[data-automation-id=pageFooterNextButton]", 40)
    return walk_steps(page, out, steps, fill_job=fill_job, max_steps=max_steps)


def walk_steps(page, out: Path, steps: list, *, fill_job: str | None, max_steps: int) -> list[dict]:
    for _ in range(max_steps):
        opened = _snap(page, out, len(steps), "as opened (nothing touched)")
        steps.append(opened)
        if any(SUBMIT.match(b["text"]) for b in opened["buttons"]):
            print("Submit is on this page: the walk ends here (never clicked).")
            break
        if fill_job:
            from src.atsapply.apply import _inject, wait_filled

            try:
                page.expose_function("__jabRequest", __import__("src.atsapply.apply", fromlist=["_forward_ats"])._forward_ats)
            except Exception:  # noqa: BLE001 - already exposed
                pass
            # Once per page load: Workday changes steps without loading a page, so the script
            # injected on step 1 is still running on step 5. A second copy keeps its own memory
            # of what it sent and uploaded the resume again (3 copies on Accenture, 2026-12-18).
            if not page.evaluate("() => !!window.__jabInspectInjected"):
                _inject(page, fill_job)
                page.evaluate("() => { window.__jabInspectInjected = true; }")
            wait_filled(page, limit_s=40)
            info = _snap(page, out, len(steps), "after the bot's fill")
            info["compare"] = compare(opened, info)
            (out / f"{info['n']:02d}-compare.json").write_text(json.dumps(info["compare"], indent=1, ensure_ascii=False))
            for r in info["compare"]:
                print(f"     {r['status']:8} {'*' if r['required'] else ' '} {r['kind']:22} {r['label'][:60]!r} -> {str(r['after'])[:40]!r}")
            steps.append(info)
            missing = [r for r in info["compare"] if r["status"] == "MISSING"]
            if missing:
                print(f"{len(missing)} required fields not filled: the walk stops here to look at them.")
                break
        nxt = _button(page, NEXT)
        if nxt is None:
            print("no Next button: the walk ends here.")
            break
        before = page.evaluate(STEP_JS)
        nxt.click()
        time.sleep(2)
        settle(page, "[data-automation-id=pageFooterNextButton]")
        if page.evaluate(STEP_JS) == before:
            errs = page.evaluate(ERRORS_JS)
            steps.append(_snap(page, out, len(steps), "did not move on: " + "; ".join(errs)[:300]))
            print("the step did not move on:", errs[:5])
            break
    return steps


def main(argv: list[str] | None = None) -> int:
    from src.atsapply import run as R
    from src.autoapply import edge
    from src.config import Section

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url")
    ap.add_argument("--profile", default="inspect", help="AtsProfile-<profile> Edge profile")
    ap.add_argument("--port", type=int, default=9261, help="its DevTools port (the relay is port+1)")
    ap.add_argument("--fill", metavar="JOB_ID", help="fill each step with the userscript (dry), for this job's answers and resume")
    ap.add_argument("--steps", type=int, default=12)
    args = ap.parse_args(argv)
    c = R.cfg()
    edge.use(Section({**c._data, "edge_profile": f"{c.edge_profile}-{args.profile}", "cdp_port": args.port,
                      "cdp_relay_port": args.port + 1}), "about:blank")
    out = OUT_ROOT / f"{datetime.now():%Y%m%d-%H%M%S}-{urlparse(args.url).hostname or 'here'}"
    out.mkdir(parents=True, exist_ok=True)
    with edge.attached() as context:
        page = edge.new_tab(context) if args.url != "here" else context.pages[0]
        page.set_viewport_size({"width": 1280, "height": 1000})
        steps = walk(page, context, args.url, out, fill_job=args.fill, max_steps=args.steps)
    (out / "summary.json").write_text(json.dumps(
        [{"n": s["n"], "step": s["step"], "note": s["note"], "url": s["url"],
          "required": [f["label"] for f in s["fields"] if f["required"]], "errors": s["errors"]} for s in steps],
        indent=1, ensure_ascii=False), encoding="utf-8")
    print("saved:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
