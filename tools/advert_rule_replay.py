"""#412: past career-site adverts through the "advert decides" rule. Reads the local mirror only.

    python -m tools.advert_rule_replay --since 2026-12-08 --until 2026-12-22

Every advert in the window was read and scored when it came in, so what the rule would keep or lose is
known: "matched" is a job that passed the score bar then. Prints counts and writes one line per job to
data/reports/advert_rule_replay.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")  # one worker per core: their maths threads would fight over them

OUT = Path(__file__).resolve().parents[1] / "data" / "reports" / "advert_rule_replay.jsonl"
SQL = """select j.job_id, j.site, j.company, j.role, j.location, j.jd_text, coalesce(j.required_skills, '[]'::jsonb),
       coalesce(j.nice_to_have, '[]'::jsonb), a.job_id is not null, coalesce(a.final_score, n.final_score), n.reason_category,
       j.scraped_at::date::text
  from all_jobs j left join applied a using (job_id) left join not_applied n using (job_id)
 where j.site like 'ats:%%' and j.scraped_at >= %s and j.scraped_at < %s"""


def rows(since: str, until: str) -> list[tuple]:
    import psycopg
    from dotenv import dotenv_values

    url = os.environ.get("MIRROR_DATABASE_URL") or dotenv_values(".env")["MIRROR_DATABASE_URL"]
    with psycopg.connect(url.replace("postgresql+psycopg", "postgresql")) as c:
        c.read_only = True
        return c.execute(SQL, (since, until)).fetchall()


def judge(r: tuple) -> dict:
    from src import core_skills
    from src.ats_pipeline import in_focus, role_family, rules_from
    from src.config import settings

    job_id, site, company, role, location, jd, req, nice, matched, score, why, day = r
    parsed = {core_skills._key(str(s)) for s in (*req, *nice)}
    return {"job_id": job_id, "site": site, "company": company, "role": role, "location": location, "day": day,
            "chars": len((jd or "").strip()), "matched": matched, "score": score, "why": why,
            "core": core_skills.named(role, jd or ""), "family": role_family(role),
            "focus": in_focus(role, rules_from(settings)["focus_titles"]),
            # From the parse stored when the job came in, not from this rule's own reading.
            "parsed_core": sum(1 for k in parsed if core_skills.groups().get(k, "general") != "general")}


def passes(j: dict, *, need: int, general: bool, short: int = 500) -> bool:
    return j["chars"] < short or sum(general or g != "general" for g in j["core"].values()) >= need


def report(jobs: list[dict]) -> None:
    days = len({j["day"] for j in jobs})
    matched = [j for j in jobs if j["matched"]]
    good = [j for j in matched if j["parsed_core"] >= 3]
    print(f"{len(jobs)} adverts over {days} days, {len(matched)} matched, {len(good)} of those asked for 3+ core skills")
    print(f"{'rule':34}{'good kept':>16}{'matches kept':>16}{'to the scorer/day':>19}{'not matched':>13}")

    def line(name, test):
        sent = [j for j in jobs if test(j)]
        print(f"{name:34}{sum(map(test, good)):>8} ({sum(map(test, good)) / max(1, len(good)):>4.0%}){sum(map(test, matched)):>9} "
              f"({sum(map(test, matched)) / max(1, len(matched)):>4.0%}){len(sent) / days:>19.0f}{sum(not j['matched'] for j in sent):>13}")
    line("today (focus_titles)", lambda j: j["focus"])
    for need in (1, 2, 3):
        for general in (False, True):
            line(f"{need}+ core{', Python/SQL count' if general else ''}", lambda j, n=need, g=general: passes(j, need=n, general=g))
    for general in (False, True):
        lost = [j for j in good if not passes(j, need=2, general=general)]
        print(f"\nGood matches lost at 2+{' with Python/SQL' if general else ''}: {len(lost)}")
        for j in sorted(lost, key=lambda j: -(j["score"] or 0))[:40]:
            print(f"  {j['score']:.2f} {j['role'][:70]} | {j['company'][:24]} | {list(j['core'])}")
    print("\nMatches lost at 2+ (any kind), by title:",
          Counter(j["role"][:40] for j in matched if not passes(j, need=2, general=False)).most_common(25))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-12-08")
    ap.add_argument("--until", default="2026-12-22")
    ap.add_argument("--again", action="store_true", help="report on the last run's file, reading no advert")
    ap.add_argument("--workers", type=int, default=8, help="each holds about 0.4 GB")
    args = ap.parse_args()
    if args.again:
        report([json.loads(x) for x in OUT.read_text(encoding="utf-8").splitlines()])
        return
    todo = rows(args.since, args.until)
    with Pool(args.workers) as pool:
        jobs = pool.map(judge, todo, chunksize=40)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(j) + "\n" for j in jobs), encoding="utf-8")
    report(jobs)


if __name__ == "__main__":
    main()
