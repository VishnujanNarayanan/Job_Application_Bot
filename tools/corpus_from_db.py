"""Every past advert we hold, as a discovery corpus (#195 §2, #203 step 4).

``tools.advert_corpus`` fetches a sample of live adverts from the boards; this
writes the adverts already in ``all_jobs`` instead: the ones our own searches
found, so the terms counted are the ones our matches meet. Read it from the
local mirror (#201) so the export costs no Neon transfer:

    DATABASE_URL=$MIRROR_DATABASE_URL python -m tools.corpus_from_db

Writes ``data/corpus/all_jobs.jsonl`` in the corpus format ``tools.term_discovery``
reads (``--corpus data/corpus/all_jobs.jsonl``), plus each advert's stored parse
(``required_skills``, ``nice_to_have``, ``llm_skills_raw``) for the earlier-parser
comparison. Benchmark adverts are left out: discovery never feeds on the test set.
Adverts with the same text (one posting on several sites) are written once.
``data/`` is gitignored: the corpus never enters the repo.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
BENCH_IDS = _ROOT / "data" / "benchmark" / "v1" / "gold_ids.json"
OUT = _ROOT / "data" / "corpus" / "all_jobs.jsonl"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)

    from sqlalchemy import select

    from src.state.db import engine, session_scope
    from src.state.models import AllJobs

    host = engine.url.host or ""
    if "neon" in host:
        # The whole table is ~14k adverts: tens of MB of transfer. The mirror has it for free.
        raise SystemExit("this reads every advert: point DATABASE_URL at the local mirror, not Neon")
    bench = set(json.loads(BENCH_IDS.read_text())) if BENCH_IDS.exists() else set()
    cols = (AllJobs.job_id, AllJobs.site, AllJobs.company, AllJobs.role, AllJobs.location, AllJobs.job_url,
            AllJobs.posted_at, AllJobs.jd_text, AllJobs.required_skills, AllJobs.nice_to_have,
            AllJobs.llm_skills_raw)
    seen, kept, skipped = set(), 0, {"no text": 0, "benchmark": 0, "same text": 0}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with session_scope() as s, args.out.open("w", encoding="utf-8") as fh:
        for r in s.execute(select(*cols).order_by(AllJobs.scraped_at.desc())).yield_per(500):
            text = (r.jd_text or "").strip()
            if len(text) < 200:
                skipped["no text"] += 1
                continue
            if r.job_id in bench:
                skipped["benchmark"] += 1
                continue
            digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
            if digest in seen:
                skipped["same text"] += 1
                continue
            seen.add(digest)
            fh.write(json.dumps({
                "job_id": r.job_id, "ats": r.site, "board": r.company, "company": r.company,
                "title": r.role, "location": r.location, "url": r.job_url,
                "posted_at": r.posted_at.isoformat() if r.posted_at else None, "description": text,
                "required_skills": r.required_skills, "nice_to_have": r.nice_to_have,
                "llm_skills_raw": r.llm_skills_raw,
            }, ensure_ascii=False) + "\n")
            kept += 1
    print(f"wrote {kept} adverts to {args.out}; left out: " + ", ".join(f"{v} {k}" for k, v in skipped.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
