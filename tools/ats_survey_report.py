"""The ATS form survey's report (#290): docs/ats_field_patterns.md and data/ats_survey/patterns.json.

    python -m tools.ats_survey report

Per ATS:
  1. field kinds, from the ATS's own form schema (ground truth);
  2. the questions that repeat, with their kind and usual options;
  3. how each kind is drawn on the live page (tag, type, role, classes, wrapper; for a
     dropdown, how it opens and how its options are drawn);
  4. the userscript test: for each field of the live forms, did it see the field, get its
     kind, and read its options? Every miss is listed.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from tools.ats_survey import ATSES, DOC, OUT, _qnorm

#: The userscript's kinds, in the survey's vocabulary.
_US_KIND = {"text": "text", "email": "text", "tel": "text", "url": "text", "number": "text", "date": "text",
            "textarea": "textarea", "select": "select", "combobox": "select", "prompt": "select",
            "multiselect": "multiselect", "radio": "select", "checkbox_group": "multiselect", "checkbox": "checkbox",
            "file": "file", "buttons": "select", "ariachecks": "multiselect"}
#: Ground-truth kinds folded the same way (a yes/no question is a choice).
_GT_KIND = {"text": "text", "email": "text", "phone": "text", "url": "text", "number": "text", "date": "text",
            "location": "text", "textarea": "textarea", "select": "select", "boolean": "select",
            "multiselect": "multiselect", "checkbox": "checkbox", "file": "file"}


def _load(ats: str, part: str) -> list[dict]:
    d = OUT / ats / part
    return [json.loads(p.read_text()) for p in sorted(d.glob("*.json"))] if d.exists() else []


def _same(a: str, b: str) -> bool:
    a, b = _qnorm(a), _qnorm(b)
    if not a or not b:
        return False
    if a == b or (len(a) > 12 and a in b) or (len(b) > 12 and b in a):
        return True
    wa, wb = set(a.split()), set(b.split())
    return len(wa & wb) / max(1, len(wa | wb)) >= 0.7


def _dom_sig(f: dict) -> str:
    s = f["tag"] + (f"[type={f['type']}]" if f.get("type") else "") + (f"[role={f['role']}]" if f.get("role") else "")
    if f.get("classes"):
        s += "." + ".".join(f["classes"][:2])
    return s


def _ground_kind_of_dom(f: dict) -> str:
    """For a site with no schema (SmartRecruiters): the kind the DOM itself says."""
    t, tag, role = f.get("type", ""), f["tag"], f.get("role", "")
    if tag == "textarea":
        return "textarea"
    if tag == "select" or role in ("combobox", "listbox") or f.get("aria", {}).get("aria-haspopup"):
        return "select"
    if t == "radio" or role == "radio":
        return "select"
    if t == "checkbox" or role == "checkbox":
        return "checkbox"
    if t == "file":
        return "file"
    return "text"


#: The recogniser's kinds (tools/ats_fields.js), folded like the ground truth.
_RULE_KIND = {**_GT_KIND, "typeahead": "typeahead"}


def _score(t: dict, seen: list[dict], kinds: dict, test: Counter, misses: list, job: str) -> None:
    gk = _GT_KIND.get(t["kind"], t["kind"])
    test["fields"] += 1
    us = sorted((u for u in seen if _same(u["question"], t["question"])),
                key=lambda u: (_qnorm(u["question"]) != _qnorm(t["question"]), abs(len(u["question"]) - len(t["question"]))))
    if not us:
        test["not_seen"] += 1
        misses.append({"why": "not seen", "job": job, "question": t["question"][:110], "truth": t["kind"], "userscript": "(not seen)"})
        return
    u = us[0]
    uk = kinds.get(u["kind"], u["kind"])
    loc = uk == "typeahead" and (t["kind"] == "location" or re.search(r"location|city|where.*(live|based)|school|university", t["question"], re.I))
    if uk == gk or loc or (gk == "select" and uk in ("select", "multiselect")) or (gk == "checkbox" and uk == "multiselect") \
            or (gk == "multiselect" and uk == "checkbox" and len(t.get("options") or []) <= 1):
        test["kind_ok"] += 1
    else:
        misses.append({"why": "wrong kind", "job": job, "question": t["question"][:110], "truth": t["kind"], "userscript": u["kind"]})
    opts = t.get("options") or []
    if gk in ("select", "multiselect") and (len(opts) > 1 or t["kind"] == "boolean"):
        test["with_options"] += 1
        if u.get("options"):
            test["options_read"] += 1
        else:
            misses.append({"why": "no options", "job": job, "question": t["question"][:110], "truth": t["kind"], "userscript": u["kind"]})


def _analyse(ats: str) -> dict:
    api, dom = _load(ats, "api"), _load(ats, "dom")
    res: dict = {"ats": ats, "forms_api": len(api), "forms_dom": len(dom)}
    # 1. kinds (ground truth)
    kinds, raws = Counter(), defaultdict(Counter)
    for form in api:
        for f in form["fields"]:
            kinds[f["kind"]] += 1
            raws[f["kind"]][f["raw"]] += 1
    res["kinds"] = dict(kinds.most_common())
    res["raw_types"] = {k: dict(v.most_common()) for k, v in raws.items()}
    # 2. repeating questions
    qs: dict[str, dict] = {}
    source = api if api else [{"job": d["job"], "fields": [
        {"question": f["label"], "kind": _ground_kind_of_dom(f), "options": (f.get("options") or (f.get("opened") or {}).get("options") or []),
         "required": bool(f.get("required"))} for f in d["fields"] if f.get("shown") and f["label"]]} for d in dom]
    for form in source:
        seen_here = set()
        for f in form["fields"]:
            key = _qnorm(f["question"])
            if not key or key in seen_here:
                continue
            seen_here.add(key)
            q = qs.setdefault(key, {"question": f["question"].strip(), "forms": 0, "kinds": Counter(), "options": Counter(),
                                    "required": 0, "companies": set()})
            q["forms"] += 1
            q["kinds"][f["kind"]] += 1
            if f.get("options"):
                q["options"][" | ".join(f["options"][:8]) + (" | …" if len(f["options"]) > 8 else "")] += 1
            q["required"] += bool(f.get("required"))
            q["companies"].add(form["job"].get("company", ""))
    n_forms = max(1, len(source))
    rep = [q for q in qs.values() if q["forms"] >= max(2, round(n_forms * 0.05))]
    rep.sort(key=lambda q: -q["forms"])
    res["repeating"] = [{"question": q["question"], "forms": q["forms"], "share": round(q["forms"] / n_forms, 2),
                         "kinds": dict(q["kinds"]), "options": q["options"].most_common(1)[0][0] if q["options"] else "",
                         "required_share": round(q["required"] / q["forms"], 2), "companies": len(q["companies"])}
                        for q in rep]
    res["forms_counted"] = n_forms
    # 3. how each kind is drawn, and 4. the userscript test
    draw: dict[str, Counter] = defaultdict(Counter)
    wrap: dict[str, Counter] = defaultdict(Counter)
    opening: dict[str, Counter] = defaultdict(Counter)
    test, misses = Counter(), []
    rtest, rmisses = Counter(), []
    by_job = {f["job"]["job_id"]: f for f in api}
    for d in dom:
        gt = by_job.get(d["job"]["job_id"])
        shown = [f for f in d["fields"] if f.get("shown") and f["label"]]
        truth = gt["fields"] if gt else [{"question": f["label"], "kind": _ground_kind_of_dom(f),
                                          "options": f.get("options") or (f.get("opened") or {}).get("options") or []}
                                         for f in shown]
        for t in truth:
            if t["kind"] in ("hidden", "file", "educationhistory"):
                continue  # files go by their own path (never through the scan)
            match = [f for f in shown if _same(f["label"], t["question"])]
            if gt and not match and not any(_same(f["label"], t["question"]) for f in d["fields"]):
                test["not_on_page"] += 1  # e.g. Workable's education entries, drawn only after "Add"
                continue
            for f in match[:1]:
                draw[t["kind"]][_dom_sig(f)] += 1
                wrap[t["kind"]][" < ".join(w for w in f["wrappers"][:2] if w)] += 1
                if f.get("opened"):
                    o = f["opened"]
                    opening[t["kind"]][f"{o.get('how')} -> {o.get('option') or '-'} in {o.get('listbox') or o.get('list') or '-'}"] += 1
            _score(t, d.get("userscript") or [], _US_KIND, test, misses, d["job"]["job_id"])
            if "rules" in d:
                _score(t, d["rules"], _RULE_KIND, rtest, rmisses, d["job"]["job_id"])
    res["draw"] = {k: dict(v.most_common(4)) for k, v in draw.items()}
    res["wrappers"] = {k: dict(v.most_common(3)) for k, v in wrap.items()}
    res["opening"] = {k: dict(v.most_common(3)) for k, v in opening.items()}
    res["test"] = dict(test)
    res["misses"] = misses
    res["rules_test"] = dict(rtest)
    res["rules_misses"] = rmisses
    return res


def _test_md(title: str, t: dict, misses: list[dict]) -> list[str]:
    if not t.get("fields"):
        return []
    pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "–"  # noqa: E731
    lines = [f"**{title}**, against the ground truth", "",
             f"- Fields: {t['fields']}; seen: {pct(t['fields'] - t.get('not_seen', 0), t['fields'])}; "
             f"kind right: {pct(t.get('kind_ok', 0), t['fields'])}; options read, of the fields that have them: "
             f"{pct(t.get('options_read', 0), t.get('with_options', 0))} ({t.get('options_read', 0)}/{t.get('with_options', 0)})", ""]
    if misses:
        agg = Counter((m["why"], m["truth"], m["userscript"]) for m in misses)
        lines += ["| Miss | Truth | Saw | Times | Example |", "|---|---|---|---|---|"]
        for (why, truth, us), n in agg.most_common(12):
            ex = next(m for m in misses if (m["why"], m["truth"], m["userscript"]) == (why, truth, us))
            lines.append(f"| {why} | {truth} | {us} | {n} | {ex['question'][:80].replace('|', '/')} |")
        lines.append("")
    return lines


def _md(r: dict) -> str:
    t = r["test"]
    pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "–"  # noqa: E731
    lines = [f"## {r['ats'].title()}", "",
             f"Forms read: {r['forms_api']} from the ATS's own form schema, {r['forms_dom']} on the live page.", ""]
    if r["kinds"]:
        lines += ["**Field kinds (ground truth)**", "", "| Kind | Fields | The ATS calls it |", "|---|---|---|"]
        for k, n in r["kinds"].items():
            lines.append(f"| {k} | {n} | {', '.join(f'`{x}`' for x in r['raw_types'].get(k, {}))} |")
        lines.append("")
    lines += [f"**Questions that repeat** (in at least 5% of {r['forms_counted']} forms)", "",
              "| Question | Forms | Kind | Usual options | Required |", "|---|---|---|---|---|"]
    for q in r["repeating"][:60]:
        kinds = ", ".join(f"{k} {v}" if len(q["kinds"]) > 1 else k for k, v in q["kinds"].items())
        opts = q["options"].replace("|", "/")[:120]
        lines.append(f"| {q['question'][:100].replace('|', '/')} | {q['forms']} ({q['share']:.0%}) | {kinds} | {opts} | {q['required_share']:.0%} |")
    lines.append("")
    if r["draw"]:
        lines += ["**How each kind is drawn** (live page: element, then its two wrappers)", "",
                  "| Kind | Element | Wrappers | Dropdown: how it opens → option element in list |", "|---|---|---|---|"]
        for k, sigs in r["draw"].items():
            el = "<br>".join(f"`{s}` ×{n}" for s, n in sigs.items())
            wr = "<br>".join(f"`{s}`" for s in r["wrappers"].get(k, {}))
            op = "<br>".join(f"`{s}` ×{n}" for s, n in r["opening"].get(k, {}).items())
            lines.append(f"| {k} | {el} | {wr} | {op} |")
        lines.append("")
    lines += _test_md("Userscript test (its scan today)", r["test"], r["misses"])
    lines += _test_md("Recogniser test (tools/ats_fields.js)", r.get("rules_test") or {}, r.get("rules_misses") or [])
    return "\n".join(lines)


def report() -> None:
    results = [_analyse(a) for a in ATSES]
    (OUT / "patterns.json").write_text(json.dumps(results, indent=1, ensure_ascii=False, default=list))
    head = ["# ATS application forms: fields, kinds and patterns (#290)", "",
            "Made by `python -m tools.ats_survey report` from a survey of real application forms",
            "(`tools/ats_survey.py`). Ground truth is each ATS's own form schema (Greenhouse, Ashby and",
            "Workable APIs; Lever's server-drawn page); SmartRecruiters has none, so its live page is used.",
            "Raw data: `data/ats_survey/` (not in git).", "",
            "| ATS | Forms (schema) | Forms (live) | Userscript today: seen / kind right / options read | Recogniser: seen / kind right / options read |",
            "|---|---|---|---|---|"]
    for r in results:
        t = r["test"]
        f = t.get("fields") or 0
        pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "–"  # noqa: E731
        g = r.get("rules_test") or {}
        rf = g.get("fields") or 0
        head.append(f"| {r['ats'].title()} | {r['forms_api']} | {r['forms_dom']} | {pct(f - t.get('not_seen', 0), f)} / "
                    f"{pct(t.get('kind_ok', 0), f)} / {pct(t.get('options_read', 0), t.get('with_options', 0))} | "
                    f"{pct(rf - g.get('not_seen', 0), rf)} / {pct(g.get('kind_ok', 0), rf)} / {pct(g.get('options_read', 0), g.get('with_options', 0))} |")
    intro = (Path(__file__).parent / "ats_patterns_intro.md").read_text()
    DOC.write_text("\n".join(head) + "\n\n" + intro + "\n## Survey data, per ATS\n\n" + "\n\n".join(_md(r) for r in results) + "\n")
    print(f"wrote {DOC} and {OUT / 'patterns.json'}")
