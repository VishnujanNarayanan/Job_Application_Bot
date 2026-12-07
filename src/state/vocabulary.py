"""Layer 3 — the technology vocabulary learned from previously parsed JDs.

The model under-reports. Measured 2026-08-19 across four real ads, every one of
LangChain, LangGraph, MLOps, NLP, BERT, GPT, Mistral, TinyML, RAG and Scikit
appeared in the JD text and not in the parse. `with_pool_skills` covers the
operator's own skills, because their pool is a known list; a technology outside
the pool has nothing to check against, and those are the gap skills Familiar
With is built from.

The corpus supplies the missing list. Terms the parser has emitted across many
unrelated ads are real — a hallucination does not recur in thirty different
listings — so recurrence is the filter, and the resulting vocabulary is scanned
against each JD deterministically with no model involved.

Nothing here infers or expands: a term enters the vocabulary only by having
been extracted from real ads, and matches only where the JD contains it
literally on a word boundary.
"""

from __future__ import annotations

import re
from collections import defaultdict

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.config import settings
from src.scorer.keywords import clean_ad_text
from src.state.models import AllJobs, SkillVocabulary

log = structlog.get_logger(__name__)

# Terms that recur across ads without naming a technology. They pass the
# recurrence filter honestly — plenty of ads do say "communication skills" —
# but they match nothing in any skills pool and would be added to every JD.
_NOT_A_TECHNOLOGY = frozenset({
    "communication skills", "communication", "problem solving", "problem-solving",
    "teamwork", "team work", "collaboration", "leadership", "analytical",
    "analytical skills", "attention to detail", "time management", "adaptability",
    "creativity", "critical thinking", "interpersonal skills", "presentation skills",
    "written communication", "verbal communication", "stakeholder management",
    "documentation", "mentoring", "ownership", "experience", "skills", "knowledge",
    "data", "backend", "frontend", "development", "engineering", "design",
    "testing", "deployment", "monitoring", "automation", "optimization",
    "evaluation", "research", "production", "infrastructure", "architecture",
    "apis", "api", "cloud", "database", "databases", "software", "systems",
    "tools", "frameworks", "platforms", "services", "models", "modeling",
})


def _is_candidate(term: str) -> bool:
    """Cheap shape test before a term is considered for the vocabulary."""
    t = term.strip()
    if not (1 < len(t) <= 30):
        return False
    if t.casefold() in _NOT_A_TECHNOLOGY:
        return False
    # A technology name is at most a few words. Longer strings are prose that
    # the splitter did not manage to break up.
    if len(t.split()) > 3:
        return False
    # Must contain a letter — "3", "2026" and "10+" are not skills.
    return bool(re.search(r"[A-Za-z]", t))


def rebuild(session: Session, *, min_jobs: int | None = None) -> int:
    """Recompute the vocabulary from every parsed job. Returns the term count.

    Casing comes from the most common spelling across the corpus, so the
    vocabulary emits "PyTorch" rather than whichever ad happened to write
    "pytorch". Terms deactivated by hand stay deactivated: a rebuild updates
    counts and adds new terms, and never resurrects a retired one.
    """
    floor = int(min_jobs if min_jobs is not None else settings.scoring.get(
        "vocabulary_min_jobs", 5))

    # job_count is DISTINCT jobs, not occurrences: a term repeated four times
    # within one ad is one ad's worth of evidence, not four.
    # The two skill columns only: whole rows would pull every job's text and
    # embedding, and this now runs at the end of every run.
    # LLM-parsed jobs only (#71): a dictionary-parsed job's skills came from
    # this vocabulary, so counting them would only re-confirm it. Null is a
    # row parsed before routing existed, which was always the LLM.
    # Only the model's own skills (#188): required_skills also holds what the
    # vocabulary itself added to each parse, so counting it re-confirmed every
    # term on every rebuild ("make" in 746 stored lists). Rows from before the
    # column existed are not counted again; their terms keep their last count.
    jobs = [(raw, []) for (raw,) in session.execute(
        select(AllJobs.llm_skills_raw).where(AllJobs.llm_skills_raw.isnot(None))
    ).all()]

    spellings: dict[str, defaultdict[str, int]] = {}
    job_counts: defaultdict[str, int] = defaultdict(int)
    for required, nice in jobs:
        seen: set[str] = set()
        for raw in (required or []) + (nice or []):
            term = str(raw).strip()
            if not _is_candidate(term):
                continue
            key = term.casefold()
            if key in seen:
                continue
            seen.add(key)
            job_counts[key] += 1
            spellings.setdefault(key, defaultdict(int))[term] += 1

    kept = {k: v for k, v in job_counts.items() if v >= floor}
    if not kept:
        log.warning("vocabulary_empty", jobs=len(jobs), min_jobs=floor)
        return 0

    # Batched, not one statement per term: ~1,300 round trips to Neon took
    # minutes. 5,000 rows x 3 columns stays under Postgres's 65,535 parameters.
    rows = [
        {"term_key": key, "term": max(spellings[key].items(), key=lambda kv: (kv[1], kv[0]))[0],
         "job_count": count}
        for key, count in kept.items()
    ]
    for start in range(0, len(rows), 5000):
        stmt = pg_insert(SkillVocabulary).values(rows[start:start + 5000])
        session.execute(
            # is_active is deliberately absent from the update: a term retired
            # by hand must not come back on the next rebuild.
            stmt.on_conflict_do_update(
                index_elements=["term_key"],
                set_={"term": stmt.excluded.term, "job_count": stmt.excluded.job_count},
            )
        )

    log.info("vocabulary_rebuilt", terms=len(kept), jobs=len(jobs), min_jobs=floor)
    return len(kept)


