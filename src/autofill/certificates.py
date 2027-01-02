"""What a form may ask about one certificate that it read from the resume: who gave it, when, and where it can be checked (#444)."""

from __future__ import annotations

import re
from typing import Any

from src.autofill.matcher import norm

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_WHEN = re.compile(r"\b(date|when|issued on|received|recieved|completed|obtained|awarded)\b", re.I)
_ENDS = re.compile(r"\b(expir\w*|valid (un)?til|end date|renew\w*)\b", re.I)
_WHO = re.compile(r"\b(organi[sz]ation|issue[rd]( by)?|issuing|institut\w+|provider|authority|awarded by|given by|company|school)\b", re.I)
_WHERE = re.compile(r"\b(url|link|credential|verif\w+)\b", re.I)


def line_of(about: str, lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one certificate that ``about`` names. What fits two is none of them."""
    words = norm(about)
    if len(words) < 5:
        return None
    hits = [x for x in lines if f" {words} " in f" {norm(x.get('text'))} "] or \
           [x for x in lines if norm(re.split(r"[,(]", str(x.get("text") or ""))[0]) in words]
    return hits[0] if len(hits) == 1 else None


def told(about: str, question: str, lines: list[dict[str, Any]]) -> str | None:
    """The answer to ``question`` about the certificate ``about``, or None where the facts do not say."""
    x = line_of(about, lines)
    if not x or _ENDS.search(question):
        return None
    if _WHERE.search(question):
        return x.get("link") or None
    if _WHEN.search(question) and not re.search(r"\bby\b", question, re.I):
        m = re.search(r"\b([A-Za-z]{3})[a-z]* (\d{4})\b(?!.*\d{4})", str(x.get("text") or ""))
        return f"{m[2]}-{_MONTHS.index(m[1].lower()) + 1:02d}-01" if m and m[1].lower() in _MONTHS else None
    if _WHO.search(question):
        return str(x.get("issuer") or "").strip().rstrip(":").strip() or None
    return None
