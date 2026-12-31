"""Master profile loader, validator, and DB rebuild logic (Layer 7 / §3).

`master_profile.yaml` is the single source of truth (the user edits it; code
never writes it). On a run, if its mtime changed, :func:`rebuild`:

    1. validates the YAML against :class:`MasterProfile` (fail loudly),
    2. writes the canonical `master_profile.json`,
    3. diffs against the DB — new/changed items embed + upsert, removed items
       are deactivated (``is_active=false``, never hard-deleted),
    4. records mtime + processed_at in ``master_meta``.

Embedding storage (architecture §3.3 / §7.3): bullets, summaries, title
aliases, and skills each get a stored ``vector(384)``. §7.3 defines no
``master_skills`` table, so skills live in ``master_bullets`` with
``parent_type='skill'``; project *names* (needed for §4.3 name-cosine) are
stored the same way (``parent_type='project_name'``) so they're pre-embedded
and diff-tracked — honoring "only the JD is embedded per run".

:func:`load_profile` is the adapter Layer 4 consumes: it reads structure
(company, dates, project name/link) from the canonical JSON and the matching
embeddings from the DB, joining by id, and returns a
:class:`src.scorer.selector.Profile`.

The diff brain (:func:`plan_sync`) and the validators are pure and unit-tested
without a DB.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from src.scorer.embeddings import Vector, embed
import structlog

from src.scorer.selector import (
    BulletCand,
    CommonCand,
    EntryCand,
    Profile,
    RoleBlockCand,
    SkillCand,
)
from src.state.models import (
    MasterBullets,
    MasterMeta,
    MasterTitleAliases,
)

log = structlog.get_logger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
_YAML_PATH = _ROOT / "master_profile.yaml"
_JSON_PATH = _ROOT / "master_profile.json"

# Sentinel parent_id for skills (which have no work-experience/project parent).
SKILLS_PARENT = "__skills_pool__"

# master_meta keys.
_META_MTIME = "master_profile_mtime"
_META_SHA = "master_profile_sha256"
_META_PROCESSED = "master_profile_processed_at"


class MasterProfileError(RuntimeError):
    """Raised when the profile is invalid or the canonical JSON is missing."""


# ---------------------------------------------------------------------------
# Pydantic schema for master_profile.yaml
# ---------------------------------------------------------------------------


class PersonalInfo(BaseModel):
    name: str
    email: str
    phone: str | None = None
    location: str | None = None
    github: str | None = None
    linkedin: str | None = None
    portfolio: str | None = None
    certificates_link: str | None = None


class Bullet(BaseModel):
    id: str
    text: str
    tags: list[str] = Field(default_factory=list)


class RoleBlock(BaseModel):
    """One role's worth of a job or project, as the bullet-extract skill writes it.

    A block is a *complete, liftable job entry* aimed at one title family: its own
    header, its own title aliases, its own ordered bullets. One entry may carry
    several blocks (a job that honestly serves `data`, `backend` and `quant`), and
    the bot renders that entry once, choosing the lead block per JD.

    ``bullets`` is the extractor's audited render set: ordered, density-checked, no
    repeated keyword within it, and ``bullets[0]`` is always the plain-language
    summary bullet. ``extra_bullets`` is the recovery pool -- true statements about
    real tools that this title's checklist happens not to name, plus the
    cross-cutting skills (Docker, Git, SQL, CI/CD) that every block needs available
    even when its own checklist omits them. Nothing in ``extra_bullets`` renders
    unless a JD asks for its keyword; without it, a keyword cut at extraction time
    is unrecoverable at selection time.
    """

    role: str
    role_fit: str = "primary"  # primary | adjacent
    entry_header: str
    entry_dates: str | None = None  # absent for projects (method: projects have no dates)
    checklist: list[str] = Field(default_factory=list)
    market: str | None = None
    target_titles: list[str] = Field(default_factory=list)
    title_aliases: list[str] = Field(..., min_length=1)
    bullets: list[Bullet] = Field(..., min_length=1)
    extra_bullets: list[Bullet] = Field(default_factory=list)
    covered: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    titles_dropped: list[dict[str, Any]] = Field(default_factory=list)
    lead_pct: int = 0

    @property
    def summary_bullet_id(self) -> str:
        """``bullets[0]`` is the summary bullet, by the extractor's contract."""
        return self.bullets[0].id

    @property
    def all_bullets(self) -> list[Bullet]:
        """Render set plus recovery pool -- what the selector may choose from."""
        return [*self.bullets, *self.extra_bullets]


_PART_ID = re.compile(r"^[a-z0-9_]+$")


