"""Layer 4 — final scoring + apply/skip decision.

Combines the deterministic selections (selector.py) into the final score and
the build-or-skip decision. Pure: ``evaluate(profile, jd, now=...)`` takes the
candidate pool + JD context and returns a :class:`SelectionResult` — no DB,
LLM, model, or network. The orchestrator loads the profile, calls this, and
(for every match >= threshold) hands the result to Layer 5; there are NO
quotas and NO top-N picking (CLAUDE.md hard rule #14).

Formulas (docs/PIVOT_V3.md D6 + config.scoring):

    similarity_s = clamp((lead similarity - 0.22) / (0.40 - 0.22), 0, 1)
    lead_entry   = similarity_s*0.50 + lead_coverage*0.50
    fit          = lead_entry*0.45 + keyword_coverage*0.35 + keyword_repetition*0.20

    scoring.fit.formula: weighted_count (#101) changes the three shares:
    each skill weighs kind x type x emphasis (keywords.jd_keywords), and each
    share becomes  (1-c)*weighted share + c*min(skills matched, cap)/cap, so
    12 of 15 beats 3 of 3. ``share`` (the default) is the formula above.
    success_prob = applicant multiplier, 1.5 (<=24) -> 1.0 (100) -> 0.5 (>=200)
    final        = min(1.0, fit * success_prob * junior)
    junior       = scoring.junior_boost.multiplier for a junior role, else 1
    apply        = final >= scoring.apply_threshold

Similarity is calibrated to its measured range and applicants multiply fit
rather than adding to it (#16): raw similarity barely moved the score, and an
added applicant term was a near-constant +0.40 that bunched every live score.
The multiplier boosts early postings as well as penalising crowded ones (#26),
so an early near-miss can pass; it used to cap at x1.0.

Each factor is counted once (issue #13). Recency used to enter both inside
success_prob and as its own 0.10 term -- an undeclared 22% of the score -- and the
1-hour scrape window then made it identical for every job. It is still computed
and recorded (``recency``), but no longer scored. success_prob also carried a
role_level seniority term, removed so the years ceiling is the only experience
gate.

``keyword_coverage`` replaced ``selected_summary*0.20 + avg_skill_pool_match*0.30``.
Both of those measured cosine against content the Headless template does not put on
the page — a summary paragraph and a skills list that no longer exist — so half the
fit score was grading material no recruiter would read. Coverage instead measures
the weighted fraction of the JD's own stated qualifications that the bullets we
ACTUALLY SELECTED literally contain.

Note the ordering that implies: selection runs first, and the score is computed on
its output. The two numbers are therefore not independent, which is exactly why
``scoring.apply_threshold`` has to be re-measured against a real corpus before it
means anything (docs/PIVOT_V3.md Stage 6).
"""

from __future__ import annotations

import re

from functools import lru_cache
from dataclasses import dataclass
from datetime import datetime, timezone

from src.config import settings
from src.reasons import LOW_SCORE
from src.scorer.common import place_common_bullets
from src.scorer.grouped_lines import apply_grouped_lines
from src.scorer.keywords import Keyword, coverage_of, covered_by, fit_formula, norm, weight_of
from src.scorer import summary as summary_mod
from src.scorer.ordering import order_entries
from src.scorer.selector import (
    JDContext,
    entry_score,
    scale_similarity,
    Profile,
    SelectedEntry,
    gated_terms,
    select_top,
    select_entry_bullets,
    promote_missing_tools,
)


@lru_cache(maxsize=4096)
def _on_target(role: str, advert: str) -> bool:
    from src.target_jobs import kind

    return kind(role, advert, settings.get("target_jobs") or {}) is not None


def threshold_for(site: str | None, role: str | None = None, advert: str | None = None) -> float:
    """The apply bar for a job: ``scoring.target_apply_threshold`` for a role the operator is after
    (``src.target_jobs``) when that is lower, else the bar of its ``site``."""
    bar = _site_bar(site)
    target = settings.scoring.get("target_apply_threshold")
    if role and target is not None and float(target) < bar and _on_target(role, advert or ""):
        return float(target)
    return bar


def _site_bar(site: str | None) -> float:
    """ATS jobs use ``ats_poll.apply_threshold`` when set (#120), everything else
    ``scoring.apply_threshold``."""
    if site and site.startswith("ats:"):
        value = (settings.get("ats_poll") or {}).get("apply_threshold")
        if value is not None:
            return float(value)
    return float(settings.scoring.apply_threshold)


