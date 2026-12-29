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

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--since", default="2026-12-28T12:45")
    ap.add_argument("--calls", type=int, default=60)
    ap.add_argument("--per-minute", type=float, default=12)
    ap.add_argument("--size", type=int, default=30)
    a = ap.parse_args()

    import shutil

    from src.autoapply import order
    from src.autofill import question_log, reading
    from src.autofill.facts import load_facts
    from src.autofill.matcher import norm
    from src.endpoint.autofill import _job_facts
    from tools.question_compare import label

    kept = a.data / "data" / "benchmark" / "questions"
    reading.KEPT, reading.OWN = kept / "order-labels.json", a.data / "data" / "own_facts.yaml"
    if not reading.KEPT.exists():
        shutil.copy2(a.data / "data" / "question_labels.json", reading.KEPT)
    facts = load_facts(a.data / "master_profile.json", a.data / "data" / "ats_answers.yaml", a.data / "data" / "ats_learned.yaml")
    own = order.own_words(facts)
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
        sent = json.loads(r["answer"]) if r["answer"] else None
        source = r["source"] or ""
        d = {"question": r["question"], "value": sent, "source": source, "key": source.removeprefix("fact:") if source.startswith("fact:") else None, "action": r["action"]}
        new, by = order.decide(d, f, got, facts, _job_facts(r["form"])) if order.may_change(d, f, own) else (sent, "kept")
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