class KeywordPhrase(BaseModel):
    """One keyword of an entry, said in a few words (#138).

    ``text`` is a clause, lower-case first word, no full stop ("packaged every
    collector in Docker"): the line builder joins several and adds the entry's
    ending. ``source`` is the bullet (main or extra, any block of this entry)
    that proves the keyword, so a phrase can never claim more than the entry
    already says. ``evidence`` replaces ``source`` for a keyword the operator
    proved outside the profile, with no bullet for it: where the work is
    ("downloader@8aa8bbd: Grafana dashboard over Athena and CloudWatch"). A
    phrase has exactly one of the two. ``group`` is the kind of skill
    ("orchestration", "cloud"), used only to read related phrases together.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    kw: str
    group: str
    text: str
    source: str | None = None
    evidence: str | None = None


class KeywordFrame(BaseModel):
    """A line for several keywords of ONE group, joined with commas and "and"
    in place of ``{kws}`` ("scheduled the crawl with {kws}"). ``allowed`` are
    phrase ids of this entry; the frame's verb must be true for each.

    ``ending`` is the frame's own WHY, written for this group and true for any
    of its keywords. It starts with "," or a word, ends with a full stop, and
    must not echo a bullet of the entry: a line that restates a bullet beside
    it is the repetition #138 removes."""

    model_config = ConfigDict(extra="forbid")

    id: str
    text: str
    ending: str
    allowed: list[str] = Field(..., min_length=2)


class KeywordLines(BaseModel):
    """An entry's material for grouped keyword lines (#138). Hand-written; the
    selector only chooses and joins it. A line is either one frame with its
    ending, or two to four phrases joined as a list, with no ending: each
    phrase already says what was done with its keyword."""

    model_config = ConfigDict(extra="forbid")

    phrases: list[KeywordPhrase] = Field(..., min_length=2)
    frames: list[KeywordFrame] = Field(default_factory=list)
    #: Skill terms the entry's bullets match but that deliberately get no
    #: phrase: a wrong-sense match ("CAN"), a duplicate spelling, or a term
    #: another mechanism handles (the gated AI-tooling bullet). Every other
    #: term a bullet proves must have a phrase (tools/keyword_lines_check.py).
    skip: list[str] = Field(default_factory=list)


class _Entry(BaseModel):
    """Shared shape. A work entry and a project entry differ only in identity
    fields and whether they carry dates; both render as one block of bullets under
    one header, so the selector treats them identically."""

    id: str
    role_blocks: list[RoleBlock] = Field(..., min_length=1)
    keyword_lines: KeywordLines | None = None

    @model_validator(mode="after")
    def _unique_roles(self) -> "_Entry":
        _require_unique([rb.role for rb in self.role_blocks], f"role in '{self.id}'")
        if self.keyword_lines is not None:
            _check_keyword_lines(self)
        return self


class WorkExperience(_Entry):
    company: str
    actual_title: str
    safe_title_aliases: list[str]
    start_date: str  # YYYY-MM — drives the tenure bullet cap
    end_date: str  # YYYY-MM | present
    location: str | None = None
    #: Live demo where one exists, else the repo. Rendered in the entry line's
    #: right slot for FREELANCE entries only -- salaried work has no public
    #: artifact to link, so that slot shows dates instead (v3.2).
    link: str = ""
    #: ``employment`` entries are the operator's actual jobs and are
    #: force-included: a resume without them is not a resume. ``freelance``
    #: entries are separate engagements that compete on merit like projects do —
    #: any, all, or none may appear on a given resume — but they render under
    #: Work History rather than Projects, because that is what they are.
    employment_type: Literal["employment", "freelance"] = "employment"

    @model_validator(mode="after")
    def _check(self) -> WorkExperience:
        # Hard rule #6: a rendered title may only come from this allow-list, and the
        # operator's real title must be one of the safe options.
        if self.actual_title not in self.safe_title_aliases:
            raise ValueError(
                f"work_experience '{self.id}': actual_title "
                f"'{self.actual_title}' must be in safe_title_aliases"
            )
        # Every block alias is a title this entry may render under, so rule #6
        # requires safe_title_aliases to be their union -- otherwise a block could
        # put a title on the page that never passed the allow-list.
        union = {a for rb in self.role_blocks for a in rb.title_aliases}
        missing = sorted(union - set(self.safe_title_aliases))
        if missing:
            raise ValueError(
                f"work_experience '{self.id}': role_block title_aliases {missing} "
                "are not in safe_title_aliases (hard rule #6)"
            )
        # Freelance shows the label and link in the date slot, never dates, so
        # it need not carry any.
        for rb in self.role_blocks if self.employment_type == "employment" else ():
            if not rb.entry_dates:
                raise ValueError(
                    f"work_experience '{self.id}' block '{rb.role}': entry_dates "
                    "is required (the method: full-time work and internships must "
                    "show months AND years)"
                )
        return self


class Project(_Entry):
    name: str
    link: str = ""
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _no_dates(self) -> Project:
        for rb in self.role_blocks:
            if rb.entry_dates:
                raise ValueError(
                    f"project '{self.id}' block '{rb.role}': projects carry no dates"
                )
        return self


