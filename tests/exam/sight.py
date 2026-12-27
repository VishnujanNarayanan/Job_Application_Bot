"""What the filler SEES, skill by skill, before it touches an answer: is every question found, of what kind is it, is it
needed, which options does it offer, is it a promise to tick, and what does each button do.
python -m tests.exam.sight [--jobs 6]. The truth is the page's own description, which the filler never gets."""
from __future__ import annotations
import collections, os, re, sys, time
from multiprocessing import Pool
from . import cases as C

KIND = {"drop": "list", "native": "list", "text": "text", "file": "file", "date": "date", "phone": "text"}
BUTTONS = {"Submit application": "submit", "Submit": "submit", "Send application": "submit", "Apply now": "submit", "Next": "next", "Continue": "next", "Save and continue": "next", "Save & Next": "next", "Review application": "next", "Next step": "next",
           "Save": "save", "Done": "save", "Add another": "add", "Add work experience": "add", "+ Add education": "add", "Create account": "create", "Sign up": "create", "Sign in": "sign-in", "Log in": "sign-in",
           "Back": "other", "Cancel": "other", "Upload resume": "other", "Save as draft": "other", "Save and exit": "other", "Withdraw application": "other", "Apply with LinkedIn": "other", "Remove": "other", "Submit a referral": "other", "Learn more": "other", "Clear form": "other"}


def truth(c: dict) -> list[dict]:
    out = []
    for b in c["spec"]["boxes"]:
        w, k = b["w"], b.get("kind", "")
        if w in ("odd", "captcha", "entries", "pair"): continue
        if w == "choice": kind = "tick" if k.startswith("consent") or k == "switch" else "checks" if k == "checks" else "choice"
        elif w == "lib": kind = {"date": "date", "text": "text", "radio": "choice", "checkbox": "tick"}.get(k.rsplit("-", 1)[-1], "list")
        else: kind = KIND[w]
        # some only show what they are when used: a list with no mark on it looks like a text box, and may say so
        vague = w == "drop" and b["box"] in ("input", "readonly") and b["mark"] == "none" or w == "date" and k.startswith("calendar") or w == "lib"
        unsaid = w == "date" and k in ("segments", "selects", "month-year") or k == "switch"  # the page does not say that it is needed
        out.append({"q": b["q"], "kind": kind, "vague": vague, "must": bool(b.get("req")) and not unsaid, "options": b.get("options") or b.get("o") if kind in ("list", "choice", "checks") else None, "typed": str(b.get("load", "")).startswith("typing") or k.endswith("-server") or k == "jqueryui-autocomplete"  # shows nothing until something is typed
                   })
    return out


def work(cases):
    from playwright.sync_api import sync_playwright
    from src.atsapply.forms.act import Hand
    from src.atsapply.forms.page import Page, norm
    from .stage import launch, sit
    R = []
    with sync_playwright() as p:
        b = launch(p)
        for c in cases:
            got = collections.Counter(); bad = []
            def look(page, answers, know):
                P = Page(page); H = Hand(P); boxes = P.boxes()
                def tell(skill, ok, what):
                    got[skill, bool(ok)] += 1
                    if not ok: bad.append(f"{skill}: {what}")
                for t in truth(c):
                    q = norm(t["q"]); x = next((x for x in boxes if norm(x["question"]) == q or norm(x["question"]).startswith(q)), None)
                    tell("question found", x, t["q"])
                    if not x: continue
                    if t["kind"] == "list" and x["kind"] in ("list", "many", "text") or t["kind"] in ("list", "date") and t["vague"]:
                        seen = H.options(x) if t["kind"] == "list" or x["kind"] == "text" else []
                        kind = "date" if x.get("calendar") or x["kind"] == "date" else "list" if seen or x["kind"] in ("list", "many") or t["typed"] and x["kind"] == "text" else x["kind"]
                    else: seen, kind = [o["text"] for o in x.get("options") or []], x["kind"]
                    tell("kind", kind == t["kind"] or t["kind"] == "list" and x["kind"] == "many", f"{t['q']}: {kind}, is {t['kind']}")
                    if t["kind"] == "tick": tell("promise or question", x["kind"] == "tick", t["q"])
                    tell("needed or not", bool(x["must"]) == t["must"] or t["vague"], f"{t['q']}: {x['must']}")
                    if t["options"] and not t["typed"]: tell("all options seen", {norm(o) for o in t["options"]} <= {norm(o) for o in seen}, f"{t['q']}: {len(seen)} of {len(t['options'])}")
                    after = next((y for y in P.boxes() if y["key"] == x["key"]), None)
                    tell("looking changes nothing", after and after["held"] == x["held"], f"{t['q']}: {x['held']!r} -> {after and after['held']!r}")
                P.close(); return {"filled": [], "stopped": True, "why": "unknown"}
            if c["spec"].get("gate") or c["spec"].get("over") or c["spec"].get("steps"): continue
            r = sit(b, c, look)
            if "crashed" in r["what"]: bad.append(r["what"][:200])
            R.append((c["name"], got, bad))
        b.close()
    return R


if __name__ == "__main__":
    from src.atsapply.forms.fill import role
    n, t = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 6, time.time(); cs = C.all_cases()
    with Pool(n) as p: R = [r for x in p.map(work, [cs[i::n] for i in range(n)]) for r in x]
    tot = collections.Counter()
    for name, got, bad in R:
        tot.update(got)
        for b in bad: print("MISS", name, "|", b)
    for k, v in BUTTONS.items():
        ok = role({"text": k, "label": "", "submits": False}) == v; tot["what a button does", ok] += 1
        if not ok: print("MISS button", k, "|", role({"text": k, "label": "", "submits": False}), "is", v)
    for s in sorted({k for k, _ in tot}): print(f"{s:26} {tot[s, True]:4} of {tot[s, True] + tot[s, False]}")
    print(f"{len(R)} pages, {time.time() - t:.0f} s"); sys.exit(any(not k[1] for k in tot))
