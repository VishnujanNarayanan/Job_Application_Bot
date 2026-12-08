"""One real HTML block per (ATS, field kind): data/ats_survey/<ats>/samples.json (#290 survey).

    python -m tools.ats_survey_samples --ats ashby --forms 4
"""

from __future__ import annotations

import argparse
import json
import re
import time

from tools.ats_survey import OUT, _debug_edge

#: The block that holds one question: its title and its control(s).
BLOCK = {
    "greenhouse": ".field-wrapper, .select__container, .checkbox__wrapper, fieldset, .input-wrapper",
    "lever": "li.application-question, .application-additional, .eeo-survey li",
    "ashby": ".ashby-application-form-field-entry",
    "workable": "[data-ui], fieldset, div",
    "smartrecruiters": "spl-internal-form-field, oc-question, .c-spl-form-field, fieldset",
}

_JS = r"""(sel) => {
  const deep = (root, out = []) => { for (const e of root.querySelectorAll('*')) { out.push(e); if (e.shadowRoot) deep(e.shadowRoot, out); } return out; };
  const ctrls = deep(document).filter((e) => e.matches && e.matches('input:not([type=hidden]):not([type=submit]), select, textarea, [role=combobox], [role=radio], [role=checkbox], button[aria-pressed], button[aria-haspopup]'));
  const seen = new Set(), out = [];
  for (const c of ctrls) {
    let b = c.closest(sel);
    // the smallest block holding a title and this control
    let n = c.parentElement;
    for (let i = 0; n && i < 7; i++, n = n.parentElement) {
      if (n.querySelector('label, legend, [class*=label i], [class*=title i], [class*=question i]') && (n.innerText || '').trim().length > 1) { b = b && b.contains(n) ? n : (b || n); break; }
    }
    if (!b || seen.has(b)) continue;
    seen.add(b);
    const kind = c.tagName.toLowerCase() + ':' + (c.getAttribute('type') || '') + ':' + (c.getAttribute('role') || '') + (c.getAttribute('aria-pressed') !== null ? ':pressed' : '');
    out.push({ kind, html: b.outerHTML });
  }
  return out;
}"""


def _tidy(h: str) -> str:
    h = re.sub(r"<svg.*?</svg>", "<svg/>", h, flags=re.S)
    h = re.sub(r'\s(style|d|viewBox|xmlns|fill|stroke[\w-]*|data-reactid|srcset|src)="[^"]*"', "", h)
    h = re.sub(r"<option[^>]*>[^<]*</option>(\s*<option[^>]*>[^<]*</option>){3,}", lambda m: m.group(0)[:400] + "…", h)
    return re.sub(r"\s+", " ", h)[:2500]


def main(ats: str, forms: int) -> None:
    from src.atsapply import sites
    from src.atsapply.apply import _COOKIES_JS, _open_form
    from src.autoapply import edge

    done = [json.loads(p.read_text())["job"] for p in sorted((OUT / ats / "dom").glob("*.json"))][:forms]
    samples: dict[str, list[str]] = {}
    _debug_edge()
    with edge.attached() as ctx:
        page = edge.new_tab(ctx)
        page.set_viewport_size({"width": 1280, "height": 900})
        for job in done:
            try:
                if _open_form(page, sites.SITES[ats], job["apply_url"]) != "form":
                    continue
                try:
                    page.evaluate(_COOKIES_JS)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(1.2)
                for s in page.evaluate(_JS, BLOCK[ats]):
                    lst = samples.setdefault(s["kind"], [])
                    if len(lst) < 2:
                        lst.append(_tidy(s["html"]))
            except Exception as exc:  # noqa: BLE001
                print(f"  {job['job_id']}: {str(exc)[:120]}")
        page.goto("about:blank")
    (OUT / ats / "samples.json").write_text(json.dumps(samples, indent=1, ensure_ascii=False))
    print(f"{ats}: {len(samples)} kinds sampled")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ats", required=True)
    ap.add_argument("--forms", type=int, default=4)
    a = ap.parse_args()
    main(a.ats, a.forms)
