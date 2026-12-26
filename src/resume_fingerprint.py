"""Which résumé a file is, whenever it was rendered (#353).

Every tailored PDF has the same file name, so the name tells nothing. Its bytes do, except for the
parts LibreOffice writes fresh on every render (2026-12-24: two renders of one job's résumé differed
only in these): the creation/modification dates, the document ID and its checksum. The fingerprint is
the SHA-256 of the bytes with those blanked: the same résumé rendered twice has one fingerprint, two
different résumés never share one.
"""

from __future__ import annotations

import hashlib
import re

_VOLATILE = re.compile(
    rb"(<xmp:(?:CreateDate|ModifyDate|MetadataDate)>)[^<]*"
    rb"|(/(?:CreationDate|ModDate)\s*\()[^)]*"
    rb"|(/ID\s*\[)[^\]]*"
    rb"|(/DocChecksum\s*/)[0-9A-Fa-f]+")


def fingerprint(data: bytes) -> str:
    """A short id of the résumé in ``data`` (a PDF), the same for every render of it."""
    stable = _VOLATILE.sub(lambda m: next(g for g in m.groups() if g is not None), data or b"")
    return hashlib.sha256(stable).hexdigest()[:16]
