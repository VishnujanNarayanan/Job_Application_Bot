"""Learn from what the operator submits (#154).

When a form is submitted (or a multi-page form moves to its next page), the
userscript sends back each field it saw: the question, what it filled (if
anything) and what the field holds now. From that:

* a field it couldn't answer, now filled in        -> a new learned answer;
* a field it filled that the operator changed      -> the correction replaces
                                                      the answer it came from;
* a learned answer submitted unchanged             -> one more confirmation.

A learned answer is filled with an amber outline until it has been submitted
unchanged ``TRUSTED_AFTER`` times; after that it fills like any other.

Not everything is worth keeping. Never learned:

* facts from master_profile / config, and answers worked out per form (salary,
  dates, age, visas: their source is ``fact:...``): the profile stays the
  source of truth, and a per-job figure is not a standing answer;
* salary questions, and open prompts ("why us", "tell us about", cover
  letters, anything longer than a short answer): they belong to one job.
  A long answer the operator gave on the questions bot is kept (they were asked
  so it would not be asked again);
* files, lone checkboxes (consent), empty fields.

Questions about one company ("have you worked here before", "who referred
you", "why <company>") are kept for that company only.

The store is ``data/ats_learned.yaml`` (gitignored), rewritten whole by code;
the operator may edit or delete entries in it.
"""

from __future__ import annotations

import re
import threading
from datetime import date
from pathlib import Path
from typing import Any

import structlog
import yaml

from src.autofill.facts import ANSWERS_PATH, LEARNED_PATH, LEAVE_EMPTY, load_answers_file, load_learned, same_question
from src.autofill.matcher import (
    NOT_CHOSEN,
    LIKELY,
    SAME,
    _content,
    ats_of,
    company_scope_key,
    is_generic,
    is_place_filter,
    norm,
    question_score,
    twins,
)

log = structlog.get_logger(__name__)

_LOCK = threading.Lock()
_MAX_TEXT = 200
_MAX_WORDS = 25

_HEADER = """\
# Answers learned from forms you submitted (#154). Written by the endpoint;
# gitignored. Edit an `answer:` or delete an entry freely.
#
#   ask        the question as the form put it (other wordings match too)
#   answer     what you submitted
#   replaces   the data/ats_answers.yaml answer this one corrects, if any
#   company    set when the question is about one company: used only there (not for an answer
#              given on the questions bot: that one holds for every company)
#   company_name  the company that asked; its name in another company's question is the same
#   confirms   times submitted unchanged; from 2 on it fills without an outline
#   history    earlier answers, newest last
"""

# Per job, never a standing answer. A salary the operator picked on the questions bot is kept:
# the matcher reuses it only for the same list of options (#290).
_PAY_WORDS = re.compile(r"\b(ctc|salary|salaries|compensation|stipend|package|lpa|remuneration|pay|wage|wages)\b")
_PER_JOB = re.compile(
    r"\b(ctc|salary|salaries|compensation|stipend|package|lpa|remuneration|pay|wage|wages)\b"
    r"|\bwhy\b|\btell us\b|\bdescribe\b|\bcover letter\b|\bmotivat\w*|\banything else\b"
    r"|\badditional information\b|\bcomments?\b|\babout yourself\b|\bsummary\b|\bexplain\b")
_STANDING = re.compile(r"^(professional |profile )?summary$|^(tell us )?about yourself$|^profile summary$")
_COMPANY = re.compile(
    r"\b(previously|ever|before|formerly|past)\b.*\b(work\w*|employ\w*|appl\w*|intern\w*|interview\w*)\b"
    r"|\breferr\w*|\brefer(red|ral)?\b|\b(this|our) (company|role|position|team|organisation|organization|job)\b"
    r"|\bjoin us\b|\bwith us\b|\bfor us\b")
_SKIP_TYPES = {"file", "checkbox", "password", "hidden"}
_TRUST_SOURCES = ("answers:", "unanswered:", "learned:")


