"""Every question the forms asked (src/autofill/question_log.py), to look through.

    python -m tools.form_questions summary          how many, and who answered them
    python -m tools.form_questions open             the questions nobody had an answer to, most asked first
    python -m tools.form_questions find "notice"    the questions with these words, and what was answered
    python -m tools.form_questions csv              all of it, to data/logs/form_questions.csv
    python -m tools.form_questions import           once: what the older files kept, from before this record
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from pathlib import Path

from src.autofill import question_log as ql

_WHO = """CASE WHEN answer IS NULL THEN CASE WHEN action = 'seen' THEN 'older record: answer not kept' ELSE 'nobody' END
  WHEN source LIKE 'run:llm%' THEN 'AI or saved fact' WHEN source LIKE 'learned%' THEN 'saved answer'
  WHEN source LIKE 'answers%' OR source LIKE 'asked%' THEN 'your own answer' ELSE 'rule' END"""


def _import(data: Path, path: Path) -> int:
    """The older files: every wording since November (no answers), and the forms kept in full (with answers)."""
    with sqlite3.connect(path) as db:
        db.execute(ql._TABLE)
        if db.execute("SELECT 1 FROM questions WHERE form LIKE 'older:%' LIMIT 1").fetchone():
            print("imported already")
            return 0
    seen: dict[tuple, dict] = {}
    for line in (data / "ats_questions_seen.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        k = (r["seen_at"], r["text"], json.dumps(r.get("options") or [], ensure_ascii=False))
        row = seen.setdefault(k, {"form": f"older:{k[0]}", "question": k[1], "options": k[2], "above": "", "site": k[0], "company": None,
                                  "role": None, "url": "", "type": r.get("type"), "required": 0, "bot": 0, "answer": None, "source": None,
                                  "action": "seen", "at": r["seen"], "times": 0})
        row["times"] += 1
        row["at"] = r["seen"]
    rows = list(seen.values())
    for p in sorted((data / "logs" / "autofill_debug").glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        at = f"{p.name[:4]}-{p.name[4:6]}-{p.name[6:8]}T{p.name[9:11]}:{p.name[11:13]}:{p.name[13:15]}+05:30"
        refs = [r for r in d.get("refs") or [] if isinstance(r.get("decision"), dict)]
        fields = [{"ref": r.get("ref"), "type": r.get("kind"), "options": r["decision"].get("options") or r.get("options") or [],
                   "required": r["decision"].get("required")} for r in refs]
        rows += ql.rows_of(fields, [{**r["decision"], "ref": r.get("ref")} for r in refs], d.get("url") or "",
                           site=(d.get("url") or "").split("/")[2] if "//" in (d.get("url") or "") else "", at=at)
    ql.put(rows, path)
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["summary", "open", "find", "csv", "import"])
    ap.add_argument("words", nargs="?", default="")
    ap.add_argument("--most", type=int, default=50)
    ap.add_argument("--data", type=Path, default=ql.PATH.parents[1])
    a = ap.parse_args()
    path = a.data / "logs" / ql.PATH.name
    if a.what == "import":
        print(_import(a.data, path), "rows read")
    db = ql.connect(path)
    if a.what in ("summary", "import"):
        n = db.execute("SELECT count(DISTINCT question), count(*), count(DISTINCT form), min(first_seen), max(last_seen) FROM questions").fetchone()
        print(f"{n[0]} different questions, {n[1]} rows, {n[2]} forms, {str(n[3])[:10]} to {str(n[4])[:10]}")
        for who, count in db.execute(f"SELECT {_WHO} AS who, count(*) FROM questions GROUP BY who ORDER BY 2 DESC"):
            print(f"{count:7}  {who}")
    elif a.what == "open":
        for q, n, need, opts in db.execute("""SELECT question, sum(times), max(required), max(options) FROM questions
                WHERE action != 'seen' GROUP BY question HAVING max(answer IS NOT NULL) = 0 ORDER BY 3 DESC, 2 DESC LIMIT ?""", (a.most,)):
            print(f"{n:5} {'required' if need else 'optional'}  {q[:140]}  {opts[:80] if opts != '[]' else ''}")
    elif a.what == "find":
        for r in db.execute("SELECT * FROM questions WHERE question LIKE ? ORDER BY last_seen DESC LIMIT ?", (f"%{a.words}%", a.most)):
            print(f"{r['last_seen'][:10]} {r['company'] or r['site']} | {r['question'][:120]} -> {r['answer']} [{r['source'] or r['action']}]")
    elif a.what == "csv":
        out, rows = path.with_suffix(".csv"), db.execute("SELECT * FROM questions ORDER BY last_seen DESC")
        with out.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([c[0] for c in rows.description])
            w.writerows(rows)
        print(out)


if __name__ == "__main__":
    main()