class Education(BaseModel):
    degree: str
    institution: str
    dates: str
    score: str | None = None


class Certification(BaseModel):
    id: str
    name: str
    verify_link: str
    bullets: list[str] = Field(default_factory=list)


class CertificationLine(BaseModel):
    """One line of the Certifications section (#375): ``issuer`` renders bold,
    then ``text`` ("IIT Madras (NPTEL):" + " DSA using Python, ... (Mar 2026)").
    ``link``: the page that proves it, shown as "View" at the end of the line."""

    issuer: str
    text: str
    link: str = ""

    @field_validator("link")
    @classmethod
    def _a_web_page(cls, v: str) -> str:
        v = v.strip()
        if v and not v.startswith("https://"):
            raise ValueError("a certification link must start with https://")
        return v


class SummarySlot(BaseModel):
    """A tool-slot line of the professional summary (#376).

    ``text`` holds ``{tools}``, filled per job from ``tools`` (preferred order):
    the asked ones first, then the rest, up to ``SummarySpec.slot_tools``.
    ``side`` (data | devops | ...) is a label for reading the pool, nothing more.
    """

    id: str
    side: str = ""
    text: str
    tools: list[str] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _has_tools_slot(self) -> SummarySlot:
        if "{tools}" not in self.text:
            raise ValueError(f"summary slot {self.id!r}: text has no {{tools}}")
        return self


class SummarySpec(BaseModel):
    """The professional summary (#376): an opening line, fixed main lines, and
    a pool of tool-slot lines the advert's keywords choose from.

    ``opening`` holds ``{title}``, one of ``titles`` -- the one the salaried
    entry's chosen title alias names, else the first. A main line may hold a
    ``{name}`` placeholder for each key of ``choices``: the first option the
    advert asks for, else the first option.
    """

    opening: str
    titles: list[str] = Field(..., min_length=1)
    main: list[str] = Field(default_factory=list)
    choices: dict[str, list[str]] = Field(default_factory=dict)
    slots: list[SummarySlot] = Field(default_factory=list)
    slot_count: int = 3
    slot_tools: int = 3

    @model_validator(mode="after")
    def _check(self) -> SummarySpec:
        _require_unique([s.id for s in self.slots], "summary slot id")
        for k, v in self.choices.items():
            if not v:
                raise ValueError(f"summary choice {k!r} has no options")
        return self


class CommonBullet(BaseModel):
    """A claim true of the operator regardless of any one repo (#30).

    Soft skills, ways of working, AI coding tools: written once here instead of
    once per role block, rendered only when the advert asks for one of its
    families, at most once per family per page.

    ``families`` are keys of ``MasterProfile.common_families``, which owns the
    trigger words. A bullet may cover one family ("communication") or several
    that read naturally together ("communication" + "collaboration"); when an
    advert asks for both, one combined line beats two single ones. The text must
    state a trigger of every family it claims, and none of a family it does not
    claim -- otherwise placing it would claim a keyword another pooled bullet
    needs, and which of the two rendered would come down to iteration order.

    ``hosts`` are the entries the claim is evidence of. A hosted bullet renders
    only under one of them, because the entry header is the claim's WHERE:
    "met the firm's partners weekly" printed under a different job is false.
    Empty means any entry (the AI coding tools, code review). ``roles`` narrows
    a variant to entries whose lead block is one of those roles, so a data-role
    page gets the data-flavoured wording; empty means any role.

    ``gated`` marks the AI-tooling bullet. It also opens on the advert's generic
    AI-assisted wording (``JDContext.ai_tooling_asked``), not only on a trigger in
    the checklist -- the behaviour the per-repo copies had under ``jd_gated_terms``.
    """

    id: str
    families: list[str] = Field(..., min_length=1)
    text: str
    hosts: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    gated: bool = False


