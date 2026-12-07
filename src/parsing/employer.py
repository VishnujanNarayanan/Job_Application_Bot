"""The advert's own employer is not one of its skills (#278).

"UiPath is hiring", "Okta is looking for", "American Express ...": the
employer's name, or a word inside it ("Express"), was read as a skill the job
asks for. A skill is dropped when every place the advert names it lies inside
a mention of the employer's own name; a skill the advert also names elsewhere
("experience with Express.js") stays.
"""

from __future__ import annotations

import re

#: Words a company name may end in that adverts often leave out.
_SUFFIXES = re.compile(
    r"(?:[\s,]+(?:inc|incorporated|ltd|limited|llc|llp|plc|pvt|private|corp|corporation|co|company"
    r"|gmbh|ag|sa|bv|technologies|technology|solutions|software|labs|group|india|global))+\.?$",
    re.IGNORECASE)


def _names(company: str) -> list[str]:
    """The employer's name as an advert may write it: in full and without its
    legal or generic suffix ("UiPath Inc." -> "UiPath Inc.", "UiPath")."""
    full = (company or "").strip()
    if len(full) < 2:
        return []
    short = _SUFFIXES.sub("", full).strip()
    return list(dict.fromkeys(n for n in (full, short) if len(n) >= 2))


def _spans(name: str, text: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(rf"(?<![\w+#.-]){re.escape(name)}(?![\w+#-]|\.\w)",
                                          text, re.IGNORECASE)]


def drop_employer(skills: list[str], company: str | None, text: str) -> list[str]:
    """``skills`` without those the advert names only as part of the employer's
    own name. Order kept. ``text`` is the cleaned advert."""
    names = _names(company or "")
    if not names or not skills:
        return list(skills)
    keys = {n.casefold() for n in names}
    employer = [s for n in names for s in _spans(n, text)]
    out = []
    for skill in skills:
        own = _spans(skill, text)
        if own and employer:
            # Every mention lies inside the employer's name ("Express" in "American Express").
            only_employer = all(any(x <= a and b <= y for x, y in employer) for a, b in own)
        else:
            # Not found as written: only the employer's exact name can go.
            only_employer = skill.casefold() in keys
        if not only_employer:
            out.append(skill)
    return out
