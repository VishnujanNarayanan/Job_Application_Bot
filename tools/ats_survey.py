"""Survey of ATS application forms (#290): every field, what kind it is, how it is drawn.

    python -m tools.ats_survey pick   --ats greenhouse --n 60      # recent jobs, one per company first
    python -m tools.ats_survey api    --ats greenhouse             # the ATS's own form schema (ground truth)
    python -m tools.ats_survey dom    --ats greenhouse --n 15      # the live form: DOM pattern of each field,
                                                                   # and what the userscript recognises
    python -m tools.ats_survey report                              # docs/ats_field_patterns.md

Ground truth per ATS:
  greenhouse       boards-api.greenhouse.io/v1/boards/<board>/jobs/<id>?questions=true
  ashby            jobs.ashbyhq.com/api/non-user-graphql (jobPosting.applicationForm)
  workable         apply.workable.com/api/v1/jobs/<shortcode>/form
  lever            the apply page itself (server-rendered HTML)
  smartrecruiters  the live form only (no public form schema)

``dom`` opens each form in its own debug Edge (never a live bot's), reads every control's
DOM signature (tag, type, role, aria, stable classes, wrapper classes; for a dropdown, how
its options are drawn once opened), then injects the userscript with an endpoint that
answers nothing: it only scans, fills nothing, uploads nothing. Its view of each field
(kind, options) is kept beside the ground truth, so the report shows what it gets wrong.

Output: data/ats_survey/<ats>/{jobs.json, api/<job>.json, dom/<job>.json} (gitignored).
Nothing is ever submitted; no form is typed into.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "ats_survey"
DOC = ROOT / "docs" / "ats_field_patterns.md"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"}
ATSES = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters")


# --------------------------------------------------------------------------- jobs

def pick(ats: str, n: int) -> list[dict]:
    """Recent jobs on ``ats``: one per company first (forms differ by company), then more."""
    from sqlalchemy import select

    from src.atsapply import sites
    from src.state.db import session_scope
    from src.state.models import AllJobs

    with session_scope() as s:
        rows = s.execute(select(AllJobs.job_id, AllJobs.company, AllJobs.role, AllJobs.job_url, AllJobs.job_url_direct)
                         .where(AllJobs.site == f"ats:{ats}").order_by(AllJobs.scraped_at.desc()).limit(3000)).all()
    seen, first, rest = set(), [], []
    for r in rows:
        job = {"job_id": r.job_id, "company": r.company, "role": r.role, "url": r.job_url,
               "apply_url": sites.apply_url(f"ats:{ats}", r.job_id, r.job_url, r.job_url_direct)}
        (rest if r.company in seen else first).append(job)
        seen.add(r.company)
    jobs = (first + rest)[:n]
    d = OUT / ats
    d.mkdir(parents=True, exist_ok=True)
    (d / "jobs.json").write_text(json.dumps(jobs, indent=1))
    return jobs


def jobs_of(ats: str) -> list[dict]:
    return json.loads((OUT / ats / "jobs.json").read_text())


# --------------------------------------------------------------------------- ground truth

def _norm_kind(ats: str, raw: str, options: list[str]) -> str:
    """The ATS's own field type, in one vocabulary: text, textarea, number, email, phone, url,
    date, file, select (one of a list), multiselect, boolean (yes/no), checkbox, location."""
    r = raw.lower()
    table = {
        "greenhouse": {"input_text": "text", "textarea": "textarea", "input_file": "file", "input_hidden": "hidden",
                       "multi_value_single_select": "select", "multi_value_multi_select": "multiselect"},
        "ashby": {"string": "text", "longtext": "textarea", "email": "email", "phone": "phone", "file": "file",
                  "boolean": "boolean", "valueselect": "select", "multivalueselect": "multiselect", "date": "date",
                  "number": "number", "location": "location", "socialink": "url", "sociallink": "url", "score": "select"},
        "workable": {"text": "text", "paragraph": "textarea", "email": "email", "phone": "phone", "file": "file",
                     "boolean": "boolean", "dropdown": "select", "multiple": "multiselect", "date": "date",
                     "numeric": "number", "number": "number", "url": "url", "group": "group", "short_text": "text",
                     "long_text": "textarea", "free_text": "textarea", "multiple_choice": "select", "yes_no": "boolean",
                     "checkbox": "checkbox"},
    }.get(ats, {})
    kind = table.get(r, r)
    if kind == "select" and len(options) == 2 and {o.strip().lower() for o in options} == {"yes", "no"}:
        return "boolean"
    return kind


def api_greenhouse(job: dict) -> list[dict]:
    import requests

    board, gid = job["job_id"][len("greenhouse-"):].rsplit("-", 1)
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{gid}?questions=true", headers=UA, timeout=30)
    if r.status_code != 200:
        return [{"error": r.status_code}]
    d = r.json()
    out = []
    blocks = [("question", q) for q in d.get("questions") or []] + \
             [("location", q) for q in d.get("location_questions") or []] + \
             [("compliance", q) for c in d.get("compliance") or [] for q in c.get("questions") or []] + \
             [("demographic", q) for q in (d.get("demographic_questions") or {}).get("questions") or []]
    for section, q in blocks:
        fields = q.get("fields") or []
        if section == "demographic":  # its own shape: one answer type and options
            opts = [o.get("label", "") for o in q.get("answer_options") or []]
            out.append({"question": q.get("label", ""), "raw": q.get("type", ""), "kind": "select" if "single" in q.get("type", "") else "multiselect",
                        "options": opts, "required": bool(q.get("required")), "section": section, "name": str(q.get("id", ""))})
            continue
        for f in fields:
            if f.get("type") == "textarea" and any(x.get("type") == "input_file" for x in fields):
                continue  # "or paste your resume": the file field's alternative, not a question
            opts = [v.get("label", "") for v in f.get("values") or []]
            out.append({"question": q.get("label", ""), "raw": f.get("type", ""), "kind": _norm_kind("greenhouse", f.get("type", ""), opts),
                        "options": opts, "required": bool(q.get("required")), "section": section, "name": f.get("name", "")})
    return out


_ASHBY_Q = ("query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { jobPosting("
            "organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) { id title "
            "applicationForm { sections { title fieldEntries { ... on FormFieldEntry { id field isRequired isHidden } } } } } }")


def api_ashby(job: dict) -> list[dict]:
    import requests

    m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", job.get("url") or job.get("apply_url") or "")
    if not m:
        return [{"error": "no board/id in url"}]
    body = {"operationName": "ApiJobPosting", "variables": {"organizationHostedJobsPageName": m.group(1), "jobPostingId": m.group(2)},
            "query": _ASHBY_Q}
    r = requests.post("https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting", json=body, headers=UA, timeout=30)
    post = ((r.json().get("data") or {}).get("jobPosting") or {}) if r.ok else {}
    if not post:
        return [{"error": r.status_code if not r.ok else "closed"}]
    out = []
    for sec in (post.get("applicationForm") or {}).get("sections") or []:
        for fe in sec.get("fieldEntries") or []:
            f = fe.get("field") or {}
            if fe.get("isHidden"):
                continue
            opts = [v.get("label", "") for v in f.get("selectableValues") or []]
            out.append({"question": f.get("title", ""), "raw": f.get("type", ""), "kind": _norm_kind("ashby", f.get("type", ""), opts),
                        "options": opts, "required": bool(fe.get("isRequired")), "section": sec.get("title") or "", "name": f.get("path", "")})
    return out


def api_workable(job: dict) -> list[dict]:
    import requests

    code = job["job_id"].rsplit("-", 1)[1]
    r = requests.get(f"https://apply.workable.com/api/v1/jobs/{code}/form", headers=UA, timeout=30)
    if r.status_code != 200:
        return [{"error": r.status_code}]
    out = []

    def walk(fields: list[dict], section: str) -> None:
        for f in fields:
            if f.get("fields"):  # a group (education, experience): its own fields
                walk(f["fields"], f.get("label") or f.get("id") or section)
                continue
            opts = [str(c.get("value") or c.get("body") or c.get("label") or "") for c in f.get("options") or f.get("choices") or []]
            raw = f.get("type", "")
            kind = _norm_kind("workable", raw, opts)
            if raw == "multiple":  # "singleOption": one of a list (radio), else any number (checkboxes)
                raw, kind = ("multiple/single", "select") if f.get("singleOption") else ("multiple/many", "multiselect")
            out.append({"question": f.get("label") or f.get("body") or f.get("id", ""), "raw": raw,
                        "kind": kind, "options": opts,
                        "required": bool(f.get("required")), "section": section, "name": f.get("id", "")})

    for sec in r.json():
        walk(sec.get("fields") or [], sec.get("name") or sec.get("title") or "")
    return out


def api_lever(job: dict) -> list[dict]:
    """Lever's apply page is drawn on the server: the HTML is the ground truth."""
    import requests
    from bs4 import BeautifulSoup

    r = requests.get(job["apply_url"], headers=UA, timeout=30)
    if r.status_code != 200:
        return [{"error": r.status_code}]
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for li in soup.select("li.application-question, .application-additional, .eeo-survey .application-question"):
        lab = li.select_one(".application-label, .text, label")
        q = " ".join((lab.get_text(" ") if lab else "").split()).replace("✱", "").strip()
        sel, radios, boxes = li.select("select"), li.select("input[type=radio]"), li.select("input[type=checkbox]")
        files, areas = li.select("input[type=file]"), li.select("textarea")
        texts = [i for i in li.select("input") if (i.get("type") or "text") in ("text", "email", "tel", "url", "number")]
        if sel:
            opts = [o.get_text(strip=True) for o in sel[0].select("option") if o.get("value")]
            kind, raw = ("select", "select")
        elif radios:
            opts = [(rd.get("value") or "") for rd in radios]
            kind, raw = ("boolean" if {o.lower() for o in opts} == {"yes", "no"} else "select"), "radio"
        elif boxes:
            opts = [(b.get("value") or "") for b in boxes]
            kind, raw = ("checkbox" if len(boxes) == 1 else "multiselect"), "checkbox"
        elif files:
            opts, kind, raw = [], "file", "file"
        elif areas:
            opts, kind, raw = [], "textarea", "textarea"
        elif texts:
            t = texts[0]
            opts, raw = [], (t.get("type") or "text")
            kind = "location" if "location" in (t.get("class") or []) or t.get("name") == "location" else \
                {"email": "email", "tel": "phone", "url": "url", "number": "number"}.get(raw, "text")
        else:
            continue
        req = bool(li.select_one(".required")) or any(x.has_attr("required") for x in li.select("input, select, textarea"))
        if not q:
            continue
        out.append({"question": q, "raw": raw, "kind": kind, "options": opts, "required": req,
                    "section": "custom" if "cards[" in str(li) else "standard", "name": (sel or radios or boxes or files or areas or texts)[0].get("name", "")})
    return out