class MasterProfile(BaseModel):
    """The whole profile.

    ``education`` and ``certifications`` are retained as the record of truth but
    render nowhere: the Headless template puts Education & Certificates in a static
    region the operator hand-writes into their template copy, capped at three lines
    (docs/PIVOT_V3.md D9). ``skills_pool`` and ``gap_skills`` are likewise machine input
    only -- nothing in either appears on a resume; every keyword that matters must
    also live inside a bullet.
    """

    personal: PersonalInfo
    meta: dict[str, Any] = Field(default_factory=dict)
    work_experience: list[WorkExperience]
    projects: list[Project]
    skills_pool: list[str] = Field(default_factory=list)
    gap_skills: list[dict[str, Any]] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    #: What the Certifications section prints (#375), in order. Empty: no section.
    certification_lines: list[CertificationLine] = Field(default_factory=list)
    #: The professional summary (#376). None: no summary section.
    summary: SummarySpec | None = None
    common_families: dict[str, list[str]] = Field(default_factory=dict)
    common_bullets: list[CommonBullet] = Field(default_factory=list)

    @property
    def entries(self) -> list[_Entry]:
        return [*self.work_experience, *self.projects]

    @model_validator(mode="after")
    def _unique_ids(self) -> MasterProfile:
        _require_unique([e.id for e in self.work_experience], "work_experience id")
        _require_unique([p.id for p in self.projects], "project id")
        _require_unique(
            [f"{e.id}::{rb.role}" for e in self.entries for rb in e.role_blocks],
            "role_block id",
        )
        # Bullet ids are the master_bullets PK, so they must be globally unique
        # across render sets AND recovery pools.
        _require_unique(
            [b.id for e in self.entries for rb in e.role_blocks for b in rb.all_bullets]
            + [c.id for c in self.common_bullets],
            "bullet id",
        )
        _check_common_bullets(
            self.common_families, self.common_bullets, {e.id for e in self.entries}
        )
        if not self.skills_pool:
            # A warning, not a raise. skills_pool renders nothing; it only feeds JD
            # parse repair and the dashboard's gap list. A legitimate extractor run
            # for a skill-less repo must still load.
            log.warning("master_profile_empty_skills_pool")
        _require_unique(self.skills_pool, "skill")
        return self


def _check_common_bullets(
    families: dict[str, list[str]], common: list[CommonBullet], entry_ids: set[str]
) -> None:
    """Every trigger belongs to one family, and every bullet says exactly the
    families it claims: a trigger of each, and none of any other family's.

    The second rule keeps the pool order-independent: an Agile line that also
    said "code review" would claim that family's keyword and bar the code-review
    line for the rest of the page.
    """
    from src.scorer.keywords import hit, norm

    owner: dict[str, str] = {}
    for fam, triggers in families.items():
        if not triggers:
            raise ValueError(f"common family '{fam}' has no triggers")
        for t in triggers:
            key = norm(t).strip()
            if owner.setdefault(key, fam) != fam:
                raise ValueError(f"duplicate common_bullets trigger: '{key}'")
    for c in common:
        for fam in c.families:
            if fam not in families:
                raise ValueError(f"common bullet '{c.id}' names unknown family '{fam}'")
        for h in c.hosts:
            if h not in entry_ids:
                raise ValueError(f"common bullet '{c.id}' has unknown host '{h}'")
        text = norm(c.text)
        said = {owner[k] for k in owner if hit(k, text)}
        missing = [f for f in c.families if f not in said]
        if missing and not c.gated:
            raise ValueError(
                f"common bullet '{c.id}' claims {missing} but states none of their "
                "triggers — it would be credited for a skill it never names"
            )
        extra = sorted(said - set(c.families))
        if extra:
            raise ValueError(
                f"common bullet '{c.id}' says a trigger of {extra} — families must "
                "not share a keyword"
            )


def _require_unique(values: list[str], label: str) -> None:
    seen: set[str] = set()
    for v in values:
        if v in seen:
            raise ValueError(f"duplicate {label}: '{v}'")
        seen.add(v)


def _shingles(text: str, n: int = 4) -> set[str]:
    """Every run of ``n`` words, lower-cased: a frame ending sharing one with a
    bullet restates it."""
    words = re.findall(r"[a-z0-9']+", text.lower())
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def _check_keyword_lines(entry: "_Entry") -> None:
    """#138 honesty and shape rules for an entry's ``keyword_lines``.

    A phrase may only say what its source bullet of THIS entry already proves,
    and must name its keyword; a frame may only hold this entry's phrases. The
    wording itself is the operator's to approve, not this check's.

    The words alone decide (``sense=False``): with the sense rule the check passed
    on the first load and failed on every later one in the same process, once the
    profile's lines were registered ("source 'lf_b3' does not say 'cloud'": every
    rebuilt resume failed in the endpoint, 2026-12-23)."""
    from src.scorer.keywords import matches, norm

    kl = entry.keyword_lines
    where = f"entry '{entry.id}' keyword_lines"
    texts = {b.id: b.text for rb in entry.role_blocks for b in rb.all_bullets}
    ids = [ph.id for ph in kl.phrases] + [f.id for f in kl.frames]
    _require_unique(ids, f"phrase/frame id in {where}")
    for i in ids:
        if not _PART_ID.match(i):
            raise ValueError(f"{where}: id '{i}' must be lower-case letters, digits or _")
    for ph in kl.phrases:
        if (ph.source is None) == (not (ph.evidence or "").strip()):
            raise ValueError(f"{where}: phrase '{ph.id}' needs exactly one of source (a bullet) or evidence")
        if ph.source is None:
            pass  # proved outside the profile: the evidence names where
        elif ph.source not in texts:
            raise ValueError(f"{where}: phrase '{ph.id}' source '{ph.source}' is not a bullet of this entry")
        elif not matches(ph.kw, norm(texts[ph.source]), sense=False):
            raise ValueError(f"{where}: phrase '{ph.id}': source '{ph.source}' does not say '{ph.kw}'")
        if not matches(ph.kw, norm(ph.text), sense=False):
            raise ValueError(f"{where}: phrase '{ph.id}' does not say its keyword '{ph.kw}'")
        if ph.text.rstrip().endswith((".", ",", ";")):
            raise ValueError(f"{where}: phrase '{ph.id}' is a clause; no closing punctuation")
    pids = {ph.id for ph in kl.phrases}
    shingles = {g for t in texts.values() for g in _shingles(t)}
    for f in kl.frames:
        if f.text.count("{kws}") != 1:
            raise ValueError(f"{where}: frame '{f.id}' needs exactly one {{kws}}")
        if not f.ending.strip().endswith("."):
            raise ValueError(f"{where}: frame '{f.id}' ending must end with a full stop")
        echo = sorted(_shingles(f.ending) & shingles)
        if echo:
            raise ValueError(
                f"{where}: frame '{f.id}' ending repeats a bullet of this entry: "
                f"'{echo[0]}'"
            )
        bad = sorted(set(f.allowed) - pids)
        if bad:
            raise ValueError(f"{where}: frame '{f.id}' allows unknown phrases {bad}")