@dataclass
class SelectionResult:
    """Everything Layer 5 needs to build a selection_json, plus the scores."""

    apply: bool
    final_score: float
    fit: float
    success_prob: float
    #: Time since posting, banded. RECORDED, NOT SCORED (see module docstring).
    recency: float
    project_score: float
    #: Work entries then project entries, in render order.
    entries: list[SelectedEntry]
    work: list[SelectedEntry]
    projects: list[SelectedEntry]
    #: Weighted fraction of the JD checklist covered by the UNION of all entries.
    keyword_coverage: float
    #: The same for the first entry alone. This is the number the method actually
    #: grades on — "the first entry must tick every box by itself" — because a
    #: token in the last bullet of the last entry is a token nobody read.
    lead_entry_coverage: float
    jd_keywords: tuple[Keyword, ...] = ()
    reason_category: str | None = None
    #: Mean over required keywords of min(entries showing it, cap) / cap.
    keyword_repetition: float = 0.0
    #: The lead entry's fit part and the calibrated similarity inside it.
    lead_entry: float = 0.0
    similarity_scaled: float = 0.0
    #: The junior boost applied to final (1.0 when the role is not junior).
    junior_boost: float = 1.0
    #: The professional summary (#376), or None when it is off.
    summary: object | None = None


def page_order(entries: list[SelectedEntry]) -> list[SelectedEntry]:
    """The order the page prints (#375): the salaried job under Work Experience
    first, then everything else under Projects in ranked order."""
    job = [e for e in entries if e.kind == "work" and e.employment_type == "employment"]
    return job + [e for e in entries if e not in job]


def position_caps() -> list[int]:
    """Bullets per entry by page position (``selection.bullets.position_caps``):
    the salaried job first. Empty = off; past the list, its last value."""
    caps = getattr(settings.selection.bullets, "position_caps", None) or []
    return [int(c) for c in caps]


def _trim(se: SelectedEntry, cap: int, page: list[SelectedEntry],
          keywords: tuple[Keyword, ...]) -> None:
    """Cut ``se`` to ``cap`` bullets, never its first. Each cut takes the bullet
    whose loss the page feels least: the weight of asked keywords no other
    bullet on the page says, then the lower score, then the later one."""
    while len(se.bullets) > max(1, cap):
        others = [b.text for e in page if e is not se for b in e.bullets]
        best = None
        for i, b in enumerate(se.bullets[1:], start=1):
            rest = others + [x.text for x in se.bullets if x is not b]
            lost = covered_by(norm(b.text), keywords) - covered_by(norm(" \n ".join(rest)), keywords)
            key = (weight_of(lost, keywords), b.score, -i)
            if best is None or key < best[0]:
                best = (key, i)
        se.bullets.pop(best[1])
    said = covered_by(norm(" \n ".join(b.text for b in se.bullets)), keywords)
    se.covered = {t for t in se.covered if t in said}
    se.coverage = coverage_of(se.covered, keywords)


def apply_position_caps(entries: list[SelectedEntry], keywords: tuple[Keyword, ...]) -> None:
    caps = position_caps()
    if not caps:
        return
    for pos, se in enumerate(page_order(entries)):
        cap = caps[min(pos, len(caps) - 1)]
        se.cap = min(int(se.cap or cap), cap)
        _trim(se, se.cap, entries, keywords)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _unknown_recency(cfg) -> float:
    """Recency for a listing with NO timestamp of any kind.

    Not ``default``. ``default`` means "measured, and older than every band" —
    a verdict. This case has no measurement at all, and scoring an absence as
    though it were the worst observation penalises a job for its portal's
    metadata rather than for anything about the job. Absence of evidence is
    not evidence of staleness.

    So it scores neutral: the midpoint of the configured range, which is what
    an average posting would earn. ``scoring.recency_score.unknown`` overrides
    it; otherwise it is derived from the bands so that re-tuning them carries
    the neutral point along instead of stranding a stale literal.
    """
    configured = cfg.get("unknown")
    if configured is not None:
        return float(configured)
    scores = [float(b["score"]) for b in cfg.bands] + [float(cfg.default)]
    return (min(scores) + max(scores)) / 2.0