API = {"greenhouse": api_greenhouse, "ashby": api_ashby, "workable": api_workable, "lever": api_lever}


def run_api(ats: str) -> None:
    fn = API.get(ats)
    if fn is None:
        print(f"{ats}: no form schema; use `dom`")
        return
    d = OUT / ats / "api"
    d.mkdir(parents=True, exist_ok=True)
    ok = 0
    for job in jobs_of(ats):
        p = d / f"{job['job_id']}.json"
        if p.exists():
            ok += 1
            continue
        try:
            fields = fn(job)
        except Exception as exc:  # noqa: BLE001 - one job must not stop the survey
            fields = [{"error": str(exc)[:200]}]
        if fields and "error" not in fields[0]:
            p.write_text(json.dumps({"job": job, "fields": fields}, indent=1, ensure_ascii=False))
            ok += 1
        time.sleep(0.7)  # polite: under 2 requests a second
    print(f"{ats}: {ok} forms read")


# --------------------------------------------------------------------------- live DOM

_DOM_JS = r"""async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const shown = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  // Classes that say what a thing is ("select__control", "application-question"), not the
  // hashed ones a build makes up ("css-1a0ro4n", "sc-bdVaJa", "_abc12").
  const stable = (e) => [...(e.classList || [])].filter((c) => !/\d/.test(c) && !/^(css|sc|jsx|_)-?/.test(c) && c.length < 40).slice(0, 4);
  const sig = (e) => e ? (e.tagName.toLowerCase() + (stable(e).length ? '.' + stable(e).join('.') : '')
      + (e.getAttribute('role') ? `[role=${e.getAttribute('role')}]` : '')) : '';
  const deep = (root, out = []) => {  // every element, open shadow roots included
    for (const e of root.querySelectorAll('*')) { out.push(e); if (e.shadowRoot) deep(e.shadowRoot, out); }
    return out;
  };
  const all = deep(document);
  const labelOf = (e) => {
    const t = (x) => (x && (x.innerText || x.textContent) || '').replace(/\s+/g, ' ').trim();
    if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l && t(l)) return t(l); }
    const by = e.getAttribute('aria-labelledby');
    if (by) { const s = by.split(/\s+/).map((i) => t(document.getElementById(i))).join(' ').trim(); if (s) return s; }
    if (e.getAttribute('aria-label')) return e.getAttribute('aria-label');
    const lab = e.closest('label'); if (lab && t(lab)) return t(lab);
    const fs = e.closest('fieldset'); if (fs && fs.querySelector('legend')) return t(fs.querySelector('legend'));
    let p = e.parentElement;
    for (let i = 0; p && i < 5; i++, p = p.parentElement) {
      const l = p.querySelector('label, legend, [class*=label i], [class*=question i] > :first-child');
      if (l && !l.contains(e) && t(l)) return t(l).slice(0, 300);
    }
    return e.getAttribute('placeholder') || e.name || '';
  };
  const ctrls = all.filter((e) => e.matches && e.matches(
    'input, select, textarea, button[aria-haspopup], [role=combobox], [role=listbox], [role=radio], [role=checkbox], [role=switch], [contenteditable=true]'))
    .filter((e) => !(e.tagName === 'INPUT' && ['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(e.type)));
  const out = [];
  for (const e of ctrls) {
    const w1 = e.parentElement, w2 = w1 && w1.parentElement, w3 = w2 && w2.parentElement;
    const f = {
      label: labelOf(e).slice(0, 300), tag: e.tagName.toLowerCase(), type: e.getAttribute('type') || '',
      role: e.getAttribute('role') || '', name: (e.getAttribute('name') || '').replace(/\d{3,}/g, '#'),
      id: (e.id || '').replace(/\d{3,}/g, '#').replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/g, '<uuid>'),
      classes: stable(e), wrappers: [w1, w2, w3].map(sig), shown: shown(e),
      required: e.required || e.getAttribute('aria-required') === 'true',
      aria: Object.fromEntries(['aria-haspopup', 'aria-autocomplete', 'aria-expanded', 'aria-controls', 'aria-hidden', 'aria-invalid', 'inputmode', 'readonly', 'tabindex', 'accept', 'multiple', 'maxlength', 'pattern', 'placeholder']
        .filter((a) => e.hasAttribute(a)).map((a) => [a, (e.getAttribute(a) || '').replace(/\d{3,}/g, '#').slice(0, 60)])),
      shadow: e.getRootNode() !== document,
    };
    if (e.tagName === 'SELECT') f.options = [...e.options].map((o) => o.text.trim()).slice(0, 40);
    if (e.type === 'radio' || e.type === 'checkbox') {
      const l = e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`);
      f.choice = ((l && l.innerText) || (e.closest('label') && e.closest('label').innerText) || e.value || '').trim().slice(0, 120);
      f.group = e.name || '';
    }
    out.push({ el: e, f });
  }
  // Dropdowns drawn by script: open each the way a person's click does (the whole pointer
  // and mouse sequence: a lone keydown or mousedown leaves react-select shut), read the
  // options that appear (shown ones only: a phone widget keeps 244 hidden ones), close it.
  const press = (x) => { for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
    x.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, button: 0 })); };
  const visibleOpts = () => deep(document).filter((o) => o.matches && o.matches('[role=option], [role=menuitem], .select2-results__option, li.dropdown-location') && shown(o));
  for (const { el, f } of out) {
    const pop = el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup');
    if (!pop || !f.shown) continue;
    const before = new Set(visibleOpts());
    try {
      press(el);
      let opts = [];
      for (let i = 0; i < 10 && !opts.length; i++) { await sleep(120); opts = visibleOpts().filter((o) => !before.has(o)); }
      f.opened = { how: opts.length ? 'press' : 'nothing', count: opts.length,
        option: opts[0] ? sig(opts[0]) : '', list: opts[0] ? sig(opts[0].parentElement) : '',
        listbox: opts[0] && opts[0].closest('[role=listbox]') ? sig(opts[0].closest('[role=listbox]')) : '',
        options: opts.map((o) => (o.innerText || o.textContent || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, 40) };
    } catch (err) {
      f.opened = { how: 'error ' + err.message };
    } finally {
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }));
      el.blur && el.blur();
      await sleep(120);
    }
  }
  return out.map((x) => x.f);
}"""

