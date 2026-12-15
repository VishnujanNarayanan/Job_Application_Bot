"""Questions a site refused to leave empty (#290).

The userscript leaves an optional question it cannot answer empty (or the operator chose "Leave it
empty"). When Submit then comes back with that question flagged, the site wants it after all: it is
kept here, and every later form that asks it gets it as *required*. The matcher then fills a saved
answer, or the job waits and the question is asked on the questions bot.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

PATH = ROOT / "data" / "atsapply" / "demanded.json"


def key(question: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", (question or "").lower().replace("*", ""))).strip()[:160]


def load(path: Path | None = None) -> dict[str, Any]:
    try:
        return json.loads((path or PATH).read_text())
    except (OSError, ValueError):
        return {}


def note(questions: list[str], job_id: str, path: Path | None = None) -> list[str]:
    """Keep these questions as required. Returns the ones that were new."""
    p = path or PATH
    known = load(p)
    new = []
    for q in questions:
        k = key(q)
        if k and k not in known:
            known[k] = {"question": q[:300], "job_id": job_id, "at": datetime.now().isoformat(timespec="seconds")}
            new.append(q)
    if new:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(known, indent=1, ensure_ascii=False))
    return new


def flagged(fields: list[dict[str, Any]], reasons: list[str]) -> list[str]:
    """Questions the operator's side left empty and not required that the site's refusal names."""
    said = key(" | ".join(reasons))
    out = []
    for f in fields:
        q = (f.get("question") or "").strip()
        k = key(q)
        if not k or f.get("required") or (f.get("value") not in ("", None, [], False)) or f.get("kind") == "file":
            continue
        # The question's opening words (a site's message cuts long ones) in the refusal.
        if k[:60] in said or (len(k) > 25 and k[:25] in said):
            out.append(q)
    return list(dict.fromkeys(out))


def mark(body: str, path: Path | None = None) -> str:
    """A /autofill/match request with every demanded question set required."""
    known = load(path)
    if not known:
        return body
    try:
        data = json.loads(body)
    except ValueError:
        return body
    changed = False
    for f in data.get("fields") or []:
        # An upload is never a demanded question: the resume goes in by itself, and an upload box
        # that borrowed a demanded label ("Location") was asked as one (Ashby, #328).
        if f.get("type") == "file":
            continue
        for text in (f.get("label"), f.get("context")):
            if text and not f.get("required") and key(text) in known:
                f["required"] = changed = True
                break
    return json.dumps(data) if changed else body