def recency_score(
    posted_at: datetime | None,
    now: datetime,
    *,
    scraped_at: datetime | None = None,
    window_hours: float | None = None,
) -> float:
    """Band the hours since posting into a recency score.

    Both the band edges and their scores come from
    ``scoring.recency_score.bands`` — they used to be hardcoded at 1/3/6/12
    hours here, which meant the bands could not be resized when the scrape
    window changed.

    **Undated listings.** LinkedIn supplies ``date_posted`` on 0.2% of
    listings (1 of 472, measured 2026-08-09) and it is currently the only
    enabled source, so "no timestamp" is the common path rather than the
    exception. Scoring those at ``default`` — the band meaning "older than
    every band we have" — was flatly wrong: JobSpy is asked for postings
    younger than ``scraper.hours_old``, so an undated listing is known to have
    been inside that window when it was scraped. Every job scored on the live
    run of 2026-08-09 reported recency 0.30 for this reason, and two of the
    seven (BCG X 0.465, Ecolab 0.437) would have crossed the 0.50 threshold
    without the penalty.

    ``scraped_at`` is what makes the inference sound, and it is used as a
    BOUND, not as a substitute posted_at: the listing appeared somewhere in
    ``[scraped_at - window, scraped_at]``, so its expected age now is
    ``(now - scraped_at) + window/2``. Taking the midpoint rather than either
    edge keeps this honest in both directions — a live run scores an undated
    job as roughly half a window old (0.60 on the configured bands) instead of
    0.30, while a backfill of a six-week-old row still lands in ``default``,
    because the elapsed term dominates. Substituting ``scraped_at`` outright
    would have driven every live job to 1.00 and matched 20 of 20 on a sample
    whose recorded verdict was 0 of 20 — saturation, not accuracy.

    With no timestamp of any kind, nothing is inferred and the job scores
    neutral (see :func:`_unknown_recency`) rather than being penalised for
    metadata its portal never supplied.
    """
    cfg = settings.scoring.recency_score
    now = _as_utc(now)

    if posted_at is not None:
        hours = (now - _as_utc(posted_at)).total_seconds() / 3600.0
    elif scraped_at is not None:
        window = (
            float(window_hours)
            if window_hours is not None
            else float(settings.scraper.hours_old.peak)
        )
        hours = (now - _as_utc(scraped_at)).total_seconds() / 3600.0 + window / 2.0
    else:
        return _unknown_recency(cfg)

    # Ascending by edge, so a mis-ordered config still behaves sanely.
    for band in sorted(cfg.bands, key=lambda b: float(b["under_hours"])):
        if hours < float(band["under_hours"]):
            return float(band["score"])
    return float(cfg.default)


def _title_words(words) -> re.Pattern | None:
    words = [w for w in (words or []) if w]
    return re.compile(r"\b(" + "|".join(words) + r")\b", re.I) if words else None


def is_junior_role(title: str | None, years: int | None, level: str | None) -> bool:
    """A role open to someone early in their career: no senior word in the
    title, and either 1 to ``max_years`` years asked, the parser's ``junior``
    level, or a junior word in the title. A role stating no years (0) is not
    junior on that alone: many senior adverts state none."""
    cfg = settings.scoring.junior_boost
    senior, junior = _title_words(cfg.get("senior_title")), _title_words(cfg.get("junior_title"))
    if senior and senior.search(title or ""):
        return False
    return (1 <= int(years or 0) <= int(cfg.max_years)
            or (level or "").lower() == "junior"
            or bool(junior and junior.search(title or "")))


def junior_multiplier(jd: JDContext) -> float:
    """``scoring.junior_boost.multiplier`` for a junior role, else 1. Applied to
    final like the applicant multiplier, so it changes no resume."""
    if is_junior_role(jd.title, jd.years_required, jd.role_level):
        return float(settings.scoring.junior_boost.multiplier)
    return 1.0


def is_ats(site: str | None) -> bool:
    return bool(site and site.startswith("ats:"))


def success_multiplier(jd: JDContext, now: datetime) -> float:
    """success_prob for one job: the applicant count, or for an ATS job (whose
    board publishes none) the posting's age, on the same 1.5 -> 0.5 scale."""
    if is_ats(getattr(jd, "site", None)):
        return recency_multiplier(jd.posted_at, now)
    return applicant_multiplier(jd.applicants_count)