# ---------------------------------------------------------------------------
# Desired-set builders (what the DB SHOULD contain, derived from the profile)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _DesiredBullet:
    id: str
    parent_id: str  # the ENTRY id — unchanged semantics
    parent_type: str  # experience | project | skill
    text: str
    tags: list[str]
    block_id: str | None  # "{entry_id}::{role}"
    role: str | None
    bullet_index: int | None  # position within its block's render set
    is_summary: bool  # bullets[0] of a block
    is_extra: bool  # from extra_bullets — the recovery pool


def desired_bullets(profile: MasterProfile) -> list[_DesiredBullet]:
    """Every row master_bullets should hold (block bullets + the skills pool).

    ``project_name`` rows are gone: project names fed the old name-cosine in
    ``score_project``, and projects are now scored through their role_block title
    aliases exactly like work entries.
    """
    out: list[_DesiredBullet] = []
    for entries, ptype in (
        (profile.work_experience, "experience"),
        (profile.projects, "project"),
    ):
        for entry in entries:
            for rb in entry.role_blocks:
                block_id = f"{entry.id}::{rb.role}"
                for i, b in enumerate(rb.bullets):
                    out.append(
                        _DesiredBullet(
                            b.id, entry.id, ptype, b.text, b.tags,
                            block_id, rb.role, i, i == 0, False,
                        )
                    )
                for b in rb.extra_bullets:
                    # No index and never a summary: the recovery pool is unordered
                    # and never leads an entry.
                    out.append(
                        _DesiredBullet(
                            b.id, entry.id, ptype, b.text, b.tags,
                            block_id, rb.role, None, False, True,
                        )
                    )
    for skill in profile.skills_pool:
        out.append(
            _DesiredBullet(
                f"skill::{skill}", SKILLS_PARENT, "skill", skill, [],
                None, None, None, False, False,
            )
        )
    return out


def desired_aliases(profile: MasterProfile) -> dict[str, tuple[str, str, str]]:
    """alias_id -> (parent_id, block_id, alias_text).

    Aliases hang off the BLOCK now, not the entry: each block targets its own title
    family, so the `data` block's aliases are not the `backend` block's. Projects
    gain aliases too, which they never had -- they are scored the same way as work
    entries now.

    The id embeds the alias text, so an edited alias is a remove+add (deactivate
    the old row, insert the new one) rather than an in-place update.
    """
    out: dict[str, tuple[str, str, str]] = {}
    for entry in profile.entries:
        for rb in entry.role_blocks:
            block_id = f"{entry.id}::{rb.role}"
            for alias in rb.title_aliases:
                out[f"{block_id}::alias::{alias}"] = (entry.id, block_id, alias)
    return out


# ---------------------------------------------------------------------------
# Pure diff brain
# ---------------------------------------------------------------------------


@dataclass
class SyncPlan:
    to_insert: list[str] = field(default_factory=list)
    to_update: list[str] = field(default_factory=list)  # content changed → re-embed
    to_reactivate: list[str] = field(default_factory=list)  # same content, was off
    to_deactivate: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)