def _empty(value: Any) -> bool:
    if isinstance(value, list):
        return not any(str(v).strip() for v in value)
    return value is None or not str(value).strip() or bool(NOT_CHOSEN.fullmatch(str(value)))


def _same_value(a: Any, b: Any) -> bool:
    def flat(v: Any) -> tuple[str, ...]:
        items = v if isinstance(v, list) else [v]
        return tuple(sorted(norm(str(x)) for x in items if str(x).strip()))
    return flat(a) == flat(b)


def _company_words(job: dict[str, Any], site: str) -> set[str]:
    words = set(_content(str(job.get("company") or "")))
    slug = site.split("/", 1)[1] if "/" in site else ""
    if slug:
        words.add(norm(slug).replace(" ", ""))
    return {w for w in words if len(w) >= 4}


def worth_keeping(field: dict[str, Any]) -> bool:
    """Whether a submitted field holds a standing answer worth saving."""
    q = (field.get("question") or "").strip()
    value = field.get("value")
    if not q or is_generic(q) or _empty(value):
        return False
    if set(norm(q).split()) <= {"yes", "no", "y", "n", "none", "na", "other", "not"}:
        return False  # an option read as a question ("No"), not a question (#290)
    if field.get("asked") and value == LEAVE_EMPTY:
        return True  # "Leave it empty" holds for "If no, please explain" too (#290)
    if (field.get("type") or "") in _SKIP_TYPES:
        return False
    # A location filter is answered from each job's own place: one job's city never serves
    # the next (#290; "Hyderabad" for Quantium overwrote "What state are you located in?").
    if is_place_filter(q, field.get("options")):
        return False
    if str(field.get("source") or "").startswith("fact:"):
        return False
    # The operator's own answer on the questions bot is always kept: asked once, never again
    # (operator, 2026-12-10; "describe your agentic workflow" was asked four times, its answer
    # dropped as a per-job prompt each time). A prompt naming the company is kept for that
    # company only (record_submission's scope).
    if _PER_JOB.search(norm(q)) and not field.get("asked"):
        return False
    # The operator's own answer on the questions bot is kept whatever its length (a "Summary" box,
    # #290): asked so it need not be asked again. Per-job prompts were excluded just above.
    if isinstance(value, str) and not field.get("asked"):
        if len(value) > _MAX_TEXT or ((field.get("type") == "textarea") and len(value.split()) > _MAX_WORDS):
            return False
    return True


def _essay_scope(question: str, job: dict[str, Any], site: str) -> str | None:
    """An answer given on the questions bot: every company's, unless it answers a per-job prompt
    ("why", "describe", "tell us"...) that names the company asking."""
    from src.autofill.matcher import company_names, mask_company

    n = norm(question)
    if not _PER_JOB.search(n) or _PAY_WORDS.search(n):
        return None
    names = company_names(job, site)
    return (site or None) if names and mask_company(question, names) != norm(re.sub(r"\([^)]*\)", " ", question)) else None


def company_scope(question: str, job: dict[str, Any], site: str) -> str | None:
    n = norm(question)
    if _COMPANY.search(n) or any(re.search(rf"\b{re.escape(w)}\b", n) for w in _company_words(job, site)):
        return site or None
    return None


def _null_entry_source(question: str, options: Any, answers_path: Path, floor: float = LIKELY) -> str | None:
    """The answers-file entry still waiting for this question's answer, if any (at ``floor`` or closer)."""
    data = load_answers_file(answers_path)
    best: tuple[str | None, float] = (None, 0.0)
    for key, entry in (data.get("answers") or {}).items():
        if isinstance(entry, dict) and entry.get("answer") is None:
            for ask in entry.get("asks") or []:
                s = question_score(question, ask, options)
                if s >= floor and s > best[1]:
                    best = (f"answers:{key}", s)
    for entry in data.get("unanswered") or []:
        if isinstance(entry, dict) and entry.get("answer") is None and entry.get("ask"):
            s = question_score(question, entry["ask"], options, entry.get("options"))
            if s >= floor and s > best[1]:
                best = (f"unanswered:{entry['ask']}", s)
    return best[0]


