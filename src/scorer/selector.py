"""Layer 4 — pure selection functions (entries and their bullets).

Selection is deterministic: no LLM anywhere in this module. Every tunable comes
from ``config.selection``; nothing is hardcoded. Inputs are in-memory candidate
dataclasses with embeddings already attached by the master-profile rebuild, so
these functions unit-test exhaustively against synthetic profiles with no DB, no
model and no network.

WHAT CHANGED IN v3, and why
---------------------------
The old template had a Skills section and a profile Summary, so this module also
picked a summary from a pool and ranked the skills pool. The Headless template has
neither. A qualification now counts only when it is written *inside a bullet*, so
bullet selection stopped being "top 3 by cosine" and became a coverage problem:

    Pick the bullets that, together, cover the most of what this JD asks for.

That is a set-cover, solved by a beam search over bullet sets.

The covered set resets for EVERY entry (docs/PIVOT_V3.md D5a). Coverage is not rationed
across entries: the method grades the first entry on whether it clears the whole
checklist alone, so a keyword the first entry used must remain available to the
second. Repetition across entries is expected; only within one entry is it waste.

WHAT CHANGED IN v3.3
--------------------
Two changes, and the second is what the first paid for.

  1. The render set now comes from the LEAD BLOCK ALONE; only ``extra_bullets``
     pool across every block of the entry.
  2. Repetition inside an entry became a flat rule: a bullet that restates an
     already-covered keyword is never selected.

Every earlier version pooled render bullets across all blocks, which pulled the
extractor's three re-wordings of one accomplishment into a single entry and left
this module refereeing between them — with a squared repeat penalty, an
affordability ratio, two lexical near-duplicate tests, a cross-entry family
ceiling and a unique-source rule for extras. All of it is gone. The duplicates
came from the pooling, and the re-extract rewrote every ``extra`` as a
single-subject sentence carrying one or two keywords, so the flat ban costs no
coverage. ``max_keyword_renders`` survives as the one cross-entry ceiling, for
the filler words in ``capped_keywords`` only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import structlog

from src.config import settings
from src.llm.schemas import JDParsed
from src.scorer.embeddings import Vector, add, cosine, embed_batch
from src.scorer.keywords import (
    Keyword, covered_by, coverage_of, hit, literal_hit, norm, term_type, weight_of,
)
from src.scorer.qualifications import canonical_covered, canonical_overlap

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Input candidates (embeddings pre-computed by the rebuild)
# ---------------------------------------------------------------------------


@dataclass
class BulletCand:
    id: str
    text: str
    embedding: Vector
    block_id: str = ""
    role: str = ""
    is_summary: bool = False
    is_extra: bool = False
    #: ``norm(text)``, computed once at load. The greedy tests every remaining
    #: bullet against every keyword on every iteration, so re-normalising inside
    #: the loop would dominate the cost.
    norm_text: str = ""

    def __post_init__(self) -> None:
        if not self.norm_text:
            self.norm_text = norm(self.text)
        from src.state import registry

        registry.remember_profile_text(self.text)


@dataclass
class RoleBlockCand:
    block_id: str
    role: str
    role_fit: str
    entry_header: str
    entry_dates: str
    checklist: tuple[str, ...]
    title_aliases: list[str]
    alias_embeddings: list[Vector]
    bullets: list[BulletCand]


@dataclass
class EntryCand:
    """A work entry or a project. They render identically, so they select
    identically — the only differences are the tenure cap and the header's right
    slot (dates for work, a repo URL for projects)."""

    id: str
    kind: str  # "work" | "project"
    label: str  # company, or project name
    blocks: list[RoleBlockCand]
    link: str = ""
    actual_title: str = ""
    safe_title_aliases: list[str] = field(default_factory=list)
    start_date: str = ""
    end_date: str = ""
    #: "employment" | "freelance" — see MasterProfile.WorkExperience. Freelance
    #: entries render under Work History but are selected on merit, like projects.
    employment_type: str = "employment"
    #: The entry's ``keyword_lines`` (a ``KeywordLines`` model) or None: the
    #: material for grouped keyword lines (#138, ``src.scorer.grouped_lines``).
    lines: Any = None


@dataclass
class SkillCand:
    skill: str
    embedding: Vector


@dataclass
class CommonCand:
    """A ``common_bullets`` entry (#30): placed by :mod:`src.scorer.common` after
    every entry has chosen its own bullets, never inside the per-entry search."""

    id: str
    families: tuple[str, ...]
    text: str
    #: ``(family, trigger)`` for every family this bullet covers.
    triggers: tuple[tuple[str, str], ...]
    #: Entries this claim is evidence of; empty means any entry may host it.
    hosts: tuple[str, ...] = ()
    #: Lead-block roles this variant is worded for; empty means any role.
    roles: tuple[str, ...] = ()
    gated: bool = False
    norm_text: str = ""

    def __post_init__(self) -> None:
        if not self.norm_text:
            self.norm_text = norm(self.text)
        from src.state import registry

        registry.remember_profile_text(self.text)


@dataclass
class Profile:
    work: list[EntryCand]
    projects: list[EntryCand]
    skills: list[SkillCand]
    common: list[CommonCand] = field(default_factory=list)
    #: ``master_profile.SummarySpec`` or None: the professional summary (#376).
    summary: Any = None


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------


@dataclass
class SelectedBullet:
    id: str
    text: str
    score: float  # cosine vs vec_match — ordering and logging only
    is_summary: bool = False
    #: What THIS bullet added to the entry's covered set. Makes a greedy run
    #: auditable after the fact: `python -m src.cli.inspect` can show why each
    #: bullet earned its slot.
    new_keywords: list[str] = field(default_factory=list)
    #: Which phase earned this slot — "jd" (this JD asked for it) or
    #: "qualification" (the title's standing checklist did). A phase-2 bullet can
    #: legitimately have an empty ``new_keywords``, so without this the audit trail
    #: cannot tell "covered nothing" from "covered nothing THIS JD named".
    via: str = "jd"
    #: Canonical tokens this bullet added, for phase-2 bullets. Empty for phase 1.
    new_canonical: list[str] = field(default_factory=list)


@dataclass
class SelectedEntry:
    id: str
    kind: str
    block_id: str
    label: str
    header_left: str
    header_right: str
    bullets: list[SelectedBullet]
    covered: set[str]
    coverage: float
    similarity: float
    score: float
    cap: int
    #: URL for the right slot, or "". Separate from ``header_right`` so the text
    #: and the link can be rendered independently.
    header_link: str = ""
    #: URL shown right after the title, left of the tab, or "": a freelance
    #: entry's live client site ("View the Work", #141).
    left_link: str = ""
    title_alias: str = ""
    link: str = ""
    end_date: str = ""
    #: Carried through from :class:`EntryCand` — "employment" | "freelance", and
    #: left at "employment" for projects, which have no such attribute. Ordering
    #: needs it: ``kind`` cannot tell a salaried job from a freelance gig, since
    #: both load as ``kind="work"``.
    employment_type: str = "employment"


@dataclass(frozen=True)
class JDContext:
    vec_role: Vector
    vec_match: Vector
    role_category: str | None
    role_level: str | None
    posted_at: datetime | None
    scraped_at: datetime | None
    scrape_window_hours: float | None
    #: LinkedIn's applicant count at scrape time (None when the portal shows
    #: none). Drives success_prob; see apply_decision.applicant_multiplier.
    applicants_count: int | None = None
    #: The advert asks for AI-assisted development in generic terms (see
    #: ``ai_tooling_asked``). Opens the AI-tooling gate alongside a literal tool
    #: name in the checklist.
    ai_tooling_asked: bool = False
    #: The advert's title and stated years (0 = none stated), for the junior
    #: boost (apply_decision.junior_multiplier).
    title: str | None = None
    years_required: int | None = None
    #: Where the job came from (``all_jobs.site``). ATS jobs have no applicant
    #: count, so their success_prob comes from the posting's age instead.
    site: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def scale_similarity(similarity: float) -> float:
    """Map raw cosine onto its measured range: ``low`` -> 0, ``high`` -> 1, clamped.

    Bullet-vs-JD cosine lives in a narrow band (0.22-0.40 for 90% of jobs), so a
    weight on the raw number buys almost no influence. Calibrating first makes
    the weight mean what it says.
    """
    cfg = settings.scoring.fit.similarity_scale
    low, high = float(cfg.low), float(cfg.high)
    if high <= low:
        return 0.0
    return min(1.0, max(0.0, (similarity - low) / (high - low)))


def entry_score(similarity: float, coverage: float) -> float:
    """How well one entry answers the JD, as fit grades the lead entry (#31).

    Decides which selected entry LEADS the page (``ordering.order_entries``) and
    grades that lead inside fit. They used to differ: ordering took RAW similarity,
    which barely varies (0.22-0.40), so it ranked by coverage alone, while fit
    took CALIBRATED similarity. An entry that gained keywords then took the
    lead from a closer kind of work and fit dropped -- measured on 62 of 648
    re-scored jobs, e.g. an iOS advert led by a bookshop web app instead of
    the React Native app (fit 0.241 -> 0.136). One formula means "best entry"
    is the same thing for the page order and for the score. Which entries make
    the page at all is still coverage-led (``score_entry``).
    """
    w = settings.scoring.fit.lead_entry_weights
    return float(w.similarity) * scale_similarity(similarity) + float(w.coverage) * coverage


def bullet_cap(entry: EntryCand, now: datetime) -> int:
    """How many bullets this entry may show.

    No tenure scaling: a four-month job and a three-year job get the same ceiling,
    because what an entry covers decides its length, not how long it lasted.

    Projects take a lower cap than work. Measured on a real run (v3.1): every
    project ran to the full 8 while the jobs stopped at 4-6, because a project's
    pooled blocks carry more near-equivalent material -- so the cap, not coverage,
    was setting project length, and the last slots filled with restatement. A job
    is what a recruiter reads; a project is supporting evidence, and 5 is where it
    stops earning its space.
    """
    cfg = settings.selection.bullets
    if entry.kind == "project":
        return int(cfg.project_cap)
    return int(cfg.max_cap)


def max_extras() -> int:
    """``selection.bullets.max_extras``: extras an entry may show beyond which only
    a new tool earns another (#137). 0 means no limit."""
    return int(getattr(settings.selection.bullets, "max_extras", 0) or 0)


def adds_tool(tokens) -> bool:
    """True when any keyword in ``tokens`` names a tool (Docker, PySpark, AWS S3),
    not a method, concept or soft skill (#137)."""
    return any(term_type(t) == "tool" for t in tokens)


def gated_terms() -> tuple[str, ...]:
    """Terms whose bullets may render ONLY when the advert names them.

    One family needs this today: the AI coding assistants (Claude Code, Codex,
    Cursor, Copilot, MCP). They are true of nearly every repo, so they sit in most
    recovery pools and phase 2 kept pulling them onto pages for adverts that never
    mentioned AI tooling at all — where the line says nothing about the operator's
    engineering and invites a question the advert never asked. Empty list disables
    the rule entirely.
    """
    raw = getattr(settings.selection.bullets, "jd_gated_terms", None) or ()
    return tuple(str(t) for t in raw)


#: Pseudo-keyword a gated (AI-tooling) bullet covers when the advert asks for AI
#: tooling. Selection-only: it is stripped from the entry's reported coverage.
AI_TOOLING_ASK = "AI-assisted development (asked)"


def gate_openers() -> tuple[str, ...]:
    """Generic phrases that mean "use AI coding tools" without naming one."""
    raw = getattr(settings.selection.bullets, "jd_gate_openers", None) or ()
    return tuple(str(t) for t in raw)


def ai_tooling_asked(*texts: str | None) -> bool:
    """Does the advert ask for AI-assisted development, in any wording?

    The gate on the AI-tooling bullets used to open only for a literal tool name
    in the skill checklist. Adverts usually ask generically -- "AI-assisted
    development tools, prompt engineering, or LLM-driven pipelines" -- and the
    parser can summarise that away entirely ("Incorporate AI best practices";
    #21, Wissen, 2026-10-04). So both the tool names and the generic openers are
    matched LITERALLY against the raw advert text and the parsed fields. A bare
    "AI" is deliberately not an opener: most adverts saying it mean AI/ML work.
    """
    terms = (*gated_terms(), *gate_openers())
    if not terms:
        return False
    # Stored adverts are markdown with escaped punctuation ("AI\\-assisted");
    # unescape before folding, and collapse the runs of spaces ``norm`` leaves,
    # or a hyphenated phrase never matches its own advert.
    raw = " ".join(t for t in texts if t).replace("\\", "")
    text = " ".join(norm(raw).split())
    return any(literal_hit(" ".join(norm(t).split()), text) for t in terms)


def capped_terms() -> tuple[str, ...]:
    """Keywords held to ``max_keyword_renders`` entries per page.

    Only filler words a recruiter reads as padding when repeated ("Agile"). A real
    skill shown in several roles is stronger evidence, so it is never capped
    (issue #14 -- the ceiling used to apply to every keyword).
    """
    raw = getattr(settings.selection.bullets, "capped_keywords", None) or ()
    return tuple(str(t) for t in raw)


def is_gated(norm_text: str, terms: tuple[str, ...] = ()) -> bool:
    """Does this bullet belong to a gated family?"""
    terms = terms or gated_terms()
    return any(hit(t, norm_text) for t in terms)


def _proven_by_gated(token: str, terms: tuple[str, ...] = ()) -> bool:
    """Is ``token`` a skill the gated tools prove ("AI-assisted development",
    whose family lists Claude Code, Cursor, Copilot; #191)? The AI-tooling
    line answers that ask, so it is credited with it."""
    from src.scorer.keywords import match_keys, phrase_key

    keys = match_keys(token)
    return any(phrase_key(t) in keys for t in (terms or gated_terms()))


def jd_wants_gated(keywords: tuple[Keyword, ...], terms: tuple[str, ...] = ()) -> bool:
    """Did the ADVERT name one of the gated terms? Checked against the checklist,
    not the body: the checklist is what the advert asks a candidate to have."""
    terms = terms or gated_terms()
    if not terms:
        return False
    return any(hit(t, norm(k.token)) for k in keywords for t in terms)


def _render_set(block: RoleBlockCand) -> list[BulletCand]:
    """The block's AUDITED bullets — its recovery pool is not part of what it is."""
    return [b for b in block.bullets if not b.is_extra]


def block_coverage(
    block: RoleBlockCand, keywords: tuple[Keyword, ...]
) -> tuple[float, float, set[str]]:
    """What this block's render set covers of the JD checklist.

    Returns ``(total_weight, required_weight, tokens)``. Keywords only — the
    comparison is between the checklist and the tokens the block's sentences
    literally contain, never between embeddings of whole bullets. A bullet's
    embedding measures topical mood; a recruiter's checklist is answered by words
    that are either written down or are not.

    Render set only. ``extra_bullets`` are a recovery pool the ENTRY may reach into
    once a lead is chosen — they belong to no block's identity, and counting them
    would let a block win the lead on material it would not render.
    """
    hits: set[str] = set()
    for b in _render_set(block):
        hits |= covered_by(b.norm_text, keywords)
    required = {k.token for k in keywords if k.required}
    return weight_of(hits, keywords), weight_of(hits & required, keywords), hits


def lead_block(
    entry: EntryCand, jd: JDContext, keywords: tuple[Keyword, ...] = ()
) -> RoleBlockCand:
    """The block that supplies the render set, the header, the dates and the title.

    Chosen on WHAT ITS BULLETS COVER of this JD's checklist — not on its title
    aliases (v3.3). An alias list is an arbitrary label the extractor attached to a
    block; two blocks of one project can carry near-identical alias lists, and a
    project needs no title at all, since the entry line shows the project's name.
    Picking the lead by alias cosine meant a label decided which bullets a
    recruiter reads, which is backwards: the block that can answer this advert is
    the one whose sentences contain the answers.

    ``lead = w_keywords * keyword_score + w_similarity * cosine``

    Keywords carry the weight (0.75 by default) because that is what a screen
    grades; cosine keeps a real minority share (0.25) because keywords alone cannot tell
    that a block is the same KIND of work — the "hot dog" failure — and two blocks
    of one entry routinely cover the same checklist tokens, where the embedding is
    the only thing left that can separate them.

    ``keyword_score`` is the mean of two ratios, both in [0, 1]:

      * what fraction of the whole checklist's weight the render set covers
      * what fraction of the REQUIRED half it covers — three required beats six
        nice-to-haves at the same total, because that is how a screen reads

    ``cosine`` is the render set's mean similarity to the JD. ``extra_bullets``
    enter neither term: a block cannot win the lead on material it would not
    render. ``primary`` breaks an exact tie — an adjacent block is, by the
    extractor's own admission, a stretch.

    With no checklist (a JD that parsed to nothing) both ratios are 0 for every
    block and the cosine share decides alone, which is the right degradation.
    """
    cfg = settings.selection.entry
    w_kw = float(getattr(cfg, "lead_weight_keywords", 0.75))
    w_sim = float(getattr(cfg, "lead_weight_similarity", 0.25))
    total_w = weight_of({k.token for k in keywords}, keywords)
    required_w = weight_of(
        {k.token for k in keywords if k.required}, keywords
    )

    def key(rb: RoleBlockCand) -> tuple[float, bool]:
        total, required, _ = block_coverage(rb, keywords)
        ratios = [total / total_w if total_w else 0.0,
                  required / required_w if required_w else 0.0]
        bullets = _render_set(rb)
        sim = (
            sum(cosine(b.embedding, jd.vec_match) for b in bullets) / len(bullets)
            if bullets else 0.0
        )
        score = w_kw * (sum(ratios) / len(ratios)) + w_sim * sim
        return (round(score, 9), rb.role_fit == "primary")

    return max(entry.blocks, key=key)


def _entry_pool(entry: EntryCand, lead_id: str = "") -> list[BulletCand]:
    """What this entry may choose from: the LEAD block's render set, plus every
    block's recovery pool.

    The two halves are pooled differently on purpose (v3.3).

    The render set is the extractor's authored entry — ordered, density-checked,
    written so those bullets read as one job aimed at one title family. Taking
    render bullets from several blocks at once mixed three such authored sets into
    one entry and produced the restatement this module spent four rules chasing:
    the extractor writes each accomplishment "re-worded in every block it honestly
    serves", so the same claim exists three times under three ids, and keyword
    arithmetic cannot see that they are the same sentence. Confining the render
    set to the lead block removes the duplicates at the source rather than
    detecting them afterwards.

    ``extra_bullets`` still pool across every block, because that is what the
    recovery pool is for: a keyword the lead block's checklist happens not to name
    (Docker under a `data` block, SQL under a `devops` one) must stay reachable,
    or it is unrecoverable at selection time. Since the re-extract, an extra is a
    single-subject sentence carrying one or two keywords, so pooling them adds
    coverage without adding restatement.

    The text dedup stays: the same wording can appear in two blocks' recovery
    pools under different ids, and the floor fills its last slots by cosine, which
    would otherwise pick the twin of a bullet already on the page.
    """
    seen_ids: set[str] = set()
    seen_text: set[str] = set()
    pool: list[BulletCand] = []
    blocks = sorted(entry.blocks, key=lambda rb: rb.block_id != lead_id)
    for rb in blocks:
        for b in rb.bullets:
            if b.id in seen_ids:
                continue
            # Off-lead blocks contribute their recovery pool only.
            if b.is_extra is False and lead_id and rb.block_id != lead_id:
                continue
            key = _text_key(b.norm_text)
            if key in seen_text:
                continue
            seen_ids.add(b.id)
            seen_text.add(key)
            pool.append(b)
    return pool


def _text_key(norm_text: str) -> str:
    """Collapse whitespace so trivially-reflowed duplicates compare equal."""
    return " ".join(norm_text.split())


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _short_month(value: str) -> str:
    """``"2025-06"`` -> ``"Jun 2025"``; ``"present"`` -> ``"Present"``; else ``""``."""
    value = str(value or "").strip()
    if value.lower() in ("present", "current"):
        return "Present"
    m = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-\d{1,2})?", value)
    if not m or not 1 <= int(m.group(2)) <= 12:
        return ""
    return f"{_MONTHS[int(m.group(2)) - 1]} {m.group(1)}"


def short_period(start: str, end: str) -> str:
    """A date range as a recruiter scans it: ``"Jun 2025 – Present"`` (#141).

    Returns ``""`` when either end can't be read, so the caller can fall back to
    the block's hand-written ``entry_dates``.
    """
    a, b = _short_month(start), _short_month(end)
    return f"{a} – {b}" if a and b else ""


def _header_right(entry: EntryCand, block: RoleBlockCand) -> tuple[str, str]:
    """What sits right of the tab, as ``(text, link)``.

    Three cases, deliberately different, because the slot answers a different
    question for each:

    * **Salaried employment** — dates, and nothing else. There is no public
      artifact to show: the work belongs to the employer. Dates are the thing a
      recruiter checks, so they come short (``Jun 2025 – Present``, #141), built
      from the entry's own dates; ``entry_dates`` is the fallback.
    * **Freelance** — one shared period (``Nov 2024 – Jun 2025``), the same on
      every freelance entry (#140, #141): the whole freelance stretch up to the
      salaried job, so the timeline reads continuously and no gig's two-month
      span invites the wrong question. Its link moves beside the title; see
      :func:`_header_left_link`.
    * **Project** — the link alone. Projects carry no dates by the method.

    The link prefers a live demo over a repo: a recruiter with twenty seconds
    opens a working site, not a source tree. ``entry.link`` holds the demo where
    one exists and falls back to the repo where it does not.
    """
    if entry.kind != "work":
        return "", entry.link
    if entry.employment_type == "freelance":
        cfg = settings.selection.freelance
        return short_period(cfg.period_start, cfg.period_end), ""
    return short_period(entry.start_date, entry.end_date) or block.entry_dates, ""


def _header_left_link(entry: EntryCand) -> str:
    """The link shown right after a freelance entry's title, or ``""`` (#141).

    A freelance entry links to the client's real, live site ("View the Work"). One
    with no live site shows no link: a repo is not the delivered work, and the
    freelance line has no "View Code" form.
    """
    if entry.kind != "work" or entry.employment_type != "freelance":
        return ""
    link = entry.link or ""
    if not link.startswith(("http://", "https://")):
        return ""
    host = link.split("//", 1)[-1].split("/", 1)[0].lower()
    code_hosts = getattr(settings.endpoint.render, "code_hosts", None) or ()
    return "" if any(h in host for h in code_hosts) else link


def _relevance(block_scores: dict[str, float], lead_id: str, block_id: str) -> float:
    """How much an off-role EXTRA's coverage gain counts.

    1.0 for the lead block. For any other block, what its render set covers of this
    JD relative to what the lead's covers — so an extra from a barely-related block
    must cover something genuinely unclaimed to beat an on-role one, but is never
    excluded outright. Excluding it wholesale (a hard floor) would drop keywords the
    operator really has, which is the more expensive mistake: not having a keyword
    costs the match, repeating one costs a line.

    Measured on the same signal the lead is chosen with (v3.3). It used to be alias
    cosine, which made a label decide how much a sentence counted for.
    """
    if block_id == lead_id:
        return 1.0
    cfg = settings.selection.entry
    if not cfg.off_role_scaling:
        return 1.0
    lead = block_scores.get(lead_id, 0.0)
    if lead <= 0:
        return 1.0
    return max(float(cfg.off_role_floor), min(1.0, block_scores.get(block_id, 0.0) / lead))


# ---------------------------------------------------------------------------
# Bullet selection — the greedy set-cover
# ---------------------------------------------------------------------------


def select_entry_bullets(
    entry: EntryCand,
    jd: JDContext,
    keywords: tuple[Keyword, ...],
    *,
    now: datetime,
    rendered_keywords: dict[str, int] | None = None,
    rendered_gated: list[str] | None = None,
) -> SelectedEntry:
    """Pin the summary bullet, then fill the entry in two phases.

    Phase 1 covers THIS JD. Phase 2, once JD gain is exhausted, covers what
    recruiters for this title screen for whether or not this JD named it. Both
    phases draw from the same pool, share the same ``chosen`` list and stop the
    same way — at zero gain — so neither can pad the entry.

    REPETITION IS A RULE, NOT A PRICE (v3.3)
    ----------------------------------------
    A bullet that restates a keyword the entry has already covered — the pinned
    summary included — is never selected. There is no penalty term, no
    affordability ratio and no lexical restatement test: a candidate either brings
    something uncovered or it does not render.

    That replaces four rules this module had accumulated (``repeat_penalty``,
    ``repeat_requires_ratio``, the prefix/jaccard duplicate tests and
    ``extras_must_be_unique_source``). All four existed because bullets were pooled
    across every block, which pulled three re-wordings of one accomplishment into
    one entry and forced the selector to referee between them. The render set is now
    the lead block's alone (see ``_entry_pool``) and the re-extract rewrote each
    ``extra`` as a single-subject sentence carrying one or two keywords, so the
    duplicates no longer reach the choice and a flat ban costs nothing in coverage.

    The one ceiling left is across entries: ``max_keyword_renders`` caps how many
    entries may claim the same keyword. The method permits cross-entry repetition,
    so this is a ceiling rather than a ban — it only stops "Agile" landing in four
    of six entries.

    Precedence, when the limits disagree: **cap > early-stop > floor.**

      * ``cap`` is a hard ceiling — it is what fits on the page.
      * a zero-gain best candidate stops a phase: a bullet that says nothing new
        is exactly what the method says to delete.
      * the floor overrides that early stop, because an entry showing one bullet is
        not a valid entry. Below the floor every gain is already 0, so those slots
        are filled by cosine, preferring whatever repeats least.
    """
    cfg = settings.selection.bullets
    cap = bullet_cap(entry, now)
    floor = min(int(cfg.min_per_entry), cap)
    kw_cap = int(getattr(cfg, "max_keyword_renders", 0) or 0)
    kw_seen = {} if rendered_keywords is None else rendered_keywords
    c_terms = capped_terms()
    capped: dict[str, bool] = {}

    def _is_capped(tok: str) -> bool:
        if tok not in capped:
            capped[tok] = any(hit(c, norm(tok)) for c in c_terms)
        return capped[tok]

    # A gated bullet renders only when the advert asked for its subject, and only
    # once on the whole page. `gated_seen` is the page-level ledger; it is None
    # during scoring (where each entry is considered on its own) and a shared list
    # during the render pass, so the best-placed entry keeps the line.
    g_terms = gated_terms()
    gated_seen = rendered_gated
    allow_gated = (
        bool(g_terms)
        and (jd_wants_gated(keywords, g_terms) or jd.ai_tooling_asked)
        and not (gated_seen or [])
    )
    #: Set once this entry has spent its single gated slot. Tracked per entry as
    #: well as per page, because one entry's pool can hold two gated bullets (the
    #: recovery pools of two blocks) and "at most once" means once either way.
    gated_taken = False

    def _gated(b: BulletCand) -> bool:
        return bool(g_terms) and is_gated(b.norm_text, g_terms)

    def _gate_blocks(b: BulletCand) -> bool:
        """Is this bullet barred by the gate right now?"""
        return _gated(b) and (not allow_gated or gated_taken)

    def _record_gated(b: BulletCand) -> None:
        """Spend the slot, for this entry and for the page."""
        nonlocal gated_taken
        if not _gated(b):
            return
        gated_taken = True
        if gated_seen is not None:
            gated_seen.append(b.id)

    def _spent(tokens: set[str]) -> set[str]:
        """Drop CAPPED tokens already claimed their maximum number of times.

        The method permits a keyword to repeat across entries, and that stays true
        -- this is a ceiling, not a ban, and only for the filler words in
        ``capped_keywords``. Measured: "Agile" rendered in four of six entries,
        each time in a genuinely different sentence, so no text-similarity rule
        could see it. The repetition lives in the keyword, so the ceiling has to
        live there too. Every other keyword passes untouched (issue #14).
        """
        if not kw_cap or not c_terms:
            return tokens
        return {
            t for t in tokens if not _is_capped(t) or kw_seen.get(t, 0) < kw_cap
        }

    block = lead_block(entry, jd, keywords)
    block_scores = {
        rb.block_id: block_coverage(rb, keywords)[0] for rb in entry.blocks
    }
    pool = _entry_pool(entry, block.block_id)
    if g_terms and not allow_gated:
        pool = [b for b in pool if not is_gated(b.norm_text, g_terms)]

    covered: set[str] = set()
    covered_canon: set[str] = set()
    chosen: list[SelectedBullet] = []

    # --- 1. pin the summary bullet ----------------------------------------
    # The lead block's bullets[0]: the one an eight-year-old can follow, and the
    # method requires an entry to open with it.
    summary = next((b for b in block.bullets if b.is_summary), None)
    if summary is None:  # malformed block — fall back to any block's summary
        summary = next((b for b in pool if b.is_summary), None)
    if summary is not None:
        gained = covered_by(summary.norm_text, keywords)
        chosen.append(
            SelectedBullet(
                summary.id, summary.text, cosine(summary.embedding, jd.vec_match),
                True, sorted(gained),
            )
        )
        covered |= gained
        # The summary's canonical tokens count as said, so phase 2 does not repeat
        # what the entry already opened with.
        covered_canon |= canonical_covered(summary.norm_text, block.checklist)

    # --- 2. phase 1: beam search over this JD's checklist -----------------
    # Greedy took the single best bullet at each step and never reconsidered, which
    # is myopic on a set-cover: an early pick can consume a common keyword that
    # another bullet would have supplied ALONGSIDE a rare one, so the rare keyword
    # then needs a worse bullet. Measured on one entry, that cost a whole repeat —
    # a set existed with identical coverage and half the repetition, and greedy
    # could not reach it.
    #
    # The beam keeps `beam_width` partial sets alive and re-ranks after each
    # expansion, so a bullet that looks worse now can be taken when the set it
    # leads to is better. The single hard constraint is the zero-repeat rule: a
    # candidate may extend a beam only with keywords that beam has not covered.
    # The search chooses among sets that were already legal.
    #
    # Objective, lexicographic: covered WEIGHT first, then the tie-breaks —
    # audited bullets before the recovery pool, on-role blocks before off-role,
    # then cosine. Coverage never loses to tidiness.
    remaining = [b for b in pool if summary is None or b.id != summary.id]

    # Hit sets are computed ONCE here rather than per candidate per iteration, which
    # is also why the beam runs faster than the greedy it replaces.
    hits_of = {b.id: covered_by(b.norm_text, keywords) for b in remaining}
    # When the advert asks for AI tooling, the AI-tooling line answers THAT ask
    # (#21). Credit it with the ask itself, plus any keyword that is a tool name,
    # and NOT with the incidental words it also contains ("AI", "GitHub"): those
    # are usually covered already, and the zero-repeat rule then dropped the line
    # before it was ever weighed -- the Wissen advert asked and got nothing.
    rank_kws = keywords
    if allow_gated:
        rank_kws = (*keywords, Keyword(AI_TOOLING_ASK, 1.0))
        for b in remaining:
            if _gated(b):
                hits_of[b.id] = {AI_TOOLING_ASK} | {
                    t for t in hits_of[b.id]
                    if is_gated(norm(t), g_terms) or _proven_by_gated(t, g_terms)
                }
    canon_of = {
        b.id: canonical_covered(b.norm_text, block.checklist) for b in remaining
    }
    sim_of = {b.id: cosine(b.embedding, jd.vec_match) for b in remaining}
    rel_of = {
        b.id: _relevance(block_scores, block.block_id, b.block_id) for b in remaining
    }

    @dataclass
    class _Beam:
        ids: tuple[str, ...]
        covered: frozenset
        covered_canon: frozenset
        extras: int
        rel_sum: float
        sim_sum: float
        picks: tuple  # (bullet, gained) in path order

        @property
        def rank(self) -> tuple:
            # Set-level objective. The per-bullet tie-breaks the greedy applied one
            # step at a time have to be expressed here instead, or they vanish: two
            # sets covering the same keywords are still not equally good — an
            # audited set beats one leaning on the recovery pool, and a set drawn
            # from blocks this JD is about beats one reaching across the entry.
            # Coverage first, always.
            return (
                round(weight_of(set(self.covered), rank_kws), 9),
                -self.extras,
                round(self.rel_sum, 9),
                round(self.sim_sum, 9),
            )

    seed = _Beam(
        ids=(), covered=frozenset(covered), covered_canon=frozenset(covered_canon),
        extras=0, rel_sum=0.0, sim_sum=0.0, picks=(),
    )
    beams = [seed]
    finished: list[_Beam] = []
    width = max(1, int(getattr(cfg, "beam_width", 20)))
    slots = cap - len(chosen)
    x_cap = max_extras()
    extra_ids = {b.id for b in pool if b.is_extra}

    def _extras_shown() -> int:
        return sum(1 for c in chosen if c.id in extra_ids)

    for _ in range(max(0, slots)):
        nxt: list[_Beam] = []
        for st in beams:
            grew = False
            for b in remaining:
                if b.id in st.ids:
                    continue
                hits = hits_of[b.id]
                # The rule: nothing this beam has already said. Not a penalty, not
                # a ratio — a bullet restating a covered keyword does not render.
                if hits & st.covered:
                    continue
                gained = _spent(hits)
                if not gained:
                    continue
                # Past the extras limit an extra must bring a tool (#137); concept
                # extras wait for grouped lines (#138).
                if b.is_extra and x_cap and st.extras >= x_cap and not adds_tool(gained):
                    continue
                grew = True
                nxt.append(_Beam(
                    ids=st.ids + (b.id,),
                    covered=st.covered | gained,
                    covered_canon=st.covered_canon | canon_of[b.id],
                    extras=st.extras + (1 if b.is_extra else 0),
                    rel_sum=st.rel_sum + rel_of[b.id],
                    sim_sum=st.sim_sum + sim_of[b.id],
                    picks=st.picks + ((b, gained),),
                ))
            if not grew:
                finished.append(st)
        if not nxt:
            break
        # Deduplicate on the SET, not the path: two orders of the same bullets are
        # the same resume entry and must not both occupy the beam.
        seen_sets: set = set()
        ranked = sorted(nxt, key=lambda st: st.rank, reverse=True)
        beams = []
        for st in ranked:
            key = frozenset(st.ids)
            if key in seen_sets:
                continue
            seen_sets.add(key)
            beams.append(st)
            if len(beams) >= width:
                break

    best = max([*beams, *finished], key=lambda st: st.rank, default=seed)

    # The beam chose a SET; the order it happened to build that set in is an
    # artifact of the search, not a reading order. Sort for the page instead —
    # densest first, audited before recovery pool, then cosine — so the strongest
    # sentence sits directly under the pinned summary where the twenty-second scan
    # lands. Attribution is then replayed in THIS order, so `new_keywords` says what
    # each bullet adds as the reader meets it rather than as the search found it.
    #
    # The pinned summary keeps position 1 regardless: `chosen` already holds it and
    # this sorts only what follows.
    ordered = sorted(
        (b for b, _ in best.picks),
        key=lambda b: (
            round(weight_of(hits_of[b.id], rank_kws), 9),
            not b.is_extra,
            sim_of[b.id],
        ),
        reverse=True,
    )
    for b in ordered:
        # The beam optimises coverage and does not know about the gate, so a set it
        # returns can hold a gated bullet the page has already spent. Drop it here
        # rather than constraining the search: the gate is about what may RENDER.
        if _gate_blocks(b):
            remaining.remove(b)
            continue
        gained = hits_of[b.id] - covered
        chosen.append(
            SelectedBullet(
                b.id, b.text, sim_of[b.id], False, sorted(gained), via="jd"
            )
        )
        covered |= gained
        covered_canon |= canon_of[b.id]
        for tok in hits_of[b.id]:
            kw_seen[tok] = kw_seen.get(tok, 0) + 1
        _record_gated(b)
        remaining.remove(b)

    # The floor still outranks the early stop: an entry showing one bullet is not a
    # valid entry, so if the beam ran dry below it, fill by cosine.
    #
    # This is the one place the zero-repeat rule bends, and it bends as little as
    # it can: the beam only runs dry when nothing left adds a keyword, so every
    # remaining candidate either repeats something or covers nothing at all. A
    # bullet covering nothing repeats nothing, so those are taken first and a
    # restatement only reaches the page when the entry would otherwise be invalid.
    while len(chosen) < floor and remaining:
        over = bool(x_cap) and _extras_shown() >= x_cap
        b = max(
            [x for x in remaining if not _gate_blocks(x)],
            # Past the extras limit a main fills the floor before an extra (#137).
            key=lambda x: (not (over and x.is_extra), not (hits_of[x.id] & covered), sim_of[x.id]),
            default=None,
        )
        if b is None:
            break
        gained = _spent(hits_of[b.id] - covered)
        chosen.append(
            SelectedBullet(b.id, b.text, sim_of[b.id], False, sorted(gained), via="jd")
        )
        covered |= gained
        covered_canon |= canon_of[b.id]
        for tok in hits_of[b.id]:
            kw_seen[tok] = kw_seen.get(tok, 0) + 1
        _record_gated(b)
        remaining.remove(b)

    # --- 3. phase 2: fill the rest from the title's own qualification list --
    # The JD has nothing left to ask for. The remaining slots go to what a recruiter
    # screening this TITLE looks for — the JD is one lossy sample of that list, not
    # the list itself. Unweighted: a canonical token carries no JD weight, so a
    # second scale of weights here would be false precision.
    while cfg.qualification_fill and len(chosen) < cap and remaining:
        best = None
        for b in remaining:
            # Phase 2 is the title's standing checklist asking, not this advert --
            # and a gated bullet renders only when the ADVERT asks. This is the
            # path that used to put "AI coding tools" on pages for adverts that
            # never mentioned them.
            if _gated(b):
                continue
            hits = canonical_covered(b.norm_text, block.checklist)
            gained_c = hits - covered_canon
            repeated_c = hits & covered_canon
            jd_repeat = weight_of(covered_by(b.norm_text, keywords) & covered, keywords)
            # Phase 2 obeys the same zero-repeat rule as phase 1, on both
            # currencies. It runs only after this JD has nothing left to ask for, so
            # a phase-2 bullet's entire claim on the line is a canonical token the
            # entry has not said; one that also restates something already on the
            # page is buying a repetition with the weakest currency there is —
            # measured: a bullet earning its slot on the single token "git" while
            # restating CI/CD from the entry's own DevOps bullet.
            if repeated_c or jd_repeat > 0.0:
                continue
            # The extras limit holds here too: phase 2 mostly brings method and
            # soft-skill tokens, which never earn an extra past the limit (#137).
            if (b.is_extra and x_cap and _extras_shown() >= x_cap
                    and not adds_tool(gained_c | (covered_by(b.norm_text, keywords) - covered))):
                continue
            gain_c = len(gained_c) * _relevance(
                block_scores, block.block_id, b.block_id
            )
            sim = cosine(b.embedding, jd.vec_match)
            key = (round(gain_c, 9), not b.is_extra, sim)
            if best is None or key > best[0]:
                best = (key, b, gained_c, gain_c, sim)

        if best is None:
            break
        _, cand, gained_c, gain_c, sim = best
        if gain_c <= 0.0:
            break
        # A phase-2 bullet CAN still carry an uncovered JD keyword — phase 1 stops
        # when the cross-entry ceiling has spent every token a candidate would add,
        # which leaves bullets whose JD keywords are uncovered but unclaimable. If
        # such a bullet renders here, its keywords are genuinely on the page, so they
        # join `covered`; excluding them would understate coverage. What never joins
        # `covered` is a canonical token — the
        # JD set stays the JD set, so `coverage_of` and the calibrated thresholds
        # keep meaning exactly what they meant before.
        chosen.append(
            SelectedBullet(
                cand.id, cand.text, sim, False,
                sorted(covered_by(cand.norm_text, keywords) - covered),
                via="qualification", new_canonical=sorted(gained_c),
            )
        )
        covered |= covered_by(cand.norm_text, keywords) - covered
        covered_canon |= gained_c
        for tok in covered_by(cand.norm_text, keywords):
            kw_seen[tok] = kw_seen.get(tok, 0) + 1
        remaining.remove(cand)

    if getattr(cfg, "main_exchange", False):
        chosen, covered, covered_canon = _exchange_mains(
            chosen, pool, block, keywords, covered, covered_canon, extra_ids,
            sim_of={**sim_of, **{c.id: c.score for c in chosen}},
            blocked=lambda b: _gated(b) or _gate_blocks(b),
            spent=_spent, kw_seen=kw_seen,
        )

    right_text, right_link = _header_right(entry, block)
    return SelectedEntry(
        id=entry.id,
        kind=entry.kind,
        block_id=block.block_id,
        label=entry.label,
        header_left=block.entry_header,
        header_right=right_text,
        header_link=right_link,
        left_link=_header_left_link(entry),
        bullets=chosen,
        covered=covered - {AI_TOOLING_ASK},
        coverage=coverage_of(covered, keywords),
        similarity=0.0,
        score=0.0,
        cap=cap,
        link=entry.link,
        end_date=entry.end_date,
        employment_type=entry.employment_type,
    )


def _exchange_mains(chosen, pool, block, keywords, covered, covered_canon, extra_ids,
                    *, sim_of, blocked, spent, kw_seen):
    """Replace selected extras with a skipped main that carries their keywords (#137).

    Within one entry, with ``S`` the selected bullets, ``K(b)`` the advert keywords
    ``b`` matches and ``U(b)`` the keywords only ``b`` contributes in ``S``: an
    unselected main ``m`` of the lead block replaces ``X``, the selected extras
    with a non-empty ``U(x)`` inside ``K(m)``, when the result loses no advert
    keyword and no canonical token, repeats at most one keyword already shown by
    the bullets that stay, and is no longer than before. Density decides: an extra
    contributing a keyword the main does not carry is never in ``X``. The summary
    and gated bullets are never exchanged. Exchanges repeat, best first.
    """
    summary_id = next((c.id for c in chosen if c.is_summary), None)
    kw_of = {b.id: covered_by(b.norm_text, keywords) for b in pool}
    canon_of = {b.id: canonical_covered(b.norm_text, block.checklist) for b in pool}
    by_id = {b.id: b for b in pool}

    def union(ids, table):
        out: set = set()
        for i in ids:
            out |= table.get(i, set())
        return out

    while True:
        ids = [c.id for c in chosen]
        best = None
        for m in pool:
            if m.is_extra or m.id in ids or m.block_id != block.block_id or blocked(m):
                continue
            km = kw_of[m.id]
            group = []
            for x in ids:
                if x not in extra_ids or x == summary_id or blocked(by_id[x]):
                    continue
                u = kw_of[x] - union([i for i in ids if i != x], kw_of)
                if u and u <= km:
                    group.append(x)
            if not group:
                continue
            stay = [i for i in ids if i not in group]
            k_stay = union(stay, kw_of)
            if union(ids, kw_of) - (k_stay | km):
                continue                                    # a keyword would be lost
            if union(ids, canon_of) - (union(stay, canon_of) | canon_of[m.id]):
                continue                                    # a canonical token would be lost
            repeats = km & k_stay
            if len(repeats) > 1:
                continue                                    # more than one repeat
            fresh = spent(km - k_stay)
            if km - k_stay - fresh:
                continue                                    # a capped keyword already spent
            key = (len(group), len(km - k_stay), -len(repeats), sim_of.get(m.id, 0.0))
            if best is None or key > best[0]:
                best = (key, m, group)
        if best is None:
            return chosen, covered, covered_canon
        _, m, group = best
        for x in group:
            for tok in kw_of[x]:
                kw_seen[tok] = max(0, kw_seen.get(tok, 0) - 1)
        for tok in kw_of[m.id]:
            kw_seen[tok] = kw_seen.get(tok, 0) + 1
        kept = [c for c in chosen if c.id not in group]
        # Mains read before extras: the new main sits after the last main.
        at = max((i for i, c in enumerate(kept) if c.id not in extra_ids), default=0) + 1
        kept.insert(at, SelectedBullet(m.id, m.text, sim_of.get(m.id, 0.0), False, [], via="jd"))
        # Replay attribution in page order, so new_keywords says what each line adds.
        seen: set = set()
        chosen = []
        for c in kept:
            gained = kw_of.get(c.id, set()) - seen if not c.is_summary else set(c.new_keywords)
            chosen.append(SelectedBullet(c.id, c.text, c.score, c.is_summary,
                                         sorted(gained) if not c.is_summary else c.new_keywords,
                                         via=c.via, new_canonical=c.new_canonical))
            seen |= kw_of.get(c.id, set()) | set(c.new_keywords)
        covered = covered | (kw_of[m.id] - covered)
        covered_canon = covered_canon | canon_of[m.id]
        log.debug("main_exchanged", main=m.id, replaced=group)


# ---------------------------------------------------------------------------
# Entry scoring
# ---------------------------------------------------------------------------


def score_entry(
    entry: EntryCand,
    jd: JDContext,
    keywords: tuple[Keyword, ...],
    *,
    now: datetime,
) -> SelectedEntry:
    """Select first, then score the entry on what it actually selected.

    Two signals, deliberately not one. ``coverage`` is what a recruiter grades in
    twenty seconds; ``similarity`` is the embedding score — "is this the same kind
    of work". Scoring on coverage alone would rank a keyword-dense but off-topic
    entry above a well-matched one, which is precisely the "hot dog" failure the
    method warns about.

    NO TITLE-ALIAS TERM (v3.4). Similarity used to be
    ``0.30 * alias_cosine + 0.70 * bullet_mean``, which handed every work entry a
    bonus no project could earn: alias cosine runs ~0.34 against a bullet mean of
    ~0.20, so work carried a structural +0.02 on score regardless of what it said.
    Measured over 120 real JDs, the four work entries took three to four of the
    five slots on nearly every resume while fifteen projects shared the rest — a
    full-stack advert would show a law-firm website over a React/TypeScript app.
    An alias is a label the extractor attached; it is not evidence, and it now
    decides nothing anywhere in Layer 4. What an entry SAYS and what it COVERS is
    the whole score, for work and projects alike.
    """
    selected = select_entry_bullets(entry, jd, keywords, now=now)

    selected.similarity = (
        sum(b.score for b in selected.bullets) / len(selected.bullets)
        if selected.bullets
        else 0.0
    )
    # WHICH entries make the page stays coverage-led: raw similarity barely varies,
    # so this ranks by what the entries state, and the page keeps the advert's
    # keywords. WHICH of them LEADS is decided by entry_score in order_entries,
    # the formula fit grades the lead with (#31). Using entry_score here too was
    # measured on 1,208 stored jobs: coverage fell on 350 of them, because close
    # but keyword-thin entries pushed keyword-unique ones off the page.
    cfg = settings.selection.entry
    selected.score = (
        cfg.weight_similarity * selected.similarity
        + cfg.weight_coverage * selected.coverage
    )
    return selected


def featured_rule() -> tuple[frozenset[str], int]:
    """``(entry ids, slot count)`` for the featured-entries rule, or an empty set.

    The featured entries are the ones whose bullets were rewritten by hand with
    business numbers; only they may open the page.
    """
    cfg = settings.selection.entry
    ids = frozenset(getattr(cfg, "featured_entries", None) or ())
    top_n = int(getattr(cfg, "featured_within_top", 0) or 0)
    return (ids, top_n) if ids and top_n else (frozenset(), 0)


def select_top(
    profile: Profile,
    jd: JDContext,
    keywords: tuple[Keyword, ...],
    *,
    now: datetime | None = None,
) -> list[SelectedEntry]:
    """Score every entry the operator has and keep the best ``top_n``.

    WHY THERE IS NO THRESHOLD ANY MORE (v3.4)
    -----------------------------------------
    Until now each kind had its own cutoff — work 0.199, freelance 0.210, project
    0.153 — plus a ``max_shown`` and a ``min_shown`` to catch the cases the cutoff
    got wrong. Every one of those numbers was a percentile measured by running
    selection over the job corpus once, which means they describe a distribution
    that stops existing the moment the scoring formula changes. It did change, and
    the failure was not subtle: on a real full-stack advert exactly ONE entry of
    nineteen cleared its threshold, and the page was filled out by ``min_shown``
    backfill rather than by merit.

    A count needs no calibration. "The best five" is a ranking, not a cutoff, so it
    cannot drift when a weight moves: the page is always full, always of the five
    entries that answer this JD best, and a formula change reorders them instead of
    emptying the page.

    Kind stops gating anything too. Work, freelance and projects are scored the
    same way and compete in one pool, which is what the merged section already
    renders — a project that answers the advert better than a gig should outrank
    it, and now does.

    THE ONE GUARANTEE. The salaried employment entry is always on the page, even
    when five others outscore it: a resume without the operator's actual job is not
    a resume. If it did not earn a place it takes the last one, displacing the
    weakest entry. Where it then SITS is ``order_entries``' job — it holds position
    1 or 2 (``selection.entry.job_within_top``), so the page never opens without
    the job in view.
    """
    now = now or datetime.now(timezone.utc)
    cfg = settings.selection
    max_n = max(1, int(getattr(cfg, "max_entries", 0) or getattr(cfg, "top_n", 5)))
    min_n = max(1, min(max_n, int(getattr(cfg, "min_entries", 0) or max_n)))
    floor_ratio = float(getattr(cfg, "entry_score_floor", 0.0) or 0.0)

    candidates = [*profile.work, *profile.projects]
    ranked = sorted(
        (score_entry(e, jd, keywords, now=now) for e in candidates),
        key=lambda s: s.score,
        reverse=True,
    )
    if not ranked:
        return []

    # THE PAGE IS A SET, NOT FIVE WINNERS (#25). The old page kept the top five
    # by score, each judged alone, so five entries covering the same keywords
    # could push out a sixth that covered keywords the page lacked -- measured on
    # 26 of 60 recent jobs. Entries now join in order of what they ADD: at each
    # step the candidate whose covered keywords add the most not-yet-shown JD
    # weight joins (ties by score), until nothing adds anything or the page holds
    # `max_entries`. Fewer than `min_entries` is topped up by score.
    #
    # The best-scoring entry always joins first, and the salaried job always
    # joins (the one guarantee). A floor relative to the best score keeps a
    # weak, off-kind entry from joining on one rare token.
    floor = floor_ratio * ranked[0].score
    selected: list[SelectedEntry] = [ranked[0]]
    job = next((s for s in ranked if _is_employment(s)), None)
    if job is not None and job is not ranked[0]:
        selected.append(job)
    # The featured entries open the page (``ordering.order_entries``), so enough
    # of them must be on it to fill those slots: the best-scoring ones join.
    featured, feat_n = featured_rule()
    for s in ranked:
        if sum(e.id in featured for e in selected) >= feat_n:
            break
        if s.id in featured and s not in selected:
            selected.append(s)
    shown: set[str] = set().union(*(s.covered for s in selected))
    # Repetition is evidence too: a project that again shows skills the advert
    # asks for tells a recruiter the operator has used them more than once. A
    # required skill shown in fewer than ``repetition_cap`` entries adds
    # ``entry_repeat_credit`` of its weight; an entry joining on repetition
    # alone must repeat at least ``entry_repeat_min`` such skills (one shared
    # word such as "Python" is not enough).
    times: dict[str, int] = {}
    for e in selected:
        for t in e.covered:
            times[t] = times.get(t, 0) + 1
    rep_cap = max(1, int(settings.scoring.fit.repetition_cap))
    rep_credit = float(getattr(cfg, "entry_repeat_credit", 0.0) or 0.0)
    rep_min = int(getattr(cfg, "entry_repeat_min", 2) or 1)
    required = {k.token for k in keywords if k.required}

    # #190: an entry's gain also counts what it COULD show. Its pre-chosen
    # bullets were picked alone, without knowing what the page lacks, so a
    # skill only its other bullets or its keyword_lines prove was invisible
    # here and the entry never joined for it. Required skills count fully,
    # nice-to-haves at `entry_potential_nice` of their weight. A skill an entry
    # joined for counts as claimed, so a second entry does not join for it too.
    pot_on = bool(getattr(cfg, "entry_potential", False))
    pot_nice = float(getattr(cfg, "entry_potential_nice", 0.5) or 0.0)
    cand_by_id = {e.id: e for e in candidates}
    potential: dict[str, set[str]] = {}

    def _potential(s: SelectedEntry) -> set[str]:
        if s.id not in potential:
            e = cand_by_id.get(s.id)
            texts = [b.norm_text for blk in (e.blocks if e else []) for b in blk.bullets]
            kl = getattr(e, "lines", None)
            if kl is not None:
                texts += [norm(ph.text) for ph in kl.phrases]
            potential[s.id] = covered_by(" \n ".join(texts), keywords) - s.covered
        return potential[s.id]

    claimed: set[str] = set()

    def _could(s: SelectedEntry) -> float:
        if not pot_on:
            return 0.0
        extra = _potential(s) - shown - claimed
        req = {t for t in extra if t in required}
        return weight_of(req, keywords) + pot_nice * weight_of(extra - req, keywords)

    def _gain(s: SelectedEntry) -> float:
        new = weight_of(s.covered - shown, keywords) + _could(s)
        repeats = {t for t in s.covered & shown & required if times.get(t, 0) < rep_cap}
        if rep_credit <= 0 or (new <= 0 and len(repeats) < rep_min):
            return new
        return new + rep_credit * weight_of(repeats, keywords)

    # A page budget for entries that join on repetition alone: page 1 full,
    # spilling onto page 2 is fine, a third page is not.
    budget = int(getattr(cfg, "repeat_bullet_budget", 0) or 0)

    def _fits(s: SelectedEntry) -> bool:
        if not budget or weight_of(s.covered - shown, keywords) > 0 or _could(s) > 0:
            return True
        return sum(len(e.bullets) for e in selected) + len(s.bullets) <= budget

    while len(selected) < max_n:
        best, best_key = None, None
        for s in ranked:
            if s in selected or s.score < floor or not _fits(s):
                continue
            key = (round(_gain(s), 9), s.score)
            if best_key is None or key > best_key:
                best, best_key = s, key
        if best is None or best_key[0] <= 0.0:
            break
        selected.append(best)
        shown |= best.covered
        if pot_on:
            claimed |= _potential(best) - shown
        for t in best.covered:
            times[t] = times.get(t, 0) + 1

    for s in ranked:  # top up to the minimum, best score first
        if len(selected) >= min_n:
            break
        if s not in selected:
            selected.append(s)

    return sorted(selected, key=lambda s: s.score, reverse=True)


def _is_employment(entry: SelectedEntry) -> bool:
    """The operator's salaried job. A freelance engagement loads as ``kind="work"``
    too, so ``kind`` alone cannot answer this -- see ``ordering._is_salaried``."""
    return entry.kind == "work" and entry.employment_type == "employment"


# ---------------------------------------------------------------------------
# JD context builder — the only per-run embedding (architecture §4.1)
# ---------------------------------------------------------------------------


def build_jd_context(
    parsed: JDParsed,
    *,
    posted_at: datetime | None = None,
    scraped_at: datetime | None = None,
    scrape_window_hours: float | None = None,
    applicants_count: int | None = None,
    jd_text: str | None = None,
    title: str | None = None,
    site: str | None = None,
    embed_batch_fn=None,
) -> JDContext:
    """Embed a parsed JD into the query facets Layer 4 scores against.

    One batched embed call per job: ``[blended_skills, responsibilities+summary,
    role_summary]``. The first two sum into ``vec_match`` (holistic "does this
    bullet describe the work they want done"); the third is ``vec_role``, matched
    against title aliases.

    The old per-skill ``jd_skill_vecs`` are gone. Their only consumer was
    ``select_skill_candidates``, which ranked the skills pool for a Skills section
    that no longer exists — so the batch drops from ``3 + len(skills)`` embeds per
    job to a flat 3.

    ``responsibilities`` feeds ``vec_match`` but is deliberately NOT a keyword (see
    ``keywords.jd_keywords``): it is the right signal for "is this the same kind of
    work" and the wrong one for "does the resume state this qualification".
    """
    embed_batch_fn = embed_batch_fn or embed_batch
    skills_text = " ".join([*parsed.required_skills, *parsed.nice_to_have])
    resp_text = " ".join([*parsed.responsibilities, parsed.role_summary])
    base = embed_batch_fn([skills_text, resp_text, parsed.role_summary])
    return JDContext(
        vec_role=base[2],
        vec_match=add(base[0], base[1]),
        role_category=parsed.role_category,
        role_level=parsed.role_level,
        posted_at=posted_at,
        scraped_at=scraped_at,
        scrape_window_hours=scrape_window_hours,
        applicants_count=applicants_count,
        title=title,
        site=site,
        years_required=getattr(parsed, "years_required", None),
        ai_tooling_asked=ai_tooling_asked(
            jd_text,
            " ".join(parsed.required_skills or []),
            " ".join(parsed.nice_to_have or []),
            " ".join(parsed.responsibilities or []),
            parsed.role_summary,
        ),
    )


def promote_missing_tools(entries: list[SelectedEntry], profile: Profile,
                          keywords: tuple[Keyword, ...], *, allow_gated: bool = False) -> list[str]:
    """A required skill the resume never shows, though an entry on it has a
    bullet proving it, takes a weaker bullet's place in that entry (#190).

    * A TOOL replaces the entry's weakest bullet carrying no tool at all (the
      operator's rule: a concept or soft skill is never chosen over a tool).
    * A CONCEPT replaces only a bullet carrying no advert keyword at all (the
      title-checklist filler): a slot that says nothing the advert asked.

    The proof may be any bullet of the entry, from any of its blocks: the
    lead-block rule exists to stop one achievement being restated, and a bullet
    that brings an asked skill the entry lacks is not a restatement of it.
    Runs once every entry has chosen, so "never shows" means the whole resume.
    The resume never grows; the summary and common lines are never displaced;
    gated lines (AI coding tools) are used only when the advert asks for them.
    Mutates ``entries``; returns the promoted bullet ids."""
    by_id = {e.id: e for e in (*profile.work, *profile.projects)}
    shown = {b.id for se in entries for b in se.bullets}
    on_page: set[str] = set().union(*(se.covered for se in entries)) if entries else set()
    weight = {k.token: k.weight for k in keywords}
    g_terms = gated_terms()

    def kws_in(text: str) -> set[str]:
        return covered_by(text, keywords)

    promoted: list[str] = []
    missing = [k for k in keywords if k.required and term_type(k.token) in ("tool", "concept")
               and k.token not in on_page]
    # Tools first, then the heaviest.
    for k in sorted(missing, key=lambda k: (term_type(k.token) != "tool", -k.weight)):
        if k.token in on_page:
            continue
        is_tool = term_type(k.token) == "tool"
        for se in entries:
            entry = by_id.get(se.id)
            if entry is None:
                continue
            proofs = [b for blk in entry.blocks for b in blk.bullets
                      if b.id not in shown and not b.is_summary
                      and (allow_gated or not is_gated(b.norm_text, g_terms))
                      and k.token in kws_in(b.norm_text)]
            if is_tool:
                victims = [(i, b) for i, b in enumerate(se.bullets)
                           if not b.is_summary and getattr(b, "via", "") != "common"
                           and not {t for t in kws_in(norm(b.text)) if term_type(t) == "tool"}]
            else:
                victims = [(i, b) for i, b in enumerate(se.bullets)
                           if not b.is_summary and getattr(b, "via", "") != "common"
                           and not kws_in(norm(b.text))]
            if not proofs or not victims:
                continue
            # The proof bringing the most missing weight, restating least; the
            # victim worth least.
            proof = max(proofs, key=lambda b: (sum(weight.get(t, 0) for t in kws_in(b.norm_text) - on_page),
                                               -len(kws_in(b.norm_text) & se.covered)))
            vi, victim = min(victims, key=lambda p: sum(weight.get(t, 0) for t in kws_in(norm(p[1].text))))
            gained = kws_in(proof.norm_text)
            repeats = sorted(gained & (se.covered - kws_in(norm(victim.text))))
            se.bullets[vi] = SelectedBullet(proof.id, proof.text, victim.score, False,
                                            sorted(gained - se.covered), via="promoted")
            se.covered = set().union(*(kws_in(norm(b.text)) for b in se.bullets))
            se.coverage = coverage_of(se.covered, keywords)
            shown.add(proof.id)
            on_page = set().union(*(e.covered for e in entries))
            promoted.append(proof.id)
            log.info("skill_promoted", skill=k.token, kind=term_type(k.token), entry=se.id,
                     replaced=victim.id, bullet=proof.id, repeats=repeats)
            break
    return promoted