def recency_multiplier(posted_at: datetime | None, now: datetime) -> float:
    """An ATS job's stand-in for the applicant multiplier: how recently it was posted.

    ``ats_poll.recency_multiplier.points`` are ``[hours_since_posting,
    multiplier]`` pairs, interpolated linearly and flat beyond both ends:
    1.5 in the first hour (like 24 or fewer applicants), sliding to 1.3 at 6 h,
    1.0 at two days (like 100 applicants) and 0.5 at seven days, the age
    cutoff (like 200+).
    Undated postings get ``undated`` (neutral), as a missing applicant count
    does. Measured when the job is scored, so a job loses value while it waits.
    """
    cfg = (settings.get("ats_poll") or {}).get("recency_multiplier") or {}
    points = [(float(h), float(m)) for h, m in (cfg.get("points") or
              [[1, 1.5], [6, 1.3], [48, 1.0], [168, 0.5]])]
    if posted_at is None:
        return float(cfg.get("undated", 1.0))
    hours = max(0.0, (now - posted_at).total_seconds() / 3600)
    if hours <= points[0][0]:
        return points[0][1]
    for (h0, m0), (h1, m1) in zip(points, points[1:]):
        if hours <= h1:
            return m0 + (m1 - m0) * (hours - h0) / (h1 - h0)
    return points[-1][1]


def applicant_multiplier(count: int | None) -> float:
    """Boost an early posting, penalise a crowded one: ``max`` -> 1.0 -> ``min``.

    Linear in LinkedIn's applicant count between three anchors from
    ``scoring.success_prob``: at or below ``boost_full_at`` the full boost, at
    ``neutral_at`` exactly 1.0, at or above ``penalty_full_at`` the full penalty.
    No count at all -- a non-LinkedIn portal, a page without the caption, a row
    from before capture existed -- is ``unknown`` (neutral), because an absent
    measurement is not a crowded posting.
    """
    cfg = settings.scoring.success_prob
    if count is None:
        return float(cfg.unknown)
    hi, lo = float(cfg.max), float(cfg.min)
    start, mid, end = int(cfg.boost_full_at), int(cfg.neutral_at), int(cfg.penalty_full_at)
    if count <= start:
        return hi
    if count >= end:
        return lo
    if count <= mid:
        return hi - (hi - 1.0) * (count - start) / (mid - start)
    return 1.0 - (1.0 - lo) * (count - mid) / (end - mid)


def lead_entry_score(lead: SelectedEntry | None, keywords: tuple[Keyword, ...] = ()) -> tuple[float, float]:
    """``(lead_entry, similarity_scaled)`` for the entry heading the page.

    The same ``entry_score`` that ranked it (#31), so the entry chosen to lead is
    the one fit grades best. Under weighted_count its coverage also counts how
    many skills it shows (:func:`count_blend`); the ranking is left as it was."""
    if lead is None:
        return 0.0, 0.0
    sim = scale_similarity(float(lead.similarity))
    coverage = float(lead.coverage)
    if fit_formula() == "weighted_count":
        coverage = count_blend(coverage, matched_units(lead.covered, keywords))
    return entry_score(float(lead.similarity), coverage), sim


def matched_units(covered: set[str], keywords: tuple[Keyword, ...]) -> float:
    """How many skills ``covered`` matches, each counted at its ``unit``."""
    return sum(k.unit for k in keywords if k.token in covered)


def count_blend(share: float, matched: float) -> float:
    """weighted_count (#101): half how much of what the advert asks you have,
    half how many of its skills you have, counted up to ``count_cap`` (25: 8%
    of 1,433 past jobs reach it). Every matched skill counts 1 here, whatever
    its kind or type, so nothing is marked down; the weights act in ``share``."""
    wc = settings.scoring.fit.weighted_count
    c, cap = float(wc.count_weight), float(wc.count_cap)
    return (1 - c) * share + c * min(float(matched), cap) / cap


def weighted_repetition(entries: list[SelectedEntry], keywords: tuple[Keyword, ...]) -> tuple[float, float]:
    """``(share, count)`` of :func:`repetition_score` with each required skill
    weighted: the share is the weighted average depth, the count the sum of
    depths (a skill shown in ``repetition_cap`` entries counts 1)."""
    cap = max(1, int(settings.scoring.fit.repetition_cap))
    required = [k for k in keywords if k.required] or list(keywords)
    total = sum(k.weight for k in required)
    if total <= 0:
        return 0.0, 0.0
    depth = {k.token: min(sum(1 for e in entries if k.token in e.covered), cap) / cap for k in required}
    return (sum(k.weight * depth[k.token] for k in required) / total,
            sum(k.unit * depth[k.token] for k in required))


