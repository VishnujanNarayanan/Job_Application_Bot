"""An answer the site refused: why, and the same fact in a form its box takes (#472).

In order: the correction the site took before for this question and kind of box; the rules, told what the box takes;
the free AI, told what was tried and what the page said. The fact never changes, no value is tried twice, and a
question the AI may not answer (pay, visa, IDs: ``drafts._NEVER``) is corrected by the rules alone."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger()

#: Corrections for one box, after the forms of the first answer were refused.
MAX_CORRECTIONS = 2
STORE = Path(__file__).resolve().parents[2] / "data" / "autoapply" / "corrected.json"
_NUMBER = re.compile(r"\b(whole|decimal|numeric|digits?|numbers?)\b", re.I)
#: LinkedIn's words when nothing is in the box: about a missing answer, not a refused one.
_EMPTY = re.compile(r"\brequired\b", re.I)
#: A part of a copied entry, or the site's own message: no question anyone could answer.
NO_QUESTION = {"from", "to", "degree", "month", "year", "this field is required", "invalid input", "yes", "no"}


def no_question(text: str) -> bool:
    return text.strip(" .:*").lower() in NO_QUESTION


def digits(box: dict[str, Any]) -> bool:
    """The box takes only a number: its counter (LinkedIn) or the page's message says so."""
    return box.get("max_chars") == 20 or bool(_NUMBER.search(box.get("said") or ""))


def _key(question: str, only_digits: bool) -> str:
    from src.autofill.matcher import norm

    return f"{'digits' if only_digits else 'words'}|{norm(question)}"


def _kept() -> dict[str, str]:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fits(value: str, box: dict[str, Any]) -> bool:
    """Whether the box could take it, and it is new."""
    said = {str(t).strip().lower() for t in box.get("tried") or []}
    limit = int(box.get("max_chars") or 0)
    return bool(value.strip()) and value.strip().lower() not in said and (not limit or len(value) <= limit) \
        and (not digits(box) or bool(re.fullmatch(r"\d+(\.\d+)?", value.strip())))


def by_rules(box: dict[str, Any], job: dict[str, Any]) -> list[str]:
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form

    d = match_form([{"ref": "q", "label": box["question"], "type": "text", "options": [], "required": True,
                     "max_chars": 20 if digits(box) else int(box.get("max_chars") or 0)}],
                   load_facts(), {"company": job.get("company") or ""}, site="linkedin.com", auto=True)[0]
    return [str(v) for v in [d.get("value"), *(d.get("alts") or [])] if v not in (None, "", [])] if d.get("action") == "fill" else []


def _known_number(value: str, box: dict[str, Any]) -> bool:
    """A number the AI gives must be one the facts or the refused answers hold: it may not make one up."""
    from src.autoapply.drafts import _facts_lines
    from src.autofill.facts import load_facts

    said = " ".join([*map(str, box.get("tried") or []), *_facts_lines(load_facts())])
    return value in re.findall(r"\d+(?:\.\d+)?", said)


def correct(box: dict[str, Any], job: dict[str, Any]) -> str | None:
    """Another form of the answer for ``box`` ({question, tried, said, max_chars}), or None."""
    from src.autoapply import drafts

    if not box.get("tried") or _EMPTY.search(box.get("said") or "") or len((box.get("question") or "").strip()) < 2:
        return None
    for how, get in (("kept", lambda: [_kept().get(_key(box["question"], digits(box))) or ""]), ("rule", lambda: by_rules(box, job)),
                     ("ai", lambda: [str((drafts.draft({"question": box["question"], "type": "text", "options": [],
                                                       "refused": {**box, "digits": digits(box)}}, job) or {}).get("answer") or "")])):
        try:
            value = next((v.strip() for v in get() if fits(v, box)), None)
        except Exception as exc:  # noqa: BLE001 - the job waits for the operator, as before
            log.warning("refused_correct_failed", how=how, error=str(exc)[:200])
            continue
        if value and how == "ai" and digits(box) and not _known_number(value, box):
            value = None
        if value:
            log.info("refused_corrected", how=how, question=box["question"][:120], tried=box["tried"][:4], said=(box.get("said") or "")[:80], answer=value[:80])
            return value
    log.info("refused_not_corrected", question=box["question"][:120], tried=box["tried"][:4], said=(box.get("said") or "")[:80])
    return None


def accepted(fixes: list[dict[str, Any]], job: dict[str, Any]) -> None:
    """The site took these corrections ({question, value, digits}): kept for the question and that kind of box, unless they
    hold for this job or company alone. The saved answer stays as it is."""
    from src.autoapply.drafts import scope

    keep = {_key(f["question"], f["digits"]): f["value"] for f in fixes if scope(f["question"], f["value"], job) == "any"}
    log.info("refused_accepted", questions=[f["question"][:80] for f in fixes], kept=len(keep))
    if keep:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps({**_kept(), **keep}, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STORE)


_SAID = re.compile(r"^(linkedin|site|invalid|now required|required|empty)\s*:\s*", re.I)
_MISSING = re.compile(r"^.*missing entry for required field:\s*", re.I)


def why(problems: list[str]) -> str:
    """Why boxes stopped a job, in words the operator can act on (never just "no stored answer")."""
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form

    asked, states = [], set()
    for p in problems:
        q = _MISSING.sub("", _SAID.sub("", p.strip()))
        if " | " in q:
            mark, q = q.split(" | ", 1)
            if re.match(r"(could not choose|typed|choose|search and pick|picked)\b", mark.strip(), re.I):
                states.add("known")
                continue
        q = re.split(r"\s+—\s+(?=[^—]*$)", q)[0].strip()
        if no_question(q) or len(q) < 2:
            states.add("unread")
        else:
            asked.append(q)
    if asked:
        try:
            got = match_form([{"ref": str(i), "label": q, "type": "text", "options": [], "required": True} for i, q in enumerate(asked)],
                             load_facts(), {}, auto=True)
            states |= {"known" if d.get("action") in ("fill", "review") else "none" for d in got}
        except Exception:  # noqa: BLE001 - a wording, never a reason to fail
            states.add("none")
    words = {"known": "a known answer didn't go into its box", "unread": "could not read which question a box asks", "none": "no answer known for a question"}
    return "; ".join(words[s] for s in ("known", "none", "unread") if s in states) or "a box was left empty"