def load_terms(session: Session) -> tuple[tuple[str, str], ...]:
    """Active vocabulary as (term, lower-cased key), longest term first."""
    rows = session.execute(
        select(SkillVocabulary.term, SkillVocabulary.term_key)
        .where(SkillVocabulary.is_active.is_(True))
    ).all()
    return tuple(sorted(((r[0], r[1]) for r in rows), key=lambda p: len(p[1]), reverse=True))


#: Separators inside a name that do not change it ("Material-UI" = "Material UI").
_SEP = re.compile(r"[\s-]+")


#: An acronym ending in S, and the way another acronym's plural is written.
_PLURAL_OF = re.compile(r"[A-Z]{2,}S")
_PLURAL_WRITTEN = re.compile(r"[A-Z]{2,}s")


def scan(jd_text: str, terms: tuple[tuple[str, str], ...], admit=None) -> list[str]:
    """Vocabulary terms the JD names literally, in the order they appear.

    Word-boundary matching only. A dot blocks the match only when a word
    follows it, so "Node" does not match inside "Node.js" while a term ending a
    sentence ("...and FastAPI.") still does.

    Longest match (#188): a term found only inside a longer term the advert
    names is not returned. "Spark SQL" is one skill, not also SQL and Spark;
    "Apache Druid" does not add Apache. A term the advert also names on its
    own elsewhere is still returned. Only terms ``admit`` accepts (default:
    ``registry.claims``: admitted terms and fields of work) claim their words,
    so a rejected phrase such as "Python developer" never hides the Python
    inside it, while "Computer Vision" does not leave a "Vision" behind.
    """
    if not jd_text or not terms:
        return []
    if admit is None:
        from src.state import registry

        def admit(term: str) -> bool:
            return registry.claims(term, jd_text)
    # Markdown escapes ("C\+\+") and typographic hyphens hid known terms (#73).
    original = clean_ad_text(jd_text)
    haystack = original.casefold()
    # The original spelling at a span, when case folding kept the length.
    written = (lambda a, b: original[a:b]) if len(original) == len(haystack) else (lambda a, b: "")
    # Spelling variants (#177): "Material-UI", "Material UI" and "MaterialUI"
    # are one name. The registry folds them to one entry, so the scan must
    # match them too: a space or hyphen inside a term matches a space, a
    # hyphen or nothing. Measured on 100 hand-read adverts: approved names
    # such as "styled components" were never found as "styled-components".
    compact = _SEP.sub("", haystack)
    claimed: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []
    # terms come longest first, so a longer name claims its words before any
    # term inside it is looked at.
    for term, key in sorted(terms, key=lambda p: len(p[1]), reverse=True):
        if _SEP.sub("", key) not in compact:
            continue
        body = r"[\s-]?".join(re.escape(part) for part in _SEP.split(key) if part)
        spans = [m.span() for m in re.finditer(rf"(?<![\w+#.]){body}(?![\w+#]|\.\w)", haystack)]
        if _PLURAL_OF.fullmatch(term):
            # Capitals then a small "s" is another acronym's plural: "SLDs" (single
            # line diagrams) is not SLDS, "RTOs" not RTOS (#278).
            spans = [(a, b) for a, b in spans if not _PLURAL_WRITTEN.fullmatch(written(a, b))]
        # Only a name fully inside a claimed one is hidden ("Spark" in "Spark
        # SQL"). Names that merely overlap are both real: "Microsoft Azure
        # DevOps" names Microsoft Azure and Azure DevOps (#177).
        free = [(a, b) for a, b in spans if not any(x <= a and b <= y for x, y in claimed)]
        if not free:
            continue
        found.append((free[0][0], term))
        if admit(term):
            claimed.extend(free)
    found.sort()
    return [term for _, term in found]