def repetition_score(entries: list[SelectedEntry], keywords: tuple[Keyword, ...]) -> float:
    """How many roles on the page show each REQUIRED keyword of the JD.

    A required skill demonstrated in three roles is stronger evidence than the
    same skill in one. Per required keyword: ``min(entries showing it, cap) /
    cap``, averaged over ALL required keywords -- one the page does not show
    counts 0. With no required keywords in the checklist, every keyword stands in.

    It used to average over the COVERED keywords only, which saturated: the
    common ones (Python, SQL, Git) sit in nearly every entry, so repetition read
    ~0.92 on every job and added a near-constant 0.11. On 2026-10-04 a Snowflake
    Engineer advert missing Snowflake, PySpark and dbt still scored 0.917.
    Counting the misses makes this track how many of the advert's requirements
    the page shows AND how deeply.

    ``entry.covered`` is what that entry's SELECTED bullets were credited with,
    so a filler word held by ``capped_keywords`` stops counting here exactly
    where it stops counting for coverage.
    """
    cap = max(1, int(settings.scoring.fit.repetition_cap))
    required = {k.token for k in keywords if k.required} or {
        k.token for k in keywords
    }
    if not required:
        return 0.0
    return sum(
        min(sum(1 for e in entries if t in e.covered), cap) / cap for t in required
    ) / len(required)


