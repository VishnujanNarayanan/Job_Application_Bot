"""Batches of advert lines for reading by hand (#195 §2, #203 step 4).

The registry grows from a person reading adverts, not from a script deciding what
looks like a skill (a script misses what its own rules cannot see). This only
lays the text out for reading; it picks no candidates and drops nothing but:

- sections the parser never reads for skills (company intro, benefits, EEO), as
  ``dictionary.skill_text`` decides, and lines under 15 characters;
- an exact repeat of a line already shown (boilerplate repeats across adverts).
  The repeat count is shown as ``x3``.

Each line carries ``|| caught: ...``: the terms the bot's current parse takes from
that advert and finds in that line. It is there so the reader can see two things at
once: a skill in the line that is NOT caught (a gap in the registry, or a variant
spelling), and a caught term the line uses as a plain word (a wrong label).

    DATABASE_URL=$MIRROR_DATABASE_URL python -m tools.read_batches [--lines 300]

Reads ``data/corpus/all_jobs.jsonl`` (``tools.corpus_from_db``), writes
``data/corpus/read/b0001.txt`` ... and ``order.json``. Adverts come technical titles
first, newest first within each tier, so the early batches carry the most
relevant skills. ``data/`` is gitignored.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
CORPUS = _ROOT / "data" / "corpus" / "all_jobs.jsonl"
OUT = _ROOT / "data" / "corpus" / "read"

#: A title that names technical work. Everything else is read after these.
TECH = re.compile(
    r"data|engineer|develop|software|backend|back.end|python|\bml\b|machine|\bai\b|analyt|scien|devops|cloud|"
    r"\bsde\b|architect|full.?stack|etl|\bsql\b|java|platform|\bsre\b|\bqa\b|automation|\bapi\b|security|"
    r"database|dba|bi\b|power bi|tableau|spark|ops\b|frontend|front.end|react|node|golang|\.net|mobile|android|ios",
    re.I)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lines", type=int, default=300, help="lines per batch file")
    ap.add_argument("--corpus", type=Path, default=CORPUS)
    ap.add_argument("--focus", action=argparse.BooleanOptionalAction, default=True,
                    help="leave out lines that cannot name a tool (markup, boilerplate, no name-shaped word)")
    ap.add_argument("--hide-caught", action=argparse.BooleanOptionalAction, default=True,
                    help="leave out lines whose every name-shaped word the parse already caught")
    ap.add_argument("--roles", choices=["fit", "all"], default="fit",
                    help="fit: only titles that fit the operator's skills; all: every advert")
    ap.add_argument("--limit", type=int, default=0, help="adverts to process (0: all); for a timing test")
    args = ap.parse_args(argv)

    from src.llm.sections import split_sections
    from src.parsing.dictionary import Dictionary, scan_skills, skill_text
    from src.scorer.keywords import clean_ad_text

    rows = [json.loads(line) for line in args.corpus.read_text(encoding="utf-8").split("\n") if line.strip()]
    rows.sort(key=lambda r: (not TECH.search(r.get("title") or ""), -(len(r.get("posted_at") or "") and 1),
                             _neg(r.get("posted_at"))))
    if args.roles == "fit":
        rows = [r for r in rows if ROLES.search(r.get("title") or "")]
    if args.limit:
        rows = rows[: args.limit]
    dictionary = Dictionary.load()
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("b*.txt"):
        old.unlink()

    seen: dict[str, int] = {}   # normalised line -> number of the line that showed it
    repeats: dict[int, int] = {}
    blocks: list[tuple[str, list[tuple[int, str, list[str]]]]] = []
    n = 0
    t0 = time.time()
    for i, r in enumerate(rows, 1):
        text = clean_ad_text(r.get("description") or "")
        sections = split_sections(text)
        read = skill_text(text, sections)
        caught = scan_skills(text, dictionary, read)
        # Spelling-blind: the parse returns the registry's spelling ("Java Script"), the line may say
        # "JavaScript"; compare with spaces, hyphens and dots removed so a caught term is shown on its line.
        lows = list(caught)
        lines = []
        for raw in read.splitlines():
            line = re.sub(r"\s+", " ", raw).strip(" -*•·\t#>")
            if len(line) < 15:
                continue
            key = line.casefold()
            if key in seen:
                repeats[seen[key]] = repeats.get(seen[key], 1) + 1
                continue
            n += 1
            seen[key] = n
            low = line.casefold()
            lines.append((n, line, [c for c in lows if term_in(c, line)]))
        if lines:
            blocks.append((f"A{i:05d} {(r.get('title') or '')[:70]} | {(r.get('board') or '')[:30]}", lines))
        if i % 500 == 0:
            print(f"{i}/{len(rows)} adverts, {n} lines, {time.time() - t0:.0f}s", flush=True)

    # Lay out: adverts stay whole inside a batch where they fit.
    files, cur, cur_n = [], [], 0
    for head, lines in blocks:
        if cur_n and cur_n + len(lines) > args.lines:
            files.append(cur)
            cur, cur_n = [], 0
        cur.append((head, lines))
        cur_n += len(lines)
    if cur:
        files.append(cur)
    cut = 0
    for k, blks in enumerate(files, 1):
        out = []
        for head, lines in blks:
            out.append(f"## {head}")
            for num, line, caught in lines:
                line = _plain(line)
                if args.focus and (not worth_reading(line, caught, repeats.get(num, 1))
                                   or (args.hide_caught and fully_caught(line, caught))):
                    cut += 1
                    continue
                rep = f" x{repeats[num]}" if num in repeats else ""
                got = f" || caught: {'; '.join(caught)}" if caught else ""
                out.append(f"{num} | {line}{rep}{got}")
        (OUT / f"b{k:04d}.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
    (OUT / "order.json").write_text(json.dumps({"adverts": len(rows), "lines": n, "batches": len(files)}))
    print(f"{len(rows)} adverts -> {n} distinct lines in {len(files)} batches (focus left out {cut}) ({time.time() - t0:.0f}s)")
    return 0


_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_NAME = re.compile(
    r"\b[A-Z][a-z]*[A-Z]\w*|\b[A-Z]{2,}\b|\w[+#]|\b[A-Za-z]+\d|\d[A-Za-z]|\w[./-][A-Za-z]|(?<=[a-z,;:(] )[A-Z][a-z]+")
_ASK = re.compile(r"\b(experience|knowledge|proficien|familiar|hands.on|expertise|skilled|exposure|understanding|"
                  r"working with|tools?|technolog|framework|languages?|stack|mandatory skills|using|such as|e\.g|"
                  r"certif)", re.I)


#: Titles that fit the operator's skills (the poller's backlog families and their close kin).
ROLES = re.compile(
    r"data (engineer|scien|analy|platform|architect)|big data|\betl\b|analytics engineer|back.?end|python|machine learning|"
    r"\bml\b|\bai\b|genai|llm|nlp|deep learning|mlops|software (engineer|developer)|full.?stack|devops|\bsre\b|"
    r"platform engineer|cloud engineer", re.I)


def fully_caught(line: str, caught: list[str]) -> bool:
    """Every name-shaped word of the line is inside a term the parse already caught: the line
    shows nothing new to find (wrong labels are audited separately, from the caught terms)."""
    toks = [m.group(0) for m in _NAME.finditer(line)]
    return bool(caught) and len(line) < 400 and all(any(term_in(c, t) or term_in(t, c) for c in caught) for t in toks)


def _plain(line: str) -> str:
    """Markdown links and images reduced to their text; table bars to commas."""
    line = _LINK.sub(lambda m: m.group(1), line)
    return re.sub(r"\s*\|\s*", " | ", line).strip(" |-*•·\t#>")


def worth_reading(line: str, caught: list[str], rep: int) -> bool:
    """Can this line name a tool or skill? Markup, repeated boilerplate and lines with no
    name-shaped word, no ask phrase and nothing the parse caught cannot: they are left out.
    Lowercase-only concepts in such a line are the accepted loss (tools matter most)."""
    if re.fullmatch(r"[\W_]*", line) or line.startswith(("![", "[![")):
        return False
    if caught:
        return rep < 15 or bool(_NAME.search(line))
    if rep >= 15:
        return False
    return bool(_NAME.search(line) or _ASK.search(line))


def term_in(term: str, text: str) -> bool:
    """Is ``term`` in ``text``, whatever its spelling? Short terms (CI, AI, UI, SSO, NIST) must be whole
    words; longer ones ignore spaces, hyphens and dots (Java Script = JavaScript)."""
    k = _squash(term)
    if not k:
        return False
    if len(k) < 6:
        return re.search(r"(?<![A-Za-z0-9])" + r"[ .\-]?".join(map(re.escape, term.casefold().replace(" ", "").replace("-", "").replace(".", "") or term)) + r"(?![A-Za-z0-9])", text.casefold()) is not None
    return k in _squash(text)


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9#+]", "", text.casefold())


def _neg(ts: str | None) -> float:
    """Newest first: a sort key that is larger for older postings."""
    from datetime import datetime

    try:
        return -datetime.fromisoformat(ts).timestamp()
    except (TypeError, ValueError):
        return 0.0


if __name__ == "__main__":
    raise SystemExit(main())
