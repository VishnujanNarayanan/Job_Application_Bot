"""Merge the notes taken while reading adverts by hand, and check them against the registry (#195 §2).

While reading a batch (``tools.read_batches``) every skill the adverts name that the
registry does not handle correctly is written to ``data/corpus/read/notes/bNNNN.tsv``,
tab-separated, one finding per line:

    kind  term  label  means  type  line  note

kind
    +   a skill the registry does not have
    ~   a variant (spelling, abbreviation, sub-tool, other phrasing) of a skill it may
        already have: ``means`` says which skill, so bullets can use either name
    !   a term the bot caught that the advert uses as a plain word (or as a thing that
        is not a tool): ``label`` is what it should be (reject, sense, domain, soft...)
label    approve | sense | reject | domain | soft | credential
means    the skill(s) the term stands for, ``|`` between several; blank: itself
type     t (tool) | c (concept) | g (generic): its weight in fit; blank for !
line     the line number in the batch
note     why, when it is not obvious

This script only checks the notes against the registry and merges them. It never
decides what a skill is:

    python -m tools.read_notes            # summary + data/registry/read_decisions.json
    python -m tools.read_notes --show new # list one group

``read_decisions.json`` is a ``tools.registry_review apply`` file, for the operator's
spot-check first.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
NOTES = _ROOT / "data" / "corpus" / "read" / "notes"
OUT = _ROOT / "data" / "registry" / "read_decisions.json"
LABELS = {"approve", "sense", "reject", "domain", "soft", "credential"}


def _rows() -> list[dict]:
    rows = []
    for f in sorted(NOTES.glob("b*.tsv")):
        for n, raw in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip() or raw.startswith("#"):
                continue
            c = (raw.split("\t") + [""] * 7)[:7]
            rows.append({"kind": c[0], "term": c[1].strip(), "label": c[2].strip(), "means": c[3].strip(),
                         "type": c[4].strip(), "line": c[5].strip(), "note": c[6].strip(), "at": f"{f.stem}:{n}"})
    return rows


_NONSKILL = ("credential", "domain", "soft")   # picked in this order when a term is also called a skill


def resolve(rs: list[dict]) -> tuple[str, str, str, str]:
    """One decision for a term the notes label more than once: (label, means, type, rule).

    A mechanical tie-break, not a judgment of what a skill is. Labels that differ: the more
    restrictive one wins (the registry's own rule, ``registry._STRICTNESS``). A name that is
    rejected in one advert and a skill in another (a brand that is an employer here and a
    tool there) becomes ``sense``; a lower-case phrase in that position stays ``reject``.
    Means and type that differ: the most common wins, the longest on a tie.
    """
    from collections import Counter

    labels = [r["label"] or ("approve" if r["kind"] in "+~" else "") for r in rs]
    ls = set(labels)
    rule = ""
    if len(ls) == 1:
        label = labels[0]
    else:
        non = next((x for x in _NONSKILL if x in ls), "")
        if non:
            label, rule = non, f"{non} wins over {sorted(ls - {non})}"
        elif "reject" in ls and ls & {"approve", "sense"}:
            brand = any(ch.isupper() for ch in rs[0]["term"])
            label, rule = ("sense", "reject+skill on a name: employer and tool") if brand else ("reject", "reject+approve on a plain phrase")
        else:
            label, rule = "sense", "sense wins over approve"

    def pick(vals: list[str]) -> str:
        c = Counter(v for v in vals if v)
        return max(c, key=lambda v: (c[v], len(v))) if c else ""

    return label, pick([r["means"] for r in rs]), pick([r["type"] for r in rs]), rule


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--show", choices=["new", "variant", "relabel", "known", "bad", "conflict"], default="")
    args = ap.parse_args(argv)

    from src.state import registry

    reg = registry.load()
    by_term: dict[str, list[dict]] = defaultdict(list)
    bad: list[str] = []
    for r in _rows():
        if r["kind"] not in "+~!" or len(r["kind"]) != 1 or not r["term"]:
            bad.append(f"{r['at']}: unreadable kind/term: {r}")
            continue
        if r["label"] and r["label"] not in LABELS:
            bad.append(f"{r['at']}: unknown label {r['label']!r} for {r['term']!r}")
            continue
        by_term[r["term"].casefold()].append(r)

    groups: dict[str, list] = {"new": [], "variant": [], "relabel": [], "known": [], "conflict": []}
    decisions = []
    resolved: list[dict] = []
    for key, rs in sorted(by_term.items()):
        term = rs[0]["term"]
        labels = {r["label"] or ("approve" if r["kind"] in "+~" else "") for r in rs}
        means = {r["means"] for r in rs if r["means"]}
        types = {r["type"] for r in rs if r["type"]}
        entry = reg.entry(term)
        if len(labels) > 1 or len(means) > 1 or len(types) > 1:
            label, mean, ty, rule = resolve(rs)
            groups["conflict"].append((term, rs))
            resolved.append({"term": term, "label": label, "means": mean, "type": ty,
                             "rule": rule or "means/type differed; most common taken",
                             "labels_seen": sorted(labels), "at": [r["at"] for r in rs][:6]})
            labels, means, types = {label}, ({mean} if mean else set()), ({ty} if ty else set())
        label = labels.pop()
        mean = means.pop() if means else ""
        ev = f"{len(rs)} line(s), first {rs[0]['at']}: {rs[0]['line']}"
        if entry is None:
            kind = "variant" if rs[0]["kind"] == "~" else "new"
            groups[kind].append((term, label, mean, ev))
            d = {"term": term, "label": label, "note": ev}
            if mean:
                d["means"] = [m.strip() for m in mean.split("|")]
            if types:
                d["type"] = next(iter(types))
            decisions.append(d)
        elif entry.label != label or (mean and [m.casefold() for m in entry.means] != [m.strip().casefold() for m in mean.split("|")]):
            groups["relabel"].append((term, f"{entry.label}{list(entry.means) or ''} -> {label} {mean}", ev))
            d = {"term": term, "label": label, "note": ev}
            if mean:
                d["means"] = [m.strip() for m in mean.split("|")]
            decisions.append(d)
        else:
            groups["known"].append((term, label))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(decisions, indent=1, ensure_ascii=False))
    (OUT.parent / "read_conflicts_resolved.json").write_text(json.dumps(resolved, indent=1, ensure_ascii=False))
    for g, items in groups.items():
        print(f"{g:9} {len(items):5}")
    for b in bad[:20]:
        print("BAD", b)
    if args.show:
        for item in groups.get(args.show, []):
            print(" ", item)
    print(f"{len(decisions)} decisions -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