def _save(rows: list[dict[str, Any]], path: Path) -> None:
    body = yaml.safe_dump({"learned": rows}, sort_keys=False, allow_unicode=True, width=110)
    text = _HEADER + "\n" + body
    assert len((yaml.safe_load(text) or {}).get("learned") or []) == len(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _next_id(rows: list[dict[str, Any]]) -> str:
    nums = [int(m.group(1)) for r in rows if (m := re.fullmatch(r"l(\d+)", str(r.get("id"))))]
    return f"l{max(nums, default=0) + 1}"


def _same_words(a: str, b: str) -> bool:
    """Whether two wordings share most of their words, both ways."""
    if twins(a, b):
        return False  # "... month" and "... day": two boxes
    x, y = set(norm(a).split()), set(norm(b).split())
    return bool(x and y) and len(x & y) / len(x | y) >= 0.6


def _correct(row: dict[str, Any], value: Any, today: str, by: str | None = None) -> None:
    # Whose answer it is now: the operator's correction of the bot's is the operator's own.
    row.pop("by", None)
    if by:
        row["by"] = by
    if row.get("answer") is not None and not _same_value(row["answer"], value):
        row.setdefault("history", []).append({"answer": row["answer"], "until": today})
    row["answer"] = value
    row["confirms"] = 0
    row["updated"] = today


def drop_rows(ids: set[str], path: Path = LEARNED_PATH) -> int:
    """Learned answers taken out: the AI's own, once the operator's fact says otherwise (#443)."""
    with _LOCK:
        rows = load_learned(path)
        kept = [r for r in rows if r["id"] not in ids]
        if len(kept) < len(rows):
            _save(kept, path)
    return len(rows) - len(kept)


def _another_box(row: dict[str, Any], options: list[str], f: dict[str, Any]) -> bool:
    """A new answer that must not be written over this one. A pick is the nearest among one form's choices, so it holds
    for those choices: "<30 Days", picked by the AI from a list, was written over the operator's "15 days" and then
    typed into every form after it (2026-12-31). And what the AI said never replaces what the operator said."""
    a, b = ({norm(str(o)) for o in x or []} - {"", "select one", "select", "please select"} for x in (row.get("options"), options))
    if f.get("by") == "llm" and not row.get("by") and row.get("answer") is not None:
        return True
    if a == b or not b:
        return False
    # The operator's own word on the same question corrects it, unless it is a figure: the nearest one that list had.
    return f.get("by") == "llm" or norm(str(f.get("question") or "")) != norm(str(row.get("ask") or "")) or bool(re.search(r"\d", str(f.get("value") or "")))


def record_submission(fields: list[dict[str, Any]], url: str, job: dict[str, Any] | None = None,
                      path: Path = LEARNED_PATH, answers_path: Path = ANSWERS_PATH,
                      today: date | None = None) -> dict[str, int]:
    """Learn from one submitted page. Returns counts: added, corrected, confirmed."""
    job = job or {}
    site = ats_of(url)
    day = (today or date.today()).isoformat()
    counts = {"added": 0, "corrected": 0, "confirmed": 0}
    with _LOCK:
        rows = load_learned(path)
        by_id = {r["id"]: r for r in rows}
        changed_file = False
        for f in fields:
            if not worth_keeping(f):
                continue
            question = f["question"].strip()
            value = f["value"]
            options = [str(o) for o in f.get("options") or []][:40]
            source = str(f.get("source") or "")
            filled = f.get("filled")
            changed = filled is None or not _same_value(value, filled)

            if source.startswith("learned:"):
                row = by_id.get(source.split(":", 1)[1])
                if row is None:
                    continue
                if changed:
                    _correct(row, value, day, f.get("by"))
                    counts["corrected"] += 1
                else:
                    row["confirms"] = int(row.get("confirms") or 0) + 1
                    row["last_used"] = day
                    counts["confirmed"] += 1
                changed_file = True
                continue
            if not changed:
                continue  # an answer from the operator's own file, kept as it was

            # The operator's own answer holds for every company (#290): "employed by Okta before?"
            # answered once answers "employed by Envoy before?" too. A per-job prompt that names
            # the company ("Why do you want to join JustMarkets?") is that company's own.
            scope = (_essay_scope(question, job, site) if f.get("asked") else company_scope(question, job, site))
            if f.get("company_only"):
                # "Use mine for this company only, don't save" (#330): a company's own board
                # ("lever/acme") is that company; a shared host (LinkedIn) adds the company's name.
                scope = site if "/" in site or not job.get("company") else company_scope_key(site, str(job["company"]))
            replaces = source if source.startswith(_TRUST_SOURCES) else None
            if replaces is None and scope is None:
                # An answer the operator typed for this wording is kept for this wording: it joins
                # another question's row only when the matcher would fill one from the other. At
                # LIKELY, "valid passport?" was saved on "Valid Indian Passport?" (0.70) and the
                # bot asked it again, since it fills only at SAME (#290).
                replaces = _null_entry_source(question, options, answers_path,
                                              floor=SAME if f.get("asked") else LIKELY)
                if replaces and replaces.startswith("unanswered:") and not same_question(question, replaces.split(":", 1)[1]):
                    replaces = None  # a few words of the other question inside this one
            if replaces:
                row = next((r for r in rows if r.get("replaces") == replaces and r.get("company") == scope), None)
                # Two questions can fill the same unanswered entry: an answer to "Role Description" was
                # written over "What aspect of the role description interests you?" (Alcon, 2026-12-24).
                # An answer to a question that was asked corrects a row of its own wording only.
                if row is not None and (twins(question, row.get("ask") or "") or f.get("asked") and replaces.startswith("unanswered:")
                                        and not _same_words(question, row.get("ask") or "")):
                    replaces = None
                    row = next((r for r in rows if r.get("company") == scope and norm(r.get("ask") or "") == norm(question)), None)
            else:
                row = max(((question_score(question, r.get("ask", ""), options, r.get("options")), r)
                           for r in rows if not r.get("replaces") and r.get("company") == scope),
                          default=(0.0, None), key=lambda t: t[0])
                row = row[1] if row[0] >= SAME else None
            if row is not None and _another_box(row, options, f):
                row = next((r for r in rows if r.get("company") == scope and norm(r.get("ask") or "") == norm(question)
                            and not _another_box(r, options, f)), None)
                replaces = None
            if row is not None:
                _correct(row, value, day, f.get("by"))
                counts["corrected"] += 1
                if f.get("asked"):
                    row["asked"] = True
            else:
                row = {"id": _next_id(rows), "ask": question, "type": f.get("type") or "text"}
                if options:
                    row["options"] = options
                row.update(answer=value, replaces=replaces, company=scope, confirms=0,
                           added=day, updated=day, seen_at=site)
                if job.get("company"):
                    row["company_name"] = str(job["company"])
                if f.get("asked"):
                    row["asked"] = True  # answered by the operator when asked: wins for this wording
                if f.get("by"):
                    row["by"] = f["by"]  # the suggestion (llm / bullet), taken as it was (#330)
                rows.append(row)
                by_id[row["id"]] = row
                counts["added"] += 1
            changed_file = True
        if changed_file:
            try:
                _save(rows, path)
            except Exception as exc:  # noqa: BLE001 - never lose the file over one bad write
                log.warning("autofill_learn_write_failed", error=str(exc)[:200], path=str(path))
                return {"added": 0, "corrected": 0, "confirmed": 0}
    if any(counts.values()):
        log.info("autofill_learned", site=site, **counts)
    return counts