def plan_sync(
    existing: dict[str, tuple[str, bool]], desired: dict[str, str]
) -> SyncPlan:
    """Diff DB state against desired state, keyed by id.

    ``existing``: id -> (content, is_active). ``desired``: id -> content.
    Items present in DB but not desired (and still active) are deactivated —
    never deleted (hard rule #17).
    """
    plan = SyncPlan()
    for id_, content in desired.items():
        if id_ not in existing:
            plan.to_insert.append(id_)
            continue
        old_content, active = existing[id_]
        if old_content != content:
            plan.to_update.append(id_)
        elif not active:
            plan.to_reactivate.append(id_)
        else:
            plan.unchanged.append(id_)
    for id_, (_content, active) in existing.items():
        if id_ not in desired and active:
            plan.to_deactivate.append(id_)
    return plan


# ---------------------------------------------------------------------------
# Rebuild
# ---------------------------------------------------------------------------


@dataclass
class RebuildReport:
    skipped: bool = False
    bullets_inserted: int = 0
    bullets_updated: int = 0
    bullets_reactivated: int = 0
    bullets_deactivated: int = 0
    summaries_inserted: int = 0
    summaries_updated: int = 0
    summaries_reactivated: int = 0
    summaries_deactivated: int = 0
    aliases_inserted: int = 0
    aliases_reactivated: int = 0
    aliases_deactivated: int = 0


def _get_meta(session: Session, key: str) -> str | None:
    row = session.get(MasterMeta, key)
    return row.value if row is not None else None


def _set_meta(session: Session, key: str, value: str) -> None:
    row = session.get(MasterMeta, key)
    if row is None:
        session.add(MasterMeta(key=key, value=value))
    else:
        row.value = value


def rebuild(
    session: Session,
    *,
    path: Path | None = None,
    embed_fn=None,
    force: bool = False,
) -> RebuildReport:
    """Validate the profile and reconcile the DB embeddings to it."""
    yaml_path = path or _YAML_PATH
    embed_fn = embed_fn or embed
    now = datetime.now(timezone.utc)

    # Skip on the CONTENT, not the file time: every runner downloads a fresh
    # copy of the profile, so its mtime always differs and the sync (which
    # reads every bullet's embedding back from the database) ran on every
    # poll, for nothing.
    mtime = str(os.path.getmtime(yaml_path))
    digest = hashlib.sha256(Path(yaml_path).read_bytes()).hexdigest()
    if not force and _get_meta(session, _META_SHA) == digest:
        return RebuildReport(skipped=True)

    with open(yaml_path) as f:
        raw = yaml.safe_load(f) or {}
    profile = MasterProfile.model_validate(raw)  # raises on schema violation

    # Canonical JSON: the structure source the loader reads (§3.2).
    json_path = _JSON_PATH if path is None else yaml_path.with_suffix(".json")
    json_path.write_text(json.dumps(profile.model_dump(), indent=2, sort_keys=True))

    report = RebuildReport()
    _sync_bullets(session, profile, embed_fn, now, report)
    _sync_aliases(session, profile, embed_fn, report)

    _set_meta(session, _META_MTIME, mtime)
    _set_meta(session, _META_SHA, digest)
    _set_meta(session, _META_PROCESSED, now.isoformat())
    return report


def _sync_bullets(session, profile, embed_fn, now, report) -> None:
    # Without embeddings: the plan compares text, and an update overwrites the
    # vector. Reading them back cost ~10 MB of database transfer (#201).
    rows = {r.bullet_id: r for r in session.scalars(
        select(MasterBullets).options(defer(MasterBullets.embedding))).all()}
    desired = {d.id: d for d in desired_bullets(profile)}
    plan = plan_sync(
        {bid: (r.text, r.is_active) for bid, r in rows.items()},
        {d.id: d.text for d in desired.values()},
    )
    for bid in plan.to_insert:
        d = desired[bid]
        session.add(
            MasterBullets(
                bullet_id=d.id, parent_id=d.parent_id, parent_type=d.parent_type,
                text=d.text, tags=d.tags, embedding=embed_fn(d.text), is_active=True,
                block_id=d.block_id, role=d.role, bullet_index=d.bullet_index,
                is_summary=d.is_summary, is_extra=d.is_extra,
            )
        )
        report.bullets_inserted += 1
    for bid in plan.to_update:
        d, r = desired[bid], rows[bid]
        r.text = d.text
        r.embedding = embed_fn(d.text)
        r.parent_id, r.parent_type, r.tags = d.parent_id, d.parent_type, d.tags
        r.block_id, r.role, r.bullet_index = d.block_id, d.role, d.bullet_index
        r.is_summary, r.is_extra = d.is_summary, d.is_extra
        r.is_active, r.deactivated_at, r.updated_at = True, None, now
        report.bullets_updated += 1
    for bid in plan.to_reactivate:
        # Same text, previously deactivated. Its block metadata may still have
        # moved (a bullet reassigned to another role_block keeps its id and its
        # wording), so refresh those alongside the flag.
        d, r = desired[bid], rows[bid]
        r.block_id, r.role, r.bullet_index = d.block_id, d.role, d.bullet_index
        r.is_summary, r.is_extra = d.is_summary, d.is_extra
        r.is_active, r.deactivated_at, r.updated_at = True, None, now
        report.bullets_reactivated += 1
    for bid in plan.to_deactivate:
        r = rows[bid]
        r.is_active, r.deactivated_at = False, now
        report.bullets_deactivated += 1


