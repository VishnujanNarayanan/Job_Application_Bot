"""Is a job one the operator is after (#434): data, DevOps / cloud / platform, AI / ML, Python / backend?

The title decides where it is clear, and the advert is asked where a title's word can mean something else:
"backend" may be Java or PHP only, "cloud" a product's name (SAP Analytics Cloud), "AI" an office job.
Any other title (full stack, software engineer, analyst) counts only when the advert itself is mostly
data or cloud work, by the skills it names (``src.core_skills``) among all the skills it names.

Words and limits: ``target_jobs`` in config/config.yaml.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from typing import Any


KINDS = ("data", "devops", "ai", "python")


@lru_cache(maxsize=1)
def _all_terms() -> tuple[tuple[str, str], ...]:
    from src.state import registry

    return tuple((t, t.casefold()) for t in registry.reader_terms())


def _skills(title: str, description: str) -> set[str]:
    """Every skill the advert names, of any kind."""
    from src.parser import clean_ad_text
    from src.parsing.dictionary import skill_text
    from src.state import registry
    from src.state.vocabulary import scan

    text = f"{title}\n{description}"
    read = f"{title}\n{skill_text(clean_ad_text(description))}"
    return set(registry.skills_of(scan(read, _all_terms(), admit=lambda t: registry.claims(t, text)), text))


def title_kinds(title: str, rules: Any) -> list[str]:
    title = (title or "").replace("_", " ")
    words = rules.get("titles") or {}
    return [kind for kind in KINDS if any(re.search(p, title, re.I) for p in words.get(kind) or [])]


def kind(title: str | None, description: str | None, rules: Any) -> str | None:
    """data / devops / ai / python: the kind of target job this is. None: not one."""
    from src import core_skills
    from src.ats_pipeline import role_family

    title, description = title or "", description or ""
    named = title_kinds(title, rules)
    if "data" in named:
        return "data"
    if role_family(title) in ("nontech", "exec", "manager"):
        return None
    if named and len(description) < 300:  # too short to ask
        return named[0]
    skills = _skills(title, description)
    core = Counter(core_skills.named(title, description, general=False).values())
    data, both, every = core["data"], sum(core.values()), max(len(skills), 1)
    if "devops" in named and both / every >= float(rules.get("devops_share", 0.15)):
        return "devops"
    if "ai" in named and ("Python" in skills or both >= 2):
        return "ai"
    if "python" in named and "Python" in skills:
        return "python"
    if data >= int(rules.get("data_skills", 3)) and data / every >= float(rules.get("data_share", 0.15)):
        return "data"
    if both >= int(rules.get("cloud_skills", 8)) and both / every >= float(rules.get("cloud_share", 0.4)):
        return "devops"
    return None


def near(title: str | None, description: str | None, rules: Any) -> bool:
    """Not on target but close enough to apply to, with the older résumé (operator, 2026-12-27): full stack; an
    advert with a fair part of data work; one heavy in cloud skills that names Python; or a target title whose
    advert bears it out only in part. Asked after :func:`kind`."""
    from src import core_skills
    from src.ats_pipeline import role_family

    title, description, limits = title or "", description or "", rules.get("near") or {}
    if not limits or role_family(title) in ("nontech", "exec", "manager"):
        return False
    if any(re.search(p, title, re.I) for p in limits.get("titles") or []):
        return True
    skills = _skills(title, description)
    core = Counter(core_skills.named(title, description, general=False).values())
    data, both, every = core["data"], sum(core.values()), max(len(skills), 1)
    return (bool(title_kinds(title, rules)) and both >= int(limits.get("named_skills", 3))
            or data >= int(limits.get("data_skills", 3)) and data / every >= float(limits.get("data_share", 0.1))
            or "Python" in skills and both >= int(limits.get("cloud_skills", 8))
            and both / every >= float(limits.get("cloud_share", 0.25)))


__all__ = ["kind", "near", "title_kinds"]
