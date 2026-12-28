"""Label the real question wordings and compare the answers with today's rules (#443).

    python -m tools.question_compare --data <checkout with data/> collect
    python -m tools.question_compare --data <...> label [--part tune|final] [--most N] [--per-minute N]
    python -m tools.question_compare --data <...> compare [--part tune|final]

Everything read and written stays in <data>/data (gitignored): the wordings hold what forms asked, the results the
operator's answers. ``label`` can be stopped at any time and goes on where it was; it uses the free AIs only and ends
by itself when they are out of quota. ``final`` (40% of the wordings, by a hash of the words) is for the score at the
end: nothing is tuned on it."""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import time
from pathlib import Path
from typing import Any

_SKIP = {"file", "uploadbutton", "button", "submit"}
_TYPES = {"ariaradio": "radio"}
JOB = {"company": "Example Corp", "role": "Software Engineer", "location": "Bengaluru, India"}


def part_of(question: str) -> str:
    from src.autofill.matcher import norm

    return "tune" if int(hashlib.sha1(norm(question).encode()).hexdigest(), 16) % 10 < 6 else "final"


def collect(root: Path, out: Path) -> list[dict[str, Any]]:
    """Every wording the form logs hold an answer or a decision for, with the options seen most with it."""
    import yaml

    from src.autofill.matcher import norm

    options: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)

    def seen(question: Any, opts: Any) -> None:
        if question and opts:
            options[norm(str(question))][tuple(str(o)[:200] for o in opts)] += 1

    for line in (root / "data/ats_questions_seen.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        seen(r.get("text"), r.get("options"))
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for name, part in (("ats_learned.yaml", "learned"), ("ats_answers.yaml", "unanswered")):
        for r in (yaml.load((root / "data" / name).read_text(encoding="utf-8"), Loader=loader) or {}).get(part) or []:
            seen(r.get("ask"), r.get("options"))

    rows: dict[str, dict[str, Any]] = {}
    for p in sorted((root / "data/logs/autofill_debug").glob("*.json")):
        try:
            refs = json.loads(p.read_text(encoding="utf-8")).get("refs") or []
        except ValueError:
            continue
        for ref in refs:
            d = ref.get("decision") or {}
            q = " ".join(str(d.get("question") or "").split())
            k = norm(q)
            if len(k) < 2:
                continue
            w = rows.setdefault(k, {"question": q, "n": 0, "types": collections.Counter()})
            w["n"] += 1
            w["types"][_TYPES.get(ref.get("kind"), ref.get("kind") or "text")] += 1
    got = []
    for k, w in rows.items():
        kind = w["types"].most_common(1)[0][0]
        if kind in _SKIP:
            continue
        opts = list(options[k].most_common(1)[0][0]) if options.get(k) and kind != "checkbox" else []
        got.append({"question": w["question"], "type": kind, "options": opts, "n": w["n"], "part": part_of(w["question"])})
    got.sort(key=lambda w: (-w["n"], w["question"]))
    out.mkdir(parents=True, exist_ok=True)
    (out / "wordings.json").write_text(json.dumps(got, ensure_ascii=False, indent=0), encoding="utf-8")
    return got


def label(rows: list[dict[str, Any]], size: int, per_minute: float, most: int, most_calls: int = 150) -> int:
    """One batch after another, at ``per_minute`` AI calls: the free key allows 15 a minute, for the live bots too."""
    from src.autofill import reading
    from src.llm import client

    calls = 0
    ask = client.complete

    def counted(*args: Any, **kw: Any) -> Any:
        nonlocal calls
        calls += 1
        return ask(*args, **kw)

    client.complete = counted
    todo = [w for w in rows if reading.kept_label(w["question"], w["options"]) is None][:most or None]
    done, began = 0, time.monotonic()
    for i in range(0, len(todo), size):
        if calls >= most_calls:  # the free key's 500 a day are the live bots' too: one day's runs used them all up
            print(f"stopped at {calls} calls, the rest another day", flush=True)
            break
        batch = [(w["question"], w["type"], w["options"]) for w in todo[i:i + size]]
        try:
            reading.keep(batch, reading.read_well(batch))
        except client.LLMBudgetError as exc:
            print(f"out of quota: {str(exc)[:900]}", flush=True)
            break
        except client.LLMError as exc:
            print(f"batch failed, left for the next run: {str(exc)[:160]}", flush=True)
            continue
        done += len(batch)
        print(f"{done}/{len(todo)} labelled, {calls} calls, {time.monotonic() - began:.0f}s", flush=True)
        if i + size < len(todo):
            time.sleep(max(0.0, calls * 60 / per_minute - (time.monotonic() - began)))
    return done


def compare(rows: list[dict[str, Any]], root: Path) -> list[dict[str, Any]]:
    from src.autoapply import drafts
    from src.autofill import answering, reading
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form, norm

    facts = load_facts(root / "master_profile.json", root / "data/ats_answers.yaml", root / "data/ats_learned.yaml")
    out = []
    for i, w in enumerate(rows):
        lab = reading.kept_label(w["question"], w["options"])
        if lab is None:
            continue
        f = {"ref": str(i), "label": w["question"], "type": w["type"], "options": w["options"], "required": True}
        old = match_form([f], facts, JOB)[0]
        was = old.get("value") if old.get("action") in ("fill", "review") else None
        new = answering.answer(lab, f, facts, JOB)
        if new.status != "answer" and drafts.kind({"question": w["question"], "type": w["type"], "options": w["options"]}) == "essay":
            new = answering.Answered("leave", fact="essay")  # an essay, as the bots have it (reader.solve)

        def flat(v: Any) -> str:
            return norm(" ".join(sorted(str(x) for x in (v if isinstance(v, list) else [v]))))

        has, had = new.status == "answer", was not in (None, "", [])
        side = "same" if has and had and flat(was) == flat(new.value) else "differ" if has and had else "new only" if has \
            else "old only" if had else "neither"
        out.append({**w, "label": lab.model_dump(exclude_defaults=True), "old": was, "old_source": old.get("source"), "old_key": old.get("key"),
                    "new": new.value, "status": new.status, "side": side})
    return out


def saved_answers(root: Path, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The questions the operator answered themselves on earlier forms, but the ones kept for the final score."""
    from src.autofill import learn
    from src.autofill.matcher import norm

    final = {norm(w["question"]) for w in rows if w["part"] == "final"}
    return [{"question": r["ask"], "type": r.get("type") or "text", "options": [str(o) for o in r.get("options") or []],
             "answer": r["answer"], "id": r["id"], "part": "saved"}
            for r in learn.load_learned(root / "data/ats_learned.yaml")
            if r.get("by") is None and r.get("ask") and r.get("answer") not in (None, "", []) and norm(r["ask"]) not in final]


def facts_from(saved: list[dict[str, Any]], root: Path) -> dict[str, dict[str, Any]]:
    """What the operator's own answers say about facts nothing is saved for: {fact: {"kind", "says", "values": {value: [question]}}}.
    More than one value is a contradiction, theirs to settle."""
    from src.autoapply import drafts
    from src.autoapply.reader import _held
    from src.autofill import answering, reading
    from src.autofill.facts import load_facts

    facts = load_facts(root / "master_profile.json", root / "data/ats_answers.yaml", root / "data/ats_learned.yaml")
    out: dict[str, dict[str, Any]] = {}
    for w in saved:
        lab = reading.kept_label(w["question"], w["options"])
        f = {"ref": "1", "label": w["question"], "type": w["type"], "options": w["options"]}
        if lab is None or answering.answer(lab, f, facts, JOB).status != "no_fact":
            continue
        fact = reading.missing_fact(lab)
        if fact and fact["kind"] == "value":
            # Something written ("What time zone are you in?"); an essay is no fact.
            if len(str(w["answer"])) <= 60 and drafts.kind({"question": w["question"], "type": w["type"], "options": w["options"]}) != "essay":
                row = out.setdefault(fact["name"], {"kind": "value", "says": fact["says"], "values": {}})
                row["values"].setdefault(str(w["answer"]), []).append(w["question"][:160])
            continue
        held = fact and _held({"opposite": lab.opposite, "yes": [w["options"][n - 1] for n in lab.yes_options if 0 < n <= len(w["options"])],
                               "no": [w["options"][n - 1] for n in lab.no_options if 0 < n <= len(w["options"])]}, w["answer"])
        if held is not None:
            row = out.setdefault(fact["name"], {"kind": fact["kind"], "says": fact["says"], "values": {}})
            row["values"].setdefault(str(held), []).append(f"{w['question'][:160]} -> {w['answer']}")
    return out


def forget_unanswered(out: Path, part: str) -> int:
    """After the facts were reworded: the labels no answer came from are read again."""
    from src.autofill import reading

    kept = json.loads(reading.KEPT.read_text(encoding="utf-8"))
    was = len(kept)
    for w in json.loads((out / f"compare-{part}.json").read_text(encoding="utf-8")):
        if w["status"] in ("leave", "no_fact") and (w["label"].get("fact") == "other" or reading.kind_of(w["label"].get("fact")) != "special"):
            kept.pop(reading.key(w["question"], w["options"]), None)
    reading.KEPT.write_text(json.dumps(kept, ensure_ascii=False, indent=0), encoding="utf-8")
    return was - len(kept)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("collect", "label", "compare", "facts"))
    ap.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--part", choices=("tune", "final", "saved"), default="tune")
    ap.add_argument("--most", type=int, default=0)
    ap.add_argument("--size", type=int, default=30)
    ap.add_argument("--per-minute", type=float, default=8)
    ap.add_argument("--provider", default="gemini-free", help="the paid \"gemini\" only when the operator says so")
    ap.add_argument("--model", default="", help="another model on that account: the labels of two models are not one score")
    ap.add_argument("--calls", type=int, default=150, help="AI calls at most")
    ap.add_argument("--again", action="store_true", help="read the labels again that gave no answer")
    ap.add_argument("--anew", action="store_true", help="read every label of the part again")
    a = ap.parse_args()
    from src.autofill import reading

    out = a.data / "data" / "benchmark" / "questions"
    if a.what == "collect":
        got = collect(a.data, out)
        print(len(got), "wordings,", sum(bool(w["options"]) for w in got), "with options,", collections.Counter(w["part"] for w in got))
        return
    reading.KEPT, reading.OWN = out / "labels.json", out / "own_facts.yaml"
    every = json.loads((out / "wordings.json").read_text(encoding="utf-8"))
    rows = saved_answers(a.data, every) if a.part == "saved" or a.what == "facts" else [w for w in every if w["part"] == a.part]
    if a.what == "label":
        # Groq's free 100 requests a day are the live bots'.
        reading.FREE = [a.provider]
        if a.model:
            from src.config import settings

            for account in settings.llm.get("fallbacks"):
                if account["provider"] == a.provider:
                    account["model"] = a.model
        if a.anew:
            kept = json.loads(reading.KEPT.read_text(encoding="utf-8"))
            for w in rows:
                kept.pop(reading.key(w["question"], w["options"]), None)
            reading.KEPT.write_text(json.dumps(kept, ensure_ascii=False, indent=0), encoding="utf-8")
        if a.again:
            print(forget_unanswered(out, a.part), "labels to read again", flush=True)
        label(rows, a.size, a.per_minute, a.most, a.calls)
        return
    if a.what == "facts":
        got = facts_from(rows, a.data)
        (out / "facts-proposed.json").write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")
        for name, row in got.items():
            print("CONTRADICTS " if len(row["values"]) > 1 else "", name, "|", row["says"], "|", {k: len(v) for k, v in row["values"].items()})
        return
    got = compare(rows, a.data)
    (out / f"compare-{a.part}.json").write_text(json.dumps(got, ensure_ascii=False, indent=0, default=str), encoding="utf-8")
    print(len(got), "of", len(rows), "labelled;", dict(collections.Counter(w["side"] for w in got)), dict(collections.Counter(w["status"] for w in got)))


if __name__ == "__main__":
    main()
