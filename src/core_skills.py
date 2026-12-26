"""Which core data, DevOps and cloud skills an advert names (#412), without AI.

``config/core_skills.yaml`` lists them by registry name. The advert is read the way the parser reads it
(``vocabulary.scan``: whole words, longest name first, sense words only where the advert shows the sense)
and each hit is turned into the skill it means, so a skill counts once however it is spelt.

Only names that can matter are searched for: the core skills' own spellings, and every longer registry
name one of them sits in, because a longer name claims its words. That is a tenth of the registry, with
the same answer as reading all of it (tests/test_core_skills.py).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parents[1] / "config" / "core_skills.yaml"
GENERAL = "general"
_SEP = re.compile(r"[\s-]+")


def _key(skill: str) -> str:
    from src.scorer.keywords import canonical_key

    return canonical_key(skill) or skill.casefold()


@lru_cache(maxsize=1)
def _core() -> dict[str, tuple[str, str]]:
    """{a core skill's key: (its name in the file, its group)}."""
    raw = yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
    return {_key(str(s)): (str(s), group) for group, skills in raw.items() for s in skills}


def groups() -> dict[str, str]:
    """{a core skill's key: its group}: data, devops, cloud or general."""
    return {k: group for k, (_name, group) in _core().items()}


@lru_cache(maxsize=1)
def _terms() -> tuple[tuple[str, str], ...]:
    from src.state import registry

    core, reg = _core(), registry.load()
    every = {t.casefold(): t for t in (*registry.reader_terms(), *(name for name, _group in core.values()))}
    own = {k for k, t in every.items() if any(_key(s) in core for s in reg.skills(t))}
    compact = {_SEP.sub("", k) for k in own}
    inside = re.compile("|".join(re.escape(k) for k in sorted(compact, key=len)))
    return tuple((t, k) for k, t in every.items() if k in own or inside.search(_SEP.sub("", k)))


def named(title: str, description: str, *, general: bool = True) -> dict[str, str]:
    """{core skill the title or description names: its group}, each once."""
    from src.parser import clean_ad_text
    from src.parsing.dictionary import skill_text
    from src.state import registry
    from src.state.vocabulary import scan

    text = f"{title or ''}\n{description or ''}"
    read = f"{title or ''}\n{skill_text(clean_ad_text(description or ''))}"
    found = scan(read.replace("_", " "), _terms(), admit=lambda t: registry.claims(t, text))
    out = {}
    for skill in registry.skills_of(found, text):
        name, group = _core().get(_key(skill), ("", ""))
        if name and (general or group != GENERAL):
            out[name] = group
    return out
