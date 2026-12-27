"""python -m tests.exam.run [--filler module:function] [--variants plain,slow,small] [--only text] [--jobs 4] [--faults] [--out file]

--filler takes a function fill(page, answers, know) -> {"filled": [questions], "stopped": bool, "why": reason}. A real filler must not use know."""
from __future__ import annotations
import argparse, collections, importlib, json, sys, time
from functools import partial
from multiprocessing import Pool
from . import cases as C


#: The pages on which each fault has to show; the others say nothing about it.
SHOWS = {"swap": "date: typed", "month": "date: ", "day": "date: ", "cut": "text: several lines", "line": "text: several lines", "all": "several", "one": "several", "keeptick": "to take away", "untick": "consent already", "yes": "choice: radio", "link": "choice: consent", "append": "text: wrong", "leave": "wrong answer", "goon": "stop: ", "invent": "stop: no true", "near": "stop: the answer", "mute": "stop: ", "reason": "stop: ", "nocaptcha": "stop: CAPTCHA", "page1": "three steps", "nodone": "Done", "extra": "question appears", "nopick": "list: s", "next": "list: s", "first": "list: s", "contains": "list: s", "twice": "several answers", "onejob": "entries", "samejob": "entries", "nosave": "each is saved", "early": "depends", "nogate": "sign-in: ", "nocode": "wrong at first", "retry": "sign-in", "hammer": "Next is refused"}
COMMON = ("list: groups", "text: email", "choice: radio, legend", "date: native", "native: list", "page: four")


def work(a):
    jobs, spec = a
    from playwright.sync_api import sync_playwright
    from .stage import launch, sit
    m, fn = spec.split(":"); fill = getattr(importlib.import_module(m), fn); out = []
    with sync_playwright() as p:
        b = launch(p)
        for case, variant, fault in jobs:
            if not b.is_connected(): b = launch(p)
            try: r = sit(b, case, partial(fill, fault=fault) if fault else fill, variant)
            except Exception as x: r = {"name": case["name"], "group": case["group"], "variant": variant, "result": "fail", "what": f"stage broke: {str(x)[:120]}", "sec": 0}
            out.append({**r, "fault": fault})
        b.close()
    return out


def run(jobs, spec, n):
    with Pool(n) as p: return [r for part in p.imap_unordered(work, [(jobs[i::n * 4], spec) for i in range(n * 4) if jobs[i::n * 4]]) for r in part]


if __name__ == "__main__":
    q = argparse.ArgumentParser(); q.add_argument("--filler", default="tests.exam.reference:reference"); q.add_argument("--variants", default="plain"); q.add_argument("--only", default=""); q.add_argument("--jobs", type=int, default=4); q.add_argument("--faults", action="store_true"); q.add_argument("--out"); o = q.parse_args()
    all_, t = [c for c in C.all_cases() if o.only in c["name"]], time.time()
    if o.faults:
        from .reference import FAULTS
        few = [c for c in all_ if not c["name"].startswith("mix")]
        R = run([(c, "plain", f) for f in FAULTS.values() for c in few if (SHOWS[f] in c["name"] if f in SHOWS else c["name"].startswith(COMMON))], o.filler, o.jobs); missed = []
        for name, f in FAULTS.items():
            bad = [r for r in R if r["fault"] == f and r["result"] == "fail"]
            print(f"{'caught' if bad else 'MISSED':7} {len(bad):3} pages  {name:55} {bad[0]['what'][:90] if bad else ''}"); missed += [] if bad else [name]
        print(f"{len(FAULTS) - len(missed)} of {len(FAULTS)} broken fillers caught, {time.time() - t:.0f} s"); bad = missed
    else:
        R = run([(c, v, None) for v in o.variants.split(",") for c in all_], o.filler, o.jobs); bad = [r for r in R if r["result"] == "fail"]
        for r in sorted(bad, key=lambda r: r["name"])[:60]: print("FAIL", r["variant"], r["group"], r["name"], "|", r["what"][:200])
        for g in ("fill", "stop", "halt"):
            v = [r for r in R if r["group"] == g]; print(g, f"{sum(r['result'] == 'pass' for r in v)} of {len(v)} pass", dict(collections.Counter(r["what"] for r in v if r["result"] == "pass")))
        print(f"{len(R) - len(bad)} of {len(R)} pass, {time.time() - t:.0f} s")
    if o.out: json.dump(R, open(o.out, "w"), indent=0)
    sys.exit(bool(bad))