def _sync_aliases(session, profile, embed_fn, report) -> None:
    rows = {r.id: r for r in session.scalars(
        select(MasterTitleAliases).options(defer(MasterTitleAliases.embedding))).all()}
    desired = desired_aliases(profile)
    plan = plan_sync(
        # Alias content == its id (alias text is baked into the id), so a
        # changed alias is insert+deactivate, never an in-place update.
        {aid: (aid, r.is_active) for aid, r in rows.items()},
        {aid: aid for aid in desired},
    )
    for aid in plan.to_insert:
        parent_id, block_id, alias = desired[aid]
        session.add(
            MasterTitleAliases(
                id=aid, parent_id=parent_id, block_id=block_id, alias=alias,
                embedding=embed_fn(alias), is_active=True,
            )
        )
        report.aliases_inserted += 1
    for aid in plan.to_reactivate:
        rows[aid].is_active = True
        report.aliases_reactivated += 1
    for aid in plan.to_deactivate:
        rows[aid].is_active = False
        report.aliases_deactivated += 1


# ---------------------------------------------------------------------------
# Candidate loader — JSON structure + DB embeddings → scorer.Profile
# ---------------------------------------------------------------------------


_ROWS_CACHE_DIR = _ROOT / "data" / "cache"
_BULLET_FIELDS = ("bullet_id", "parent_id", "parent_type", "text")
_ALIAS_FIELDS = ("id", "parent_id", "block_id", "alias")


def _pack(vec: Any) -> str | None:
    import numpy as np

    return None if vec is None else base64.b64encode(np.asarray(vec, dtype=np.float32).tobytes()).decode()


def _unpack(text: str | None) -> list[float] | None:
    import numpy as np

    return None if text is None else np.frombuffer(base64.b64decode(text), dtype=np.float32).tolist()


def _older_rows(session: Session, profile: MasterProfile, json_path: Path) -> tuple[list, list]:
    """The rows of the older style's profile: its bullets were switched off, never deleted, and their text and
    embeddings are as they were. Kept on disk like the active ones (:func:`_active_rows`), under the file's hash."""
    path = _ROWS_CACHE_DIR / f"older_rows_{hashlib.sha256(json_path.read_bytes()).hexdigest()[:16]}.json"
    if path.exists() and (kept := _read_rows(path)):
        return kept
    ids = [d.id for d in desired_bullets(profile)]
    bullets = list(session.scalars(select(MasterBullets).where(MasterBullets.bullet_id.in_(ids))).all())
    aliases = list(session.scalars(select(MasterTitleAliases).where(
        MasterTitleAliases.id.in_(list(desired_aliases(profile))))).all())
    if len(bullets) < len(ids):
        log.warning("older_style_bullets_missing", missing=len(ids) - len(bullets))
    else:
        _keep_rows(path, bullets, aliases)
    return bullets, aliases


def _active_rows(session: Session) -> tuple[list, list]:
    """The active bullet and title-alias rows, with their embeddings.

    They change only when :func:`rebuild` writes them, so they are kept on
    disk under the rebuild's content hash and time (``master_meta``), and a
    run reads the database's ~15 MB of embeddings only after a rebuild: it
    was the largest share of each run's network transfer (#201). The polls
    keep the file between runs with the Actions cache. float32, as stored,
    so the vectors are exact.
    """
    sha, done = _get_meta(session, _META_SHA), _get_meta(session, _META_PROCESSED)
    path = None
    if sha and done:
        tag = hashlib.sha256(f"{sha}|{done}".encode()).hexdigest()[:16]
        path = _ROWS_CACHE_DIR / f"profile_rows_{tag}.json"
        if path.exists():
            if kept := _read_rows(path):
                return kept
    bullets = session.scalars(select(MasterBullets).where(MasterBullets.is_active.is_(True))).all()
    aliases = session.scalars(select(MasterTitleAliases).where(MasterTitleAliases.is_active.is_(True))).all()
    if path is not None:
        for old in _ROWS_CACHE_DIR.glob("profile_rows_*.json"):
            old.unlink(missing_ok=True)
        _keep_rows(path, bullets, aliases)
    return list(bullets), list(aliases)


def _read_rows(path: Path) -> tuple[list, list] | None:
    try:
        data = json.loads(path.read_text())
        return ([MasterBullets(**{**d, "embedding": _unpack(d["embedding"])}) for d in data["bullets"]],
                [MasterTitleAliases(**{**d, "embedding": _unpack(d["embedding"])}) for d in data["aliases"]])
    except Exception as exc:  # noqa: BLE001 - a bad cache file is just a miss
        log.warning("profile_rows_cache_unreadable", path=str(path), error=str(exc))
        return None