_FAKE_MATCH = json.dumps({"decisions": [], "job": {"found": False}, "new_questions": 0})


def _fake_forward(req: dict) -> dict:
    """The userscript's requests, answered with nothing: it scans, and fills nothing."""
    if "/autofill/match" in (req.get("url") or ""):
        return {"status": 200, "text": _FAKE_MATCH, "b64": None, "type": "application/json"}
    return {"status": 404, "text": "", "b64": None, "type": "text/plain"}


def _debug_edge() -> None:
    from src.autoapply import edge
    from src.config import Section, settings

    c = settings.atsapply
    edge.use(Section({**c._data, "edge_profile": f"{c.edge_profile}-survey", "cdp_port": 9253, "cdp_relay_port": 9254,
                      "offscreen": True, "start_minimized": True}), "about:blank")


def run_dom(ats: str, n: int) -> None:
    import math

    from src.atsapply import sites
    from src.atsapply.apply import SCRIPT, VIEWPORT, _COOKIES_JS, _open_form
    from src.autoapply import edge
    from src.autoapply.linkedin import GM_SHIM
    from src.config import settings

    _debug_edge()
    site = sites.SITES[ats]
    d = OUT / ats / "dom"
    d.mkdir(parents=True, exist_ok=True)
    jobs = [j for j in jobs_of(ats) if not (d / f"{j['job_id']}.json").exists()]
    have = len(list(d.glob("*.json")))
    script = SCRIPT.read_text(encoding="utf-8").replace("__JAB_ENDPOINT__", "http://localhost:8000").replace("__JAB_HOST__", "localhost")
    with edge.attached() as ctx:
        page = edge.new_tab(ctx)
        page.on("dialog", lambda dl: dl.dismiss())
        try:
            page.expose_function("__jabRequest", _fake_forward)
        except Exception:  # noqa: BLE001
            pass
        for job in jobs:
            if have >= n:
                break
            try:
                page.set_viewport_size(VIEWPORT)
                state = _open_form(page, site, job["apply_url"])
                if state in ("closed", "login", "none"):
                    print(f"  {job['job_id']}: {state}")
                    continue
                try:
                    page.evaluate(_COOKIES_JS)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(1.5)
                fields = page.evaluate(_DOM_JS)
                # The userscript's view: scan only (its endpoint answers nothing, no files).
                page.evaluate("(a) => { window.__jabAutoApply = a; window.__jabPasses = 0; }",
                              {"jobId": job["job_id"], "scope": None, "overwrite": False, "noFiles": True, "neverSkip": False,
                               "years": math.ceil(float(settings.operator.get("years_experience") or 1))})
                page.evaluate(GM_SHIM)
                page.evaluate(script)
                for _ in range(40):
                    if page.evaluate("() => (window.__jabPasses || 0) >= 1 && !window.__jabBusy"):
                        break
                    time.sleep(0.5)
                seen = page.evaluate("() => window.__jabFieldsNow ? window.__jabFieldsNow() : []")
                (d / f"{job['job_id']}.json").write_text(json.dumps({"job": job, "url": page.url, "fields": fields, "userscript": seen},
                                                                    indent=1, ensure_ascii=False))
                have += 1
                print(f"  {job['job_id']}: {len(fields)} controls, userscript saw {len(seen)}")
            except Exception as exc:  # noqa: BLE001 - one form must not stop the survey
                print(f"  {job['job_id']}: error {str(exc)[:160]}")
            finally:
                try:
                    page.goto("about:blank")
                except Exception:  # noqa: BLE001
                    pass
    print(f"{ats}: {have} forms surveyed")


