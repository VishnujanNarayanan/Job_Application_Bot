"""The professional summary, chosen per job (#376).

Shape (operator, 2026-12-22): an opening line naming the role, the fixed main
lines (what data and DevOps adverts both ask: cloud, CI/CD with Git, Python,
monitoring, working with people), ``slot_count`` tool-slot lines picked from a
pool written for both sides, and at most ONE built line (#138 frames/phrases)
for asked keywords that neither the page nor the summary shows yet.

Slots are picked greedily by the weight of asked keywords they add to what the
page and the summary already show; ties keep the pool's order. Each slot names
its asked tools first, then its other tools, up to ``slot_tools``.

Repetition (operator, 2026-12-22): a tool word appears at most
``selection.summary.max_tool_repeats`` times on the page. An entry's FIRST
bullet does not count toward it -- it introduces the entry and is read anyway.
A slot drops a tool already at the limit; a slot left with no tool is skipped.

Nothing here reads the database or calls a model: same inputs, same summary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from src.config import settings
from src.scorer.grouped_lines import _Cand, build_lines, compose
from src.scorer.keywords import Keyword, covered_by, norm, weight_of


@dataclass
class Summary:
    """``opening`` still holds ``{title}``: the title is chosen with the entry's
    title alias at build time (``fill_title``)."""

    opening: str = ""
    lines: list[str] = field(default_factory=list)
    #: Slot ids chosen, in order, and the asked keywords each added.
    slots: list[tuple[str, list[str]]] = field(default_factory=list)
    #: Asked keywords the built line added ([] when there is none).
    built: list[str] = field(default_factory=list)
    #: The advert's track title ("Data Engineer", "DevOps Engineer", "Cloud
    #: Engineer") or "" when its title names none; the opening and the salaried
    #: entry's heading use it (one story on the page).
    title: str = ""

    def text(self) -> str:
        return " \n ".join([self.opening.replace("{title}", ""), *self.lines])


def _cfg() -> Any:
    return getattr(settings.selection, "summary", None)


def enabled() -> bool:
    cfg = _cfg()
    return bool(cfg is not None and getattr(cfg, "enabled", False))


def max_repeats() -> int:
    cfg = _cfg()
    return int(getattr(cfg, "max_tool_repeats", 0) or 0) if cfg is not None else 0


def times(tool: str, text: str) -> int:
    """How often ``tool`` appears in ``text`` as a whole word or phrase."""
    return len(re.findall(r"(?<![\w/])" + re.escape(tool) + r"(?![\w/])", text, re.I))


def list_tools(tools: Sequence[str]) -> str:
    tools = list(tools)
    if len(tools) <= 1:
        return "".join(tools)
    return ", ".join(tools[:-1]) + " and " + tools[-1]


_DATA_WORDS = ("data", "etl", "elt", "analytics", "warehouse", "bi ", "big data")
_DEVOPS_WORDS = ("devops", "dev ops", "sre", "site reliability", "platform", "release",
                 "build", "infrastructure", "kubernetes", "automation", "ci/cd")
_CLOUD_WORDS = ("cloud", "aws", "azure", "gcp")


def track_of(advert_title: str | None) -> str:
    """The track an advert's title names: "data", "devops", "cloud" or "".

    Data wins when named ("Sr Data Engineer (AWS | Multi-Cloud)" is a data job);
    otherwise whichever of DevOps or cloud the title names first ("Cloud
    Engineer, Platform Engineering & DevOps" is a cloud job)."""
    low = f" {(advert_title or '').lower()} "
    if any(re.search(r"(?<![a-z])" + re.escape(w.strip()) + r"(?![a-z])", low) for w in _DATA_WORDS):
        return "data"

    def first(words):
        hits = [m.start() for w in words
                for m in re.finditer(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low)]
        return min(hits) if hits else None

    dv, cl = first(_DEVOPS_WORDS), first(_CLOUD_WORDS)
    if dv is None and cl is None:
        return ""
    if cl is None or (dv is not None and dv < cl):
        return "devops"
    return "cloud"


#: Which summary slots serve a track (slots are written for "data" or "devops";
#: cloud jobs read the DevOps side: IaC, containers, monitoring, security).
_TRACK_SIDE = {"data": "data", "devops": "devops", "cloud": "devops"}


def title_for(titles: Sequence[str], track: str, alias: str = "") -> str:
    """The title to show: the track's own title when the advert names a track,
    else the one the salaried entry's chosen alias names, else the first."""
    want = {"data": "data", "devops": "devops", "cloud": "cloud"}.get(track)
    if want:
        hit = next((t for t in titles if want in t.lower()), None)
        if hit:
            return hit
    low = (alias or "").lower()
    return next((t for t in titles if t.lower() in low), titles[0] if titles else "")


def fill_title(opening: str, titles: Sequence[str], alias: str, track: str = "") -> str:
    """``{title}``: see :func:`title_for`."""
    return opening.replace("{title}", title_for(titles, track, alias))


def swap_title(header: str, titles: Sequence[str], title: str) -> str:
    """The salaried entry's heading with its title replaced by ``title``
    ("Data Engineer at Acme Corp" -> "DevOps Engineer at Acme Corp")."""
    if not title:
        return header
    for t in sorted(titles, key=len, reverse=True):
        if header.lower().startswith(t.lower()):
            return title + header[len(t):]
    return header


def _fill_choices(text: str, choices: dict[str, list[str]], says) -> str:
    for key, options in choices.items():
        ph = "{" + key + "}"
        if ph in text:
            pick = next((o for o in options if says(o)), options[0])
            text = text.replace(ph, pick)
    return text


def build_summary(
    spec: Any,
    keywords: Sequence[Keyword],
    page_bullets: Sequence[Sequence[str]],
    entry_lines: Sequence[tuple[str, Any]] = (),
    advert_title: str | None = None,
) -> Summary:
    """The summary for one job.

    ``page_bullets`` is each page entry's bullet texts in order (the first one
    is exempt from the repetition count); ``entry_lines`` is ``(entry_id,
    KeywordLines)`` for the page's entries, best first, for the built line.
    """
    if spec is None:
        return Summary()
    kws = tuple(keywords)
    track = track_of(advert_title)
    side = _TRACK_SIDE.get(track)
    title = title_for(list(spec.titles), track) if track else ""

    def says(text: str) -> set[str]:
        return covered_by(norm(text), kws)

    page_text = " \n ".join(t for texts in page_bullets for t in texts)
    counted = " \n ".join(t for texts in page_bullets for t in list(texts)[1:])
    limit = max_repeats()

    opening = spec.opening
    main = [_fill_choices(m, spec.choices, lambda o: bool(says(o))) for m in spec.main]
    shown = says(page_text) | says(" \n ".join([opening.replace("{title}", ""), *main]))
    so_far = " \n ".join(main)

    def slot_line(slot) -> tuple[str, set[str]] | None:
        tools = list(slot.tools)
        if limit:
            tools = [t for t in tools if times(t, counted + " \n " + so_far) < limit]
        if not tools:
            return None
        asked = [t for t in tools if says(t)]
        n = max(len(asked), min(int(spec.slot_tools), len(tools)))
        pick = list(dict.fromkeys([*asked, *tools]))[:n]
        line = slot.text.replace("{tools}", list_tools(pick))
        return line, says(line) - shown

    chosen: list[tuple[str, list[str]]] = []
    lines = list(main)
    pool = list(spec.slots)
    for _ in range(max(0, int(spec.slot_count))):
        # Ranked by: adds an asked keyword at all; serves the advert's track;
        # how much new asked weight it adds; how much of the advert it speaks to
        # even where the bullets already say it. Pool order breaks what is left.
        # Without the track step every slot ties at 0 whenever the bullets
        # already show the asked tools, and the pool's first (data) slots won on
        # DevOps adverts (2026-12-23).
        best = None
        for i, slot in enumerate(pool):
            got = slot_line(slot)
            if got is None:
                continue
            w = weight_of(got[1], kws)
            key = (w > 0, bool(side) and getattr(slot, "side", None) == side, w,
                   weight_of(says(got[0]), kws), -i)
            if best is None or key > best[0]:
                best = (key, i, slot, *got)
        if best is None:
            break
        _, i, slot, line, new = best
        pool.pop(i)
        lines.append(line)
        chosen.append((slot.id, sorted(new)))
        shown |= says(line)
        so_far += " \n " + line

    built = _built_line(kws, shown, entry_lines)
    built_new: list[str] = []
    if built is not None:
        lines.append(built[0])
        built_new = sorted(built[1])
    return Summary(opening=opening, lines=lines, slots=chosen, built=built_new, title=title)


def _built_line(
    keywords: tuple[Keyword, ...], shown: set[str], entry_lines: Sequence[tuple[str, Any]]
) -> tuple[str, set[str]] | None:
    """One frame/phrase line for asked keywords nothing shows yet: the entry
    whose phrases save the most weight writes it (#138's own packing)."""
    gl = getattr(settings.selection, "grouped_lines", None)
    max_chars = int(getattr(gl, "max_chars", 172) or 172)
    overflow = int(getattr(gl, "overflow_chars", 0) or 0)
    min_phrases = int(getattr(gl, "min_phrases", 3) or 3)
    min_groups = int(getattr(gl, "phrase_min_groups", 3) or 3)
    weights = {k.token: k.weight for k in keywords}
    top = max(weights.values(), default=0.0)
    required = {k.token for k in keywords
                if k.required or (k.required is None and k.weight >= top - 1e-9)}
    best = None
    for entry_id, kl in entry_lines:
        if kl is None:
            continue
        cands = []
        for ph in kl.phrases:
            hits = covered_by(norm(ph.text), keywords)
            new = hits - shown
            if not new or hits & shown - covered_by(norm(ph.kw), keywords):
                continue
            cands.append(_Cand(ph, hits, new, weight_of(new, keywords)))
        if not cands:
            continue
        got = build_lines(
            entry_id, kl, shown, cands, weights=weights, max_lines=1,
            max_chars=max_chars, overflow_chars=overflow, min_phrases=min_phrases,
            phrase_min_groups=min_groups, priority=required - shown,
        )
        if not got:
            continue
        parts, new = got[0]
        w = (len(new & required), weight_of(new, keywords))
        if best is None or w > best[0]:
            best = (w, compose(kl, parts), new)
    if best is None:
        return None
    return best[1], best[2]
