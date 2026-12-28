"""Which should go first, the rules or the reading (#443, step 2)? Tried on the live forms' own questions, afterwards:
nothing here fills a form. The record of questions (src/autofill/question_log.py) holds what was put in; this works out what
the order under test would have put in, and lists where they differ, to be judged by hand.

    python -m tools.question_order --data <main checkout> [--since 2026-12-28] [--calls 60]

The order under test: the operator's own answer to that very wording, the reading, then the rules' answer if it is about
what the question asks. Labels and results stay in data/benchmark/questions/ (gitignored)."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

#: A rule's typed answer that is one of the operator's own details: right only where that detail is asked.
DETAILS = {"full_name", "first_name", "last_name", "email", "phone", "current_company", "current_title", "location", "city", "state",
           "address", "address_line1", "postal_code", "degree", "university"}
ALIKE = {"location": {"city", "state", "country", "lives_in", "address", "preferred_location"}, "city": {"location", "lives_in"},
         "state": {"location", "lives_in"}, "full_name": {"preferred_name", "consent"}, "postal_code": {"address"},
         "address": {"address_line2"}}


def about_something_else(source: str | None, box: str, fact: str) -> bool:
    """"Which email platforms have you used?" answered with the email address: the rule read a word, not the question."""
    key = (source or "").removeprefix("fact:")
    return (source or "").startswith("fact:") and key in DETAILS and box in ("text", "textarea", "") \
        and fact != key and fact not in ALIKE.get(key, ())


def in_order(own_exact: bool, rule: Any, source: str | None, box: str, fact: str, read: Any) -> tuple[Any, str]:
    """(answer, which of the three gave it); (None, "stopped") for a rule's answer about something else."""
    if own_exact and rule not in (None, "", []):
        return rule, "own"
    if read not in (None, "", []):
        return read, "read"
    if rule in (None, "", []):
        return None, "nobody"
    return (None, "stopped") if about_something_else(source, box, fact) else (rule, "rule")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--since", default="2026-12-28T12:45")
    ap.add_argument("--calls", type=int, default=60)
    ap.add_argument("--per-minute", type=float, default=12)
    ap.add_argument("--size", type=int, default=30)
    a = ap.parse_args()

    import shutil

    from src.autofill import answering, question_log, reading
    from src.autofill.facts import load_facts
    from src.autofill.matcher import norm
    from src.endpoint.autofill import _job_facts
    from tools.question_compare import label

    kept = a.data / "data" / "benchmark" / "questions"
    reading.KEPT, reading.OWN = kept / "order-labels.json", a.data / "data" / "own_facts.yaml"
    if not reading.KEPT.exists():
        shutil.copy2(a.data / "data" / "question_labels.json", reading.KEPT)
    facts = load_facts(a.data / "master_profile.json", a.data / "data" / "ats_answers.yaml", a.data / "data" / "ats_learned.yaml")
    own = {norm(q) for e in facts.answers if e.get("by") != "llm" for q in e.get("asks") or []}
    with question_log.connect(a.data / "data" / "logs" / "form_questions.db") as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM questions WHERE bot = 1 AND url != '' AND last_seen >= ? ORDER BY last_seen", (a.since,))]
    rows = [{**r, "options": json.loads(r["options"])} for r in rows if r["source"] != "fact:profile" and r["action"] != "skip"]
    alone = {(norm(r["question"]), str(r["options"])): r for r in rows}
    label(list(alone.values()), a.size, a.per_minute, 0, a.calls)
    out, count = [], Counter()
    for r in rows:
        got = reading.kept_label(r["question"], r["options"])
        if got is None:
            count["not read yet"] += 1
            continue
        f = {"ref": "q", "label": r["question"], "type": r["type"], "options": r["options"], "required": bool(r["required"])}
        said = answering.answer(got, f, facts, _job_facts(r["form"]))
        sent = json.loads(r["answer"]) if r["answer"] else None
        new, by = in_order(norm(r["question"]) in own, sent, r["source"], r["type"], got.fact, said.value if said.status == "answer" else None)
        side = "same" if norm(str(new)) == norm(str(sent)) else by
        count[side] += 1
        out.append({**{k: r[k] for k in ("company", "question", "options", "type", "source")}, "sent": sent, "new": new, "by": by, "fact": got.fact, "side": side})
    (kept / "order-test.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(rows), "questions,", len(alone), "different;", dict(count))
    for x in out:
        if x["side"] != "same":
            print(f"[{x['by']}] {x['company']} | {x['question'][:140]} | SENT {str(x['sent'])[:50]} ({x['source']}) | NEW {str(x['new'])[:50]} ({x['fact']})".replace("\n", " "))


if __name__ == "__main__":
    main()