def _keep_rows(path: Path, bullets, aliases) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({
            "bullets": [{**{f: getattr(b, f) for f in _BULLET_FIELDS}, "embedding": _pack(b.embedding)}
                        for b in bullets],
            "aliases": [{**{f: getattr(a, f) for f in _ALIAS_FIELDS}, "embedding": _pack(a.embedding)}
                        for a in aliases],
        }))
        tmp.replace(path)
    except OSError as exc:
        log.warning("profile_rows_cache_unwritable", path=str(path), error=str(exc))


def _vec(value: Any) -> Vector:
    return list(value) if value is not None else []


def load_profile(session: Session, *, json_path: Path | None = None) -> Profile:
    """Build the Layer-4 :class:`Profile` from the canonical JSON + DB rows.

    Structure (headers, dates, which bullet sits in which block) comes from the
    JSON; embeddings come from the DB, joined by id. Assumes :func:`rebuild` has
    run.

    Only ACTIVE bullets are loaded, so a bullet removed from the YAML disappears
    from selection without ever being deleted — and any older ``selection_json``
    that references it still resolves against the JSON structure.
    """
    from src.config import older_style
    from src.resume_style import profile_json

    older = json_path is None and older_style()
    path = json_path or (profile_json() if older else _JSON_PATH)
    if not path.exists():
        raise MasterProfileError(
            f"{path.name} not found — run `python -m src.cli.reparse` first"
        )
    profile = MasterProfile.model_validate(json.loads(path.read_text()))

    bullet_rows, alias_rows = _older_rows(session, profile, path) if older else _active_rows(session)
    rows: dict[str, MasterBullets] = {}
    skills: list[SkillCand] = []
    for b in bullet_rows:
        if b.parent_type == "skill":
            skills.append(SkillCand(b.text, _vec(b.embedding)))
            from src.state import registry

            # Skills-pool lines are profile text too (gap skills read them).
            registry.remember_profile_text(b.text)
        else:
            rows[b.bullet_id] = b

    aliases_by_block: dict[str, list[MasterTitleAliases]] = defaultdict(list)
    for a in alias_rows:
        aliases_by_block[a.block_id or a.parent_id].append(a)

    def _blocks(entry) -> list[RoleBlockCand]:
        out: list[RoleBlockCand] = []
        for rb in entry.role_blocks:
            block_id = f"{entry.id}::{rb.role}"
            bullets: list[BulletCand] = []
            for i, b in enumerate(rb.all_bullets):
                row = rows.get(b.id)
                if row is None:
                    # Deactivated, or the DB is not synced yet. Skipping keeps
                    # selection honest rather than scoring a zero vector as if it
                    # were a genuine non-match.
                    continue
                bullets.append(
                    BulletCand(
                        id=b.id,
                        text=b.text,
                        embedding=_vec(row.embedding),
                        block_id=block_id,
                        role=rb.role,
                        is_summary=(i == 0 and b.id == rb.summary_bullet_id),
                        is_extra=i >= len(rb.bullets),
                    )
                )
            arows = aliases_by_block.get(block_id, [])
            out.append(
                RoleBlockCand(
                    block_id=block_id,
                    role=rb.role,
                    role_fit=rb.role_fit,
                    entry_header=rb.entry_header,
                    entry_dates=rb.entry_dates or "",
                    checklist=tuple(rb.checklist),
                    title_aliases=[a.alias for a in arows] or list(rb.title_aliases),
                    alias_embeddings=[_vec(a.embedding) for a in arows],
                    bullets=bullets,
                )
            )
        return out

    work = [
        EntryCand(
            id=e.id,
            kind="work",
            label=e.company,
            blocks=_blocks(e),
            actual_title=e.actual_title,
            safe_title_aliases=list(e.safe_title_aliases),
            start_date=e.start_date,
            end_date=e.end_date,
            employment_type=e.employment_type,
            link=e.link,
            lines=e.keyword_lines,
        )
        for e in profile.work_experience
    ]
    projects = [
        EntryCand(id=p.id, kind="project", label=p.name, blocks=_blocks(p), link=p.link,
                  lines=p.keyword_lines)
        for p in profile.projects
    ]
    # Common bullets need no embedding: they are placed on keyword evidence alone,
    # after the per-entry search, so nothing ranks them by cosine.
    common = [
        CommonCand(
            id=c.id, families=tuple(c.families), text=c.text,
            triggers=tuple(
                (f, t) for f in c.families for t in profile.common_families[f]
            ),
            hosts=tuple(c.hosts), roles=tuple(c.roles), gated=c.gated,
        )
        for c in profile.common_bullets
    ]
    return Profile(work=work, projects=projects, skills=skills, common=common,
                   summary=profile.summary)
