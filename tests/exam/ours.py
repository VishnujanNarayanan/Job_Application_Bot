"""The filler of src/atsapply/forms before the exam. It gets the answers by question, and nothing else of the page's making."""
from __future__ import annotations
import re
import sys
from src.atsapply.forms.fill import Form
from src.atsapply.forms.page import norm

FIELD = {"employer": "employer", "job title": "title", "from": "from", "i work here now": "now"}


def answerer(answers: dict, used: dict):
    jobs = next((v for v in answers.values() if isinstance(v, list) and v and isinstance(v[0], dict)), None)
    flat = {norm(k): (k, v) for k, v in answers.items() if v is not jobs}
    def answer(q, kind, options, box):
        n = norm(re.sub(r"\s*\([^)]*\)", "", q))
        if m := re.fullmatch(r"Work Experience (\d+)", box.get("section") or ""):
            return jobs[int(m[1]) - 1].get(FIELD.get(n, "")) if jobs else None
        hit = next((k for k in flat if k == n or n.startswith(k) and re.match(r"\W|$", n[len(k):])), None)
        if hit is None: return None
        used[q] = flat[hit][0]
        return flat[hit][1]
    return answer, jobs


def fill_ahead(page, answers, know) -> dict:
    """The same with every question of a page told at once first; the answers may only come from there, for what was told."""
    return fill(page, answers, know, ahead=True)


def fill(page, answers, know, ahead: bool = False) -> dict:
    used: dict = {}
    answer, jobs = answerer(answers, used); case = know["case"]; login = case.get("login")
    form = Form(page, lambda q, k, o, b: know["files"].get(a) if k == "file" and (a := answer(q, k, o, b)) else answer(q, k, o, b), jobs={"work": len(jobs)} if jobs else None)
    if ahead: form.ahead = lambda asks: [answer(*a) for a in asks]
    got = form.run({**login, "known": case["spec"]["gate"]["kind"] != "create", "may_create": True} if login else None); form.close()
    for r in got["rows"]:
        if r["why"] == "unknown": print("  row", case["name"], "|", r["question"], "|", r["answer"], "|", r.get("error"), "| held", r.get("held"), file=sys.stderr, flush=True)  # to look into; no part of the mark
    said = [used.get(r["question"], r["question"]) for r in got["filled"]]
    if jobs and not got["stopped"]: said += [k for k, v in answers.items() if v is jobs]
    return {"filled": said, "stopped": got["stopped"], "why": got["why"], "rows": [{k: v for k, v in r.items() if k in ("question", "kind", "why", "answer", "error")} for r in got["rows"]]}