def evaluate(
    profile: Profile,
    jd: JDContext,
    *,
    keywords: tuple[Keyword, ...] = (),
    now: datetime | None = None,
    threshold: float | None = None,
) -> SelectionResult:
    """Score one job against the profile and decide build-or-skip.
    ``threshold`` defaults to ``scoring.apply_threshold``."""
    now = now or datetime.now(timezone.utc)

    # One pool, one ranking (v3.4). Work, freelance and projects are scored the
    # same way and compete for the same `selection.top_n` slots -- which is what
    # the merged section already renders. No per-kind threshold decides who gets
    # on the page, because a threshold is a percentile of a distribution that
    # stops existing whenever the formula moves. `select_top` guarantees the
    # salaried job a slot; `order_entries` guarantees it position 1 or 2.
    entries = order_entries(select_top(profile, jd, keywords, now=now))
    work = [e for e in entries if e.kind != "project"]
    projects = [e for e in entries if e.kind == "project"]

    # The cross-entry keyword ceiling applies to what actually RENDERS, so it runs
    # here rather than inside scoring: entries were ranked on their own merits,
    # and only now is it known which ones survived and in what order. Re-selecting
    # in render order means the best-placed entry keeps a contested keyword and
    # later entries give it up.
    kw_cap = int(getattr(settings.selection.bullets, "max_keyword_renders", 0) or 0)
    if kw_cap or gated_terms():
        by_id = {e.id: e for e in (*profile.work, *profile.projects)}
        kw_ledger: dict[str, int] = {}
        # Page-level ledger for the gated families (AI coding assistants): once one
        # entry renders that line, no later entry may repeat it.
        gated_ledger: list[str] = []
        rebuilt: list[SelectedEntry] = []
        for se in entries:
            cand = by_id.get(se.id)
            if cand is None:
                rebuilt.append(se)
                continue
            fresh = select_entry_bullets(
                cand, jd, keywords, now=now, rendered_keywords=kw_ledger,
                rendered_gated=gated_ledger,
            )
            # Keep the ranking decided above; only the bullets are re-picked.
            fresh.score, fresh.similarity = se.score, se.similarity
            rebuilt.append(fresh)
        entries = rebuilt
        work = [e for e in entries if e.kind != "project"]
        projects = [e for e in entries if e.kind == "project"]

    # Common bullets (#30) go on last, once every entry has chosen its own: placed
    # any earlier, one could claim a generic keyword and bar a project bullet that
    # carries it alongside keywords nothing else on the entry says.
    place_common_bullets(entries, profile.common, keywords, jd)
    # A required tool the resume never shows, though a shown entry proves it,
    # displaces a bullet carrying no tool (#190).
    promote_missing_tools(entries, profile, keywords)
    # Bullets per entry by page position (#375, operator 2026-12-22: 6 / 4 / 3),
    # before fit, so the score grades what the page prints.
    apply_position_caps(entries, keywords)

    # The entry that leads the page is graded in fit (lead_entry_score below),
    # whatever its kind. It used to be salaried employment only, but a project led
    # 70 of 84 stored resumes (2026-10-04): fit was graded on an entry sitting
    # second or lower while the one a recruiter reads first went uncounted.
    # order_entries sorts by score and only ever promotes the job to position 2,
    # so entries[0] is also the best-scoring entry of any kind.
    # Reported for the logs only; it no longer enters the score (the lead entry
    # already is the best project whenever a project leads).
    best_project = max((e.score for e in projects), default=0.0)

    # The union of the per-entry covered sets, not a re-scan of the text: an
    # entry's set is by construction exactly what its SELECTED bullets hit, and
    # re-deriving it here would be a second definition of "covered" to keep in
    # step with the first.
    union: set[str] = set().union(*(e.covered for e in entries)) if entries else set()
    keyword_coverage = coverage_of(union, keywords)
    lead_entry_coverage = entries[0].coverage if entries else 0.0

    fit_cfg = settings.scoring.fit
    lead_entry, similarity_scaled = lead_entry_score(entries[0] if entries else None, keywords)
    if fit_formula() == "weighted_count":
        # keyword_coverage stays the plain weighted share, for display; the
        # count half enters fit only.
        coverage_term = count_blend(keyword_coverage, matched_units(union, keywords))
        keyword_repetition = count_blend(*weighted_repetition(entries, keywords))
    else:
        coverage_term = keyword_coverage
        keyword_repetition = repetition_score(entries, keywords)
    fit = (
        fit_cfg.lead_entry * lead_entry
        + fit_cfg.keyword_coverage * coverage_term
        + fit_cfg.keyword_repetition * keyword_repetition
    )

    # Recorded for every job, never scored.
    recency = recency_score(
        jd.posted_at,
        now,
        scraped_at=jd.scraped_at,
        window_hours=jd.scrape_window_hours,
    )
    success_prob = success_multiplier(jd, now)

    junior = junior_multiplier(jd)
    final_score = min(float(settings.scoring.final.max_score), fit * success_prob * junior)

    bar = float(settings.scoring.apply_threshold) if threshold is None else threshold
    apply = final_score >= bar
    # Grouped keyword lines (#138) go on after fit is fixed: they change what the
    # page prints, never the score or the verdict.
    apply_grouped_lines(entries, profile, keywords)
    # A grouped line may take one slot past its entry's cap; the position caps
    # are a hard limit on the page.
    for se in entries:
        if position_caps():
            _trim(se, se.cap, entries, keywords)

    # The professional summary (#376) is built on the final page, so its one
    # built line catches only what the bullets still miss. Its keywords count
    # toward coverage (operator 2026-12-21: the summary is counted in fit).
    summary = None
    if summary_mod.enabled() and getattr(profile, "summary", None) is not None:
        by_id = {e.id: e for e in (*profile.work, *profile.projects)}
        order = page_order(entries)
        summary = summary_mod.build_summary(
            profile.summary, keywords,
            [[b.text for b in e.bullets] for e in order],
            [(e.id, getattr(by_id.get(e.id), "lines", None)) for e in order],
            advert_title=getattr(jd, "title", None),
        )
        if bool(getattr(settings.selection.summary, "count_in_fit", False)):
            said = covered_by(norm(summary.text()), keywords)
            union = set().union(*(e.covered for e in entries)) | said if entries else said
            keyword_coverage = coverage_of(union, keywords)
            if fit_formula() == "weighted_count":
                coverage_term = count_blend(keyword_coverage, matched_units(union, keywords))
            else:
                coverage_term = keyword_coverage
            fit = (
                fit_cfg.lead_entry * lead_entry
                + fit_cfg.keyword_coverage * coverage_term
                + fit_cfg.keyword_repetition * keyword_repetition
            )
            final_score = min(float(settings.scoring.final.max_score), fit * success_prob * junior)
            apply = final_score >= bar

    return SelectionResult(
        apply=apply,
        final_score=final_score,
        fit=fit,
        success_prob=success_prob,
        junior_boost=junior,
        summary=summary,
        recency=recency,
        project_score=best_project,
        entries=entries,
        work=work,
        projects=projects,
        keyword_coverage=keyword_coverage,
        lead_entry_coverage=lead_entry_coverage,
        keyword_repetition=keyword_repetition,
        lead_entry=lead_entry,
        similarity_scaled=similarity_scaled,
        jd_keywords=keywords,
        reason_category=None if apply else LOW_SCORE,
    )