def run_rules(ats: str) -> None:
    """Run tools/ats_fields.js (the per-ATS recogniser) on each surveyed form; kept as "rules"."""
    from src.atsapply import sites
    from src.atsapply.apply import _COOKIES_JS, _open_form
    from src.autoapply import edge

    js = (ROOT / "tools" / "ats_fields.js").read_text()
    js = js[js.index("async (ats)"):]
    _debug_edge()
    with edge.attached() as ctx:
        page = edge.new_tab(ctx)
        page.set_viewport_size({"width": 1280, "height": 900})
        for p in sorted((OUT / ats / "dom").glob("*.json")):
            d = json.loads(p.read_text())
            try:
                if _open_form(page, sites.SITES[ats], d["job"]["apply_url"]) != "form":
                    print(f"  {d['job']['job_id']}: no form now")
                    continue
                try:
                    page.evaluate(_COOKIES_JS)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(1.2)
                d["rules"] = page.evaluate(f"({js})({json.dumps(ats)})")
                p.write_text(json.dumps(d, indent=1, ensure_ascii=False))
                print(f"  {d['job']['job_id']}: {len(d['rules'])} questions")
            except Exception as exc:  # noqa: BLE001
                print(f"  {d['job']['job_id']}: error {str(exc)[:160]}")
        page.goto("about:blank")


# --------------------------------------------------------------------------- report

def _qnorm(q: str) -> str:
    q = re.sub(r"[*✱]", " ", q.lower())
    q = re.sub(r"\(.*?\)", " ", q)
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", q).split())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m tools.ats_survey")
    ap.add_argument("cmd", choices=["pick", "api", "dom", "rules", "report"])
    ap.add_argument("--ats", choices=ATSES)
    ap.add_argument("--n", type=int, default=60)
    a = ap.parse_args()
    if a.cmd == "pick":
        print(f"{a.ats}: {len(pick(a.ats, a.n))} jobs")
    elif a.cmd == "api":
        run_api(a.ats)
    elif a.cmd == "dom":
        run_dom(a.ats, a.n)
    elif a.cmd == "rules":
        run_rules(a.ats)
    else:
        from tools.ats_survey_report import report

        report()
    sys.exit(0)
