"""Questions the Easy Apply bot can't answer, asked on a Telegram bot of their own.

A job whose form asks something with no saved answer is not sent with a guess:
it waits, unapplied, and each question goes to the operator through a separate
"questions" bot (``TELEGRAM_QUESTIONS_BOT_TOKEN``; same private chat id,
``TELEGRAM_CHAT_ID``). The options come as buttons; anything else is answered by
replying to the message. An answer is saved with the answers learned from
submitted forms (``data/ats_learned.yaml``), so every later form -- LinkedIn or
a company site -- asking the same thing gets it, and the question is never sent
twice. Once all of a waiting job's questions are answered, the next run applies.

State lives in ``data/autoapply/questions.json`` (gitignored).
Plain Bot API calls over HTTPS: short polls (``getUpdates``, timeout 0) from the
endpoint, so nothing needs a public address.
"""

from __future__ import annotations

import fcntl
import json
import re
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger()

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "data" / "autoapply" / "questions.json"
REVIEW_CHANNEL = ROOT / "data" / "autoapply" / "review_channel.json"


def review_chat() -> str | None:
    """The private review channel: TELEGRAM_REVIEW_CHAT_ID, else the one connected by forwarding."""
    if os.environ.get("TELEGRAM_REVIEW_CHAT_ID"):
        return os.environ["TELEGRAM_REVIEW_CHAT_ID"]
    try:
        return str(json.loads(REVIEW_CHANNEL.read_text())["chat_id"])
    except (FileNotFoundError, ValueError, KeyError):
        return None
_LOCK = threading.Lock()
API = "https://api.telegram.org/bot{token}/{method}"


def _token() -> str | None:
    # The questions bot; without one the main bot carries them, so none is lost.
    return os.environ.get("TELEGRAM_QUESTIONS_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")


def _chat() -> str | None:
    return os.environ.get("TELEGRAM_CHAT_ID")


@contextmanager
def _locked():
    """One writer at a time across processes (the endpoint's poll, a run's asks): each reads,
    changes and saves the file whole, so without this one overwrote the other's answer."""
    STORE.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, open(STORE.with_suffix(".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def load() -> dict[str, Any]:
    try:
        return json.loads(STORE.read_text())
    except (FileNotFoundError, ValueError):
        return {"questions": [], "offset": 0, "next": 1}


def save(state: dict[str, Any]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".part")
    tmp.write_text(json.dumps(state, indent=1, ensure_ascii=False))
    os.replace(tmp, STORE)


def _norm(q: str) -> str:
    from src.autofill.matcher import norm

    return norm(q)


def _redact(text: str) -> str:
    """Errors carry the request address, and the address carries the bot token: never log it."""
    import re

    return re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot<token>", text)


def post(token: str, method: str, *, timeout: float = 15, json_body: dict[str, Any] | None = None,
         data: dict[str, Any] | None = None, photo: str | None = None) -> dict[str, Any]:
    """One Bot API call; its reply body. A dropped connection ("Connection reset by peer", seen
    with several bots sending at once) is tried again, up to 3 times: a lost message is a
    question or an outcome the operator never sees. Other errors raise at once."""
    import time

    import requests

    url = API.format(token=token, method=method)
    for attempt in range(3):
        try:
            if photo:
                with open(photo, "rb") as fh:
                    r = requests.post(url, data=data, files={"photo": fh}, timeout=timeout)
            else:
                r = requests.post(url, json=json_body, timeout=timeout)
            return r.json()
        except requests.ConnectionError:
            if attempt == 2:
                raise
            time.sleep(2 + 3 * attempt)
    return {}


def _call(method: str, _timeout: float = 15, **payload: Any) -> dict[str, Any] | None:
    token = _token()
    if not token:
        log.warning("questions_bot_missing", why="no TELEGRAM_QUESTIONS_BOT_TOKEN or TELEGRAM_BOT_TOKEN")
        return None
    try:
        body = post(token, method, timeout=_timeout, json_body=payload)
        if not body.get("ok"):
            log.warning("questions_bot_call_failed", method=method, error=str(body.get("description"))[:200])
            return None
        return body.get("result")
    except Exception as exc:  # noqa: BLE001 - never break a run over a message
        log.warning("questions_bot_call_failed", method=method, error=_redact(str(exc))[:200])
        return None


def _send_photo(path: str | None, caption: str, markup: dict[str, Any] | None) -> dict[str, Any] | None:
    """The question as a photo of its box, captioned; None if it can't be sent."""
    token = _token()
    if not token or not path or not Path(path).exists():
        return None
    try:
        body = post(token, "sendPhoto", timeout=30, photo=path,
                    data={"chat_id": _chat(), "caption": caption[:1024],
                          **({"reply_markup": json.dumps(markup)} if markup else {})})
        if not body.get("ok"):
            log.warning("questions_bot_call_failed", method="sendPhoto", error=str(body.get("description"))[:200])
            return None
        return body.get("result")
    except Exception as exc:  # noqa: BLE001
        log.warning("questions_bot_call_failed", method="sendPhoto", error=_redact(str(exc))[:200])
        return None


def _doubt_message(q: dict[str, Any], job: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """An answer it filled but is unsure of: keep it (for every later form) or give your own."""
    text = (f"🟡 {q['question']}\n\nIt would answer: {q['guess']}\n"
            f"Asked by {job.get('company', '?')} — {job.get('role', '?')}. That job waits, unapplied, until "
            f"you keep this answer or give your own; either is used on every later form without asking.")
    rows = [[{"text": f"✅ Keep: {str(q['guess'])[:50]}", "callback_data": f"qk:{q['id']}"}]]
    opts = [o for o in q.get("options") or [] if o and not o.lower().startswith("select") and o != q["guess"]][:10]
    if opts:
        q["options"] = opts
        text += _listed(opts)
        rows += [[{"text": f"{i + 1}. {o[:56]}", "callback_data": f"qa:{q['id']}:{i}"}] for i, o in enumerate(opts)]
    else:  # a typed answer (a list's answer must be one of its options)
        rows.append([{"text": "✍️ Type my own answer", "callback_data": f"qr:{q['id']}"}])
    return text, {"inline_keyboard": rows + _empty_row(q)}


def _listed(opts: list[str]) -> str:
    """Every option in full, numbered like its button: a button shows only ~30 characters
    (operator, 2026-12-16: "the options are cut halfway through")."""
    return "\n\nOptions:\n" + "\n".join(f"{i}. {o}" for i, o in enumerate(opts, 1)) if opts else ""


def _shown(answer: Any) -> str:
    return ", ".join(map(str, answer)) if isinstance(answer, list) else str(answer)


_MANY = re.compile(r"select all|all that apply|choose all|tick all|check all|select (one or )?more|multiple", re.I)


def is_multi(q: dict[str, Any]) -> bool:
    """A question taking several answers: tick boxes, or "(Select all that apply)" (Jeeves, 2026-12-11)."""
    return bool(q.get("options")) and ((q.get("type") or "") in ("checkbox_group", "multiselect")
                                       or bool(_MANY.search(q.get("question") or "")))


def _multi_rows(q: dict[str, Any], opts: list[str]) -> list[list[dict[str, str]]]:
    """Each option toggles (☑️ / ⬜); Done saves them all."""
    picked = set(q.get("picked") or [])
    rows = [[{"text": ("☑️ " if o in picked else "⬜ ") + f"{i + 1}. " + o[:52], "callback_data": f"qm:{q['id']}:{i}"}]
            for i, o in enumerate(opts[:12])]
    n = len(picked)
    rows.append([{"text": f"✅ Done ({n} picked)" if n else "✅ Done (tick one or more first)",
                  "callback_data": f"qd:{q['id']}"}])
    if not q.get("optional"):  # none applies ("if you worked at LinkedIn, which role?"): left unticked
        rows.append([{"text": "🚫 None of these apply", "callback_data": f"qe:{q['id']}"}])
    return rows


def _change_markup(q: dict[str, Any]) -> dict[str, Any]:
    """An answered question keeps one button: a wrong tap is changed by tapping it (operator, 2026-12-11)."""
    return {"inline_keyboard": [[{"text": "✏️ Change answer", "callback_data": f"qc:{q['id']}"}]]}


def _show(chat: str, message_id: int | None, text: str, markup: dict[str, Any] | None, photo: bool | None = None) -> Any:
    """Rewrite a question's message in place (its caption when it was sent with its picture)."""
    if not message_id:
        return None
    kw = {"reply_markup": markup} if markup else {}
    if photo is not True:
        got = _call("editMessageText", chat_id=chat, message_id=message_id, text=text, **kw)
        if got or photo is False:
            return got
    return _call("editMessageCaption", chat_id=chat, message_id=message_id, caption=text[:1024], **kw)


def reopen(q: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """"Change answer": the question is open again with every choice; the new answer replaces the old
    one in the learned answers (same wording), and jobs not yet applied use it."""
    old = q.get("answer")
    q.update(answer=None, changing=True, previous=old,
             picked=list(old) if isinstance(old, list) else ([old] if old in (q.get("options") or []) else []))
    q.pop("answered_at", None)
    q.pop("prompt_id", None)
    plain = {k: v for k, v in q.items() if k not in ("doubt", "guess", "note")}
    if q.get("doubt") and q.get("options") and q.get("guess") and q["guess"] not in q["options"]:
        plain["options"] = [str(q["guess"])] + list(q["options"])  # a doubt's buttons left its guess out
    text, markup = _message(plain, {"company": q.get("company") or "?", "role": "change"})
    text = f"✏️ Changing your answer (was: {_shown(old)})\n\n" + text.split("\n\nAsked by", 1)[0] \
        + ("\n\nTick every answer that applies, then Done; it replaces the old one for every later form."
           if is_multi(plain) else "\n\nTap the right answer; it replaces the old one for every later form.")
    q["options"] = plain.get("options") or q.get("options") or []
    return text, markup


def _empty_row(q: dict[str, Any]) -> list[list[dict[str, str]]]:
    """An optional question: a button to leave it empty, on this form and every later one (#290)."""
    return [[{"text": "⬜ Leave it empty", "callback_data": f"qe:{q['id']}"}]] if q.get("optional") else []


def _suggested(q: dict[str, Any]) -> str:
    d = q.get("draft") or {}
    return f"\n\n🤖 Suggested: {_shown(d.get('answer'))}\n(from {d.get('source') or 'the profile'})" if d else ""


def _draft_rows(q: dict[str, Any]) -> list[list[dict[str, str]]]:
    """✅ Use & save, and for a typed answer ✏️ Edit (a list's other answers are its own buttons)."""
    if not q.get("draft"):
        return []
    rows = [[{"text": "✅ Use & save", "callback_data": f"qu:{q['id']}"}]]
    if not [o for o in q.get("options") or [] if o]:
        rows.append([{"text": "✏️ Edit", "callback_data": f"qx:{q['id']}"}])
    return rows


def _edited_message(q: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The operator's edit, shown with the suggestion: which one goes in, and is it kept."""
    text = (f"✏️ {q['question']}\n\nYour version: {q['edited']}\n\nSuggested: {_shown((q.get('draft') or {}).get('answer'))}")
    rows = [[{"text": "💾 Save & use mine", "callback_data": f"qs:{q['id']}"}],
            [{"text": "↩️ Use the suggested one (and save)", "callback_data": f"qu:{q['id']}"}],
            [{"text": f"📌 Use mine for {str(q.get('company') or 'this company')[:30]} only, don't save",
              "callback_data": f"qo:{q['id']}"}],
            [{"text": "✖️ Leave it", "callback_data": f"ql:{q['id']}"}]]
    return text, {"inline_keyboard": rows}


def _who(q: dict[str, Any]) -> dict[str, Any]:
    """The company and role a question was asked for: its own, else its waiting job's (questions
    asked before they were stored showed "Asked by ?", 2026-12-16)."""
    job = {"company": q.get("company"), "role": q.get("role")}
    if not (job["company"] and job["role"]):
        for jid in q.get("jobs") or []:
            w = _job_of(jid)
            if w:
                job = {"company": job["company"] or w.get("company"), "role": job["role"] or w.get("role")}
                break
    return {"company": job["company"] or "?", "role": job["role"] or "?"}


def _message(q: dict[str, Any], job: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    if q.get("doubt") and not is_multi(q):
        return _doubt_message(q, job)
    asked_by = f"Asked by {job.get('company', '?')} — {job.get('role', '?')}. "
    if q.get("goes_on"):  # a fact to know from now on (#443); this application did not wait for it
        text = (f"❓ {q['question']}\n\n{asked_by}No saved fact answers it. That application goes on with the AI's "
                f"answer, not saved: {_shown(q.get('guess'))[:300]}")
    else:
        text = (f"❓ {q['question']}{_suggested(q)}\n\n{asked_by}That job waits, unapplied, "
                f"until you answer; the answer is kept for every later form.")
    if q.get("fact"):
        text += f"\nYour answer is saved as a fact, for every wording of it: “{q['fact']['says']}”."
    if q.get("note"):
        text += f"\n{q['note']}. What should it enter?"
    # The old word-rule guess, only while there is no suggestion: beside one it only confused
    # ("Its guess would have been: 2" under an essay, 2026-12-16).
    if q.get("guess") and not q.get("goes_on") and not (q.get("draft") or {}).get("answer"):
        text += f"\n(Its guess would have been: {q['guess']})"
    opts = [o for o in q.get("options") or [] if o and not o.lower().startswith("select")]
    if opts:
        # Telegram shows 12 buttons at most; a longer list (every currency, every country) keeps
        # all its options, and the answer can be typed: it is matched to the list when used.
        q["options"] = opts
        text += _listed(opts)
        if is_multi(q):
            text += "\n\nSeveral answers allowed: tick each that applies, then Done."
            return text, {"inline_keyboard": _draft_rows(q) + _multi_rows(q, opts) + _empty_row(q)}
        rows = _draft_rows(q) + [[{"text": f"{i + 1}. {o[:56]}", "callback_data": f"qa:{q['id']}:{i}"}]
                                 for i, o in enumerate(opts[:12])]
        if len(opts) > 12:
            text += f"\n\n{len(opts)} options, only the first 12 shown: type yours if it isn't here."
            rows.append([{"text": "✍️ Type my own answer", "callback_data": f"qr:{q['id']}"}])
        return text, {"inline_keyboard": rows + _empty_row(q)}
    # An inline button, never force_reply: Telegram cannot edit a message sent with a forced-reply
    # prompt ("message can't be edited"), and the answered question must turn to a ✅ in place.
    return text, {"inline_keyboard": _draft_rows(q)
                  + [[{"text": "✍️ Type my own answer", "callback_data": f"qr:{q['id']}"}]] + _empty_row(q)}


def ask(asks: list[dict[str, Any]], job: dict[str, Any]) -> list[str]:
    """Record a job's unanswerable questions and send the new ones. Returns their ids."""
    ids = []
    pre = _drafts_for(asks, job)
    with _locked():
        state = load()
        for a in asks:
            question = (a.get("question") or "").strip()
            if not question:
                continue
            key = _norm(question)
            # A doubt from a rule (the CTC rule, work rights...) is one question, whatever the wording.
            rule = (a.get("key") or "") if a.get("doubt") else ""
            q = next((x for x in state["questions"] if x.get("answer") is None
                      and (x["key"] == key or (rule and x.get("rule") == rule)
                           or a.get("fact") and (x.get("fact") or {}).get("name") == a["fact"]["name"])), None)
            if q is None:
                q = {"id": f"q{state['next']}", "key": key, "question": question,
                     "options": [str(o) for o in a.get("options") or []], "type": a.get("type") or "",
                     "guess": a.get("answer"), "note": a.get("note"), "jobs": [], "asked_at": datetime.now().isoformat(timespec="seconds"),
                     "answer": None, "message_id": None}
                if a.get("tried"):  # a refused answer: what resolve_known may not give again
                    q.update(tried=a["tried"], max_chars=a.get("max_chars") or 0)
                if a.get("doubt"):
                    q.update(doubt=True, rule=rule)
                if is_multi(q) and q.get("guess"):  # the bot's own picks come ticked, to change or keep
                    g = q["guess"] if isinstance(q["guess"], list) else [q["guess"]]
                    q["picked"] = [o for o in q["options"] if o in g]
                if a.get("required") is False:
                    q["optional"] = True  # offered "Leave it empty"
                if a.get("fact"):
                    from src.autofill.reading import add_fact

                    add_fact(a["fact"])
                    q.update(fact=a["fact"], goes_on=bool(a.get("goes_on")))
                if pre.get(key) and not q.get("doubt"):
                    q["draft"] = pre[key]
                    if is_multi(q):  # the suggested ticks come ticked, to keep or change
                        q["picked"] = [o for o in q["options"] if o in (pre[key]["answer"] or [])]
                if job.get("role"):
                    q["role"] = str(job["role"])
                if job.get("company"):
                    q["company"] = str(job["company"])
                if job.get("apply_url") or job.get("url"):
                    q["url"] = str(job.get("apply_url") or job.get("url"))
                if not q.get("fact") and auto_answer_on() and _auto_answer(q):
                    # Answered on the spot (operator, 2026-12-23): saved like their own answer,
                    # and they are told what was answered, with a button to change it.
                    state["next"] += 1
                    state["questions"].append(q)
                    sent = _call("sendMessage", chat_id=_chat(), text=_auto_text(q, job), reply_markup=_change_markup(q))
                    q["message_id"] = sent.get("message_id") if sent else None
                    if job.get("job_id") and job["job_id"] not in q["jobs"]:
                        q["jobs"].append(job["job_id"])
                    ids.append(q["id"])
                    continue
                # Where it was asked: the answer is saved as that company's and site's, so the
                # company's name in another company's question reads as the same question (#290).
                if job.get("company"):
                    q["company"] = str(job["company"])
                if job.get("role"):
                    q["role"] = str(job["role"])
                if job.get("apply_url") or job.get("url"):
                    q["url"] = str(job.get("apply_url") or job.get("url"))
                state["next"] += 1
                state["questions"].append(q)
                text, markup = _message(q, job)
                # A caption holds 1,024 characters: a long suggestion goes as text, never cut.
                shot = a.get("shot") if len(text) <= 1000 else None
                sent = _send_photo(shot, text, markup) if shot else None
                if sent is None:  # no picture (or it failed): the question as text
                    sent = _call("sendMessage", chat_id=_chat(), text=text, reply_markup=markup)
                q["message_id"] = sent.get("message_id") if sent else None
            if q.get("goes_on") and not a.get("goes_on"):
                q["goes_on"] = False  # this job does wait for it
            if job.get("job_id") and job["job_id"] not in q["jobs"]:
                q["jobs"].append(job["job_id"])
            ids.append(q["id"])
        save(state)
    log.info("questions_asked", job_id=job.get("job_id"), questions=ids)
    return ids


def auto_answer_on() -> bool:
    """``autoapply.auto_answer`` (default on): a question with no saved answer is answered on the
    spot by the suggestion (#330 drafts) or the rule's own answer, and the operator is told, not
    asked (operator, 2026-12-23). Only a question nothing can answer is still asked."""
    try:
        from src.config import read_config

        cfg = read_config()
        return bool((cfg.get("autoapply") or {}).get("auto_answer", True))
    except Exception:  # noqa: BLE001
        return True


def _auto_answer(q: dict[str, Any]) -> bool:
    """Save the question's suggestion (or a doubt's own answer) as its answer. False when there is
    none: the question is asked."""
    if q.get("doubt"):
        if q.get("guess") in (None, "", []):
            return False
        keep_doubt(q)
        q["by"] = q.get("by") or "rule"
    else:
        answer = (q.get("draft") or {}).get("answer")
        if answer in (None, "", []):
            return False
        _keep(q, answer, by=(q.get("draft") or {}).get("by") or "llm")
    q["auto"] = True
    return True


def _auto_text(q: dict[str, Any], job: dict[str, Any]) -> str:
    who = " — ".join(str(x) for x in (job.get("company") or q.get("company"), job.get("role") or q.get("role")) if x)
    src = (q.get("draft") or {}).get("source") or ("the bot's rule" if q.get("doubt") else "")
    return (f"🤖 Answered for you{(' (' + who + ')') if who else ''}\n{q['question'][:600]}\n"
            f"→ {_shown(q.get('answer'))[:1500]}" + (f"\n(from {str(src)[:120]})" if src else "")
            + "\n\nSaved for every later form; tap Change if it's wrong.")


#: How often, and for how long, a question asked while no AI could be reached is put to it again.
AGAIN_TRIES, AGAIN_HOURS, AGAIN_AT_ONCE = 3, 48, 8


def answer_later() -> int:
    """The questions that went to the operator because the free AIs had used up their day (2026-12-29): put to the AI
    again now, as :func:`ask` does. A few at a time, each at most three times. Returns how many it answered."""
    if not (auto_answer_on() and drafts_on()):
        return 0
    since = (datetime.now() - timedelta(hours=AGAIN_HOURS)).isoformat(timespec="seconds")
    ids: list[str] = []
    with _locked():
        state = load()
        for q in state["questions"]:
            if q.get("answer") is None and not any(q.get(k) for k in ("draft", "doubt", "fact", "note", "changing", "editing")) \
                    and (q.get("asked_at") or "") >= since and int(q.get("again") or 0) < AGAIN_TRIES and len(ids) < AGAIN_AT_ONCE:
                q["again"] = int(q.get("again") or 0) + 1
                ids.append(q["id"])
        if ids:
            save(state)
    return answer_open(ids)[0] if ids else 0


def answer_open(only: list[str] | None = None) -> tuple[int, int]:
    """Answer every question still waiting on the operator (``only``: these), as :func:`ask` now does on the spot:
    a suggestion is made where there is none, saved, and its message rewritten to say what was
    answered. Returns (answered, still open)."""
    suggest_open(only)
    answered = 0
    chat = _chat()
    with _locked():
        state = load()
        for q in state["questions"]:
            if q.get("answer") is not None or q.get("changing") or q.get("editing") or q.get("fact") \
                    or (only is not None and q["id"] not in only):
                continue
            if not _auto_answer(q):
                continue
            answered += 1
            text = _auto_text(q, _who(q))
            if not (len(text) <= 1024 and _show(chat, q.get("message_id"), text, _change_markup(q))):
                sent = _call("sendMessage", chat_id=chat, text=text, reply_markup=_change_markup(q))
                if sent and sent.get("message_id"):
                    q["message_id"] = sent["message_id"]
        save(state)
        left = sum(1 for q in state["questions"] if q.get("answer") is None)
    log.info("questions_answered_open", answered=answered, still_open=left)
    return answered, left


def drafts_on() -> bool:
    """``autoapply.question_drafts`` (default on): suggested answers on the questions bot (#330)."""
    try:
        from src.config import read_config

        cfg = read_config()
        return bool((cfg.get("autoapply") or {}).get("question_drafts", True))
    except Exception:  # noqa: BLE001
        return True


def _drafts_for(asks: list[dict[str, Any]], job: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Suggestions for the asks not already open (an open one keeps its own), by question key."""
    if not asks or not drafts_on():
        return {}
    from src.autoapply import drafts

    open_keys = {q["key"] for q in load()["questions"] if q.get("answer") is None}
    out: dict[str, dict[str, Any]] = {}
    for a in asks:
        question = (a.get("question") or "").strip()
        key = _norm(question) if question else ""
        if not key or key in open_keys or key in out or a.get("doubt") or a.get("fact"):
            continue
        q = {"id": "new", "question": question, "options": [str(o) for o in a.get("options") or []],
             "type": a.get("type") or "", "note": a.get("note"), "company": job.get("company"),
             "jobs": [job["job_id"]] if job.get("job_id") else []}
        d = drafts.draft(q, job)
        if d:
            out[key] = d
            log.info("questions_drafted", question=question[:120], by=d.get("by"), source=str(d.get("source"))[:80])
    return out


def _job_of(jid: str) -> dict[str, Any]:
    """A waiting job's company and role, from either bot's state."""
    for path in (ROOT / "data" / "atsapply" / "state.json", ROOT / "data" / "autoapply" / "state.json"):
        try:
            w = (json.loads(path.read_text()).get("waiting") or {}).get(jid)
        except (FileNotFoundError, ValueError):
            continue
        if w and w.get("job"):
            return w["job"]
    return {}


def suggest_open(only: list[str] | None = None) -> int:
    """Suggestions for questions already waiting (asked before #330): each message is rewritten
    with its suggestion and buttons. Returns how many got one."""
    from src.autoapply import drafts

    todo = [q for q in load()["questions"] if q.get("answer") is None and not q.get("draft")
            and not q.get("doubt") and not q.get("fact") and not q.get("changing") and (only is None or q["id"] in only)]
    made: dict[str, dict[str, Any]] = {}
    for q in todo:  # the LLM calls, outside the lock
        job = next((j for j in (_job_of(x) for x in q.get("jobs") or []) if j), {})
        d = drafts.draft(q, {**job, "company": job.get("company") or q.get("company")})
        if d:
            made[q["id"]] = {"draft": d, "role": job.get("role")}
            log.info("questions_drafted", id=q["id"], by=d.get("by"), source=str(d.get("source"))[:80])
    if not made:
        return 0
    chat = _chat()
    with _locked():
        state = load()
        for q in state["questions"]:
            m = made.get(q["id"])
            if not m or q.get("answer") is not None or q.get("draft"):
                continue
            q["draft"] = m["draft"]
            if m.get("role") and not q.get("role"):
                q["role"] = m["role"]
            if is_multi(q):
                q["picked"] = [o for o in q.get("options") or [] if o in (m["draft"]["answer"] or [])]
            text, markup = _message(q, _who(q))
            if not (len(text) <= 1024 and _show(chat, q.get("message_id"), text, markup)):
                sent = _call("sendMessage", chat_id=chat, text=text, reply_markup=markup)
                if sent and sent.get("message_id"):
                    q["message_id"] = sent["message_id"]
        save(state)
    return len(made)


def answered_before(asks: list[dict[str, Any]], job: dict[str, Any]) -> list[str]:
    """Questions this same job already had answered (by the operator or the rules) that its form
    asks again: the answer didn't go in. Asking again would loop (LinkedIn on SmartRecruiters,
    2026-12-11: the same three questions every 4 minutes)."""
    jid = job.get("job_id")
    if not jid:
        return []
    from src.autoapply.reader import job_answers

    done = {q["key"] for q in load()["questions"] if q.get("answer") is not None and jid in (q.get("jobs") or [])}
    done |= {_norm(a["question"]) for a in job_answers(jid)}
    return [a.get("question") or "" for a in asks if _norm(a.get("question") or "") in done]


def unanswered(ids: list[str]) -> list[str]:
    state = load()
    have = {q["id"]: q for q in state["questions"]}
    return [i for i in ids if i in have and have[i].get("answer") is None and not have[i].get("goes_on")]


def clean_answer(text: str, q: dict[str, Any]) -> str:
    """The operator's reply without the bot's own message pasted in with it (#290): copying an
    answered question from Telegram brings "✅ <question> → <answer>…" and the bot's name along.
    """
    lines = (text or "").strip().splitlines()
    # "Job Bot Questions" (the sender's name a copied message carries): what follows is the answer.
    for i in range(len(lines) - 1, -1, -1):
        if re.fullmatch(r"\s*job bot( questions)?\s*", lines[i], re.I) and i + 1 < len(lines):
            lines = lines[i + 1:]
            break
    # A first line quoting the question ("✅ Can you describe ...? → I use ..."): dropped when
    # more follows, else only its answer part is kept.
    head = (q.get("question") or "")[:40].strip().lower()
    while lines and re.match(r"\s*(✅|❓|🟡|✍️)", lines[0]) or (lines and head and lines[0].lower().lstrip("✅❓🟡 ").startswith(head)):
        if len(lines) > 1:
            lines = lines[1:]
        else:
            lines = [lines[0].split("→", 1)[1]] if "→" in lines[0] else []
            break
    return "\n".join(lines).strip() or (text or "").strip()


def _keep(q: dict[str, Any], answer: str, *, by: str | None = None, company_only: bool = False) -> None:
    """Save the answer with the learned ones: every later form asking this gets it.
    ``company_only``: kept for the company that asked (its site) and no other ("don't save").
    ``by``: "llm" or "bullet" when the operator took the suggestion as it was."""
    from src.autofill.learn import record_submission

    q["answer"] = answer
    q["answered_at"] = datetime.now().isoformat(timespec="seconds")
    q.pop("changing", None)
    q.pop("editing", None)
    if by:
        q["by"] = by
    if company_only:
        q["company_only"] = True
    elif q.get("fact"):
        from src.autoapply import reader

        if reader.settle(q, answer):
            log.info("questions_fact_settled", id=q["id"], fact=q["fact"]["name"])
    if q.get("fact"):  # a reply for one company, or neither Yes nor No: this wording has its answer, the fact none
        from src.autofill.reading import drop_unanswered

        drop_unanswered(q["fact"]["name"])
    record_submission([{"question": q["question"], "value": answer, "options": q.get("options") or [],
                        "type": q.get("type") or ("radio" if q.get("options") else "text"),
                        "source": "", "filled": None, "asked": True, "by": by, "company_only": company_only}],
                      q.get("url") or "https://www.linkedin.com/jobs/",
                      job={"company": q["company"]} if q.get("company") else None)
    log.info("questions_answered", id=q["id"], question=q["question"][:120], answer=_shown(answer)[:120])
    why = not_reusable(q, answer)
    if why:
        # Never silently asked again (#290): the operator hears at once that this answer won't be
        # used, and why, so the cause is fixed rather than the question re-sent.
        log.warning("questions_answer_not_reusable", id=q["id"], question=q["question"][:200], why=why)
        _call("sendMessage", chat_id=_chat(),
              text=f"⚠️ Saved, but the bot can't reuse this answer yet, so it would ask again:\n"
                   f"{q['question'][:300]}\nWhy: {why}")


def not_reusable(q: dict[str, Any], answer: str) -> str | None:
    """Why the bot would not fill this question with ``answer`` on the next form, or None.
    Replays the question through the same matcher every form uses, right after saving."""
    try:
        from src.autofill.facts import LEAVE_EMPTY, load_facts
        from src.autofill.matcher import ats_of, match_form, pay_side

        opts = [str(o) for o in q.get("options") or []]
        if opts and isinstance(answer, str) and answer not in opts:
            opts = [answer, *opts]  # a dropdown leaves the picked option out of its list
        ftype = q.get("type") or ("radio" if opts else "text")
        if answer == LEAVE_EMPTY:
            return None
        site = ats_of(q.get("url") or "https://www.linkedin.com/jobs/")
        d = match_form([{"ref": "q", "label": q["question"], "type": ftype, "options": opts, "required": False}],
                       load_facts(), {"company": q.get("company") or ""}, site=site, auto=True)[0]
        if d.get("action") in ("fill", "skip") and d.get("value") not in (None, ""):
            return None
        if d.get("action") == "skip":
            return None
        if pay_side(q["question"]) and not opts:
            return None  # a typed salary box: the salary rule answers it, not a saved figure
        return d.get("reason") or f"the matcher answers it as {d.get('action')!r} (source {d.get('source')})"
    except Exception as exc:  # noqa: BLE001 - the check never stops an answer being saved
        log.warning("questions_reuse_check_failed", error=str(exc)[:200])
        return None


def keep_doubt(q: dict[str, Any]) -> None:
    """The operator kept the bot's own answer: a rule's answer is trusted from now on for every
    question the rule answers; any other is saved as their answer to this question."""
    from src.autofill.facts import confirm_rule

    if q.get("rule"):
        confirm_rule(q["rule"])
        q["answer"] = str(q.get("guess") or "")
        q["answered_at"] = datetime.now().isoformat(timespec="seconds")
        log.info("questions_rule_kept", id=q["id"], rule=q["rule"], answer=q["answer"][:120])
    else:
        _keep(q, str(q.get("guess") or ""))


def _refused(q: dict[str, Any]) -> dict[str, Any] | None:
    """What a LinkedIn box refused, as :mod:`src.autoapply.refused` takes it; None for any other question with a note."""
    m = re.match(r"LinkedIn said “(.*?)” to: ?(.*)$", q.get("note") or "", re.S)
    if not m:
        return None
    limit = q.get("max_chars")
    # Asked before the counter was read: LinkedIn refuses words with "Invalid input" in its number boxes alone.
    limit = (20 if "invalid input" in m.group(1).lower() else 0) if limit is None else limit
    return {"question": q["question"], "said": m.group(1), "tried": q.get("tried") or [t for t in m.group(2).split(", ") if t], "max_chars": limit}


def resolve_known() -> int:
    """Open questions the answers can settle now (a rule added since they were asked, an
    answer saved elsewhere): marked answered, and their message says so. Returns how many."""
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form

    facts = load_facts()
    # The matching (~25 s over a few hundred open questions) runs without the lock: holding it
    # that long, in every bot's pass, kept the operator's taps waiting for their tick (2026-12-23).
    found: dict[str, dict[str, Any]] = {}
    for q in load()["questions"]:
        if q.get("answer") is not None or q.get("changing"):  # being changed: ask
            continue
        if q.get("note"):
            # A refused answer: settled by the rules when they have another that its box takes (#472). A part of a
            # copied entry ("From", "Degree") is no question: the entry is removed or filled on the next try.
            from src.autoapply import refused

            box = _refused(q)
            if box and refused.no_question(q["question"]):
                found[q["id"]] = {"value": "(no question: the job is tried again)", "source": "rule:no_question"}
            elif box and box["tried"] and (new := next((v for v in refused.by_rules(box, {"company": q.get("company")}) if refused.fits(v, box)), None)):
                found[q["id"]] = {"value": new, "source": "rule:refused"}
            continue
        ftype = q.get("type") or ("radio" if q.get("options") else "text")
        d = match_form([{"ref": "q", "label": q["question"], "type": ftype, "options": q.get("options") or [],
                         "required": True}], facts, {"company": q.get("company") or ""},
                       site="linkedin.com", auto=True)[0]  # the bots' own rules: compliance agreed to
        if d.get("action") == "fill" and d.get("value") not in (None, "", False):
            found[q["id"]] = d
    done = 0
    if not found:
        return 0
    with _locked():
        state = load()
        for q in state["questions"]:
            d = found.get(q["id"])
            if d is None or q.get("answer") is not None or q.get("changing"):
                continue  # answered (or reopened) while the matching ran
            q["answer"], q["answered_at"], q["by"] = str(d["value"]), datetime.now().isoformat(timespec="seconds"), d.get("source")
            done += 1
            if q.get("message_id"):
                text = f"✅ Answered by itself, no reply needed\n{q['question']}\n→ {q['answer']}"
                if not _call("editMessageText", chat_id=_chat(), message_id=q["message_id"], text=text):
                    _call("editMessageCaption", chat_id=_chat(), message_id=q["message_id"], caption=text)
        if done:
            save(state)
    if done:
        log.info("questions_resolved_by_rules", count=done)
    return done


def poll(wait: int = 0) -> int:
    """Pick up the operator's answers (button taps and replies). Returns how many were saved.

    ``wait`` > 0 holds the request open that long for the next update (the endpoint's
    listener), so a tap arrives at once. Each tap is acknowledged the moment it arrives
    ("Got it: Yes, saving..."); the message turns to ✅ once the answer is saved.
    """
    chat = str(_chat() or "")
    if not _token() or not chat:
        return 0
    offset = int(load().get("offset") or 0)  # read without the lock: the long wait must not hold it
    relay = relay_config()
    if relay:
        # The Worker took the taps (laptop on or off) and already showed them; collect them.
        updates = _relay("GET", "/updates", relay) or []
        updates = [u for u in updates if int(u.get("update_id") or 0) >= offset]
    else:
        updates = _call("getUpdates", _timeout=wait + 15, offset=offset, timeout=wait,
                        allowed_updates=["callback_query", "message"]) or []
        markups: dict[Any, list] = {}
        for u in updates:  # feedback first, before any lock or saving
            for method, payload in instant_actions(u, chat, markups):
                _call(method, **payload)
    if not updates:
        return 0
    saved = _apply_updates(updates, chat)
    if relay:
        _relay("POST", "/ack", relay, {"offset": max(int(u["update_id"]) for u in updates) + 1})
    return saved


def relay_config() -> tuple[str, str] | None:
    """(url, key) of the always-on tap receiver (QUESTIONS_RELAY_URL / QUESTIONS_RELAY_KEY), if set."""
    url, key = os.environ.get("QUESTIONS_RELAY_URL"), os.environ.get("QUESTIONS_RELAY_KEY")
    return (url.rstrip("/"), key) if url and key else None


def _relay(method: str, path: str, relay: tuple[str, str], body: dict | None = None) -> Any:
    import requests

    url, key = relay
    try:
        r = requests.request(method, url + path, json=body, timeout=15,
                             headers={"Authorization": f"Bearer {key}", "User-Agent": "jab-questions"})
        r.raise_for_status()
        return r.json()
    except Exception as exc:  # noqa: BLE001 - the taps stay at the relay; the next poll gets them
        log.warning("questions_relay_failed", path=path, error=_redact(str(exc))[:200])
        return None


#: Tapped answers shown at once, before anything is saved; the saved message replaces it.
_SAVING_KINDS = ("qa", "qk", "qu", "qe", "qd", "qs", "qo")
_PROMPT_TAG = re.compile(r"\[#(q\d+)\]")


def instant_actions(u: dict[str, Any], chat: str,
                    markups: dict[Any, list] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """The Bot API calls that show a tap or reply at once, from the update alone (no state, no lock).

    The tap receiver (cloudflare/questions-relay/worker.js) does exactly the same; keep them in step.
    A tick flips on its button; a tapped answer turns the buttons into "⏳ <answer>: saving" until
    the saved message replaces them; "Type my own answer" opens the reply box at once (its prompt
    carries the question's id, so the reply finds its question); a typed reply gets a 👍."""
    cq = u.get("callback_query")
    if cq:
        msg = cq.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            return []
        data = cq.get("data") or ""
        kind, _, rest = data.partition(":")
        qid = rest.split(":")[0]
        mid = msg.get("message_id")
        # Taps that came together build on each other's ticks (``markups``: this batch's latest).
        rows = (markups or {}).get(mid) or ((msg.get("reply_markup") or {}).get("inline_keyboard")) or []
        label = next((b.get("text") or "" for row in rows for b in row if b.get("callback_data") == data), "")
        out: list[tuple[str, dict[str, Any]]] = []
        if kind == "qm":
            flip = lambda t: ("⬜ " + t[len("☑️ "):]) if t.startswith("☑️ ") else (
                ("☑️ " + t[len("⬜ "):]) if t.startswith("⬜ ") else t)
            rows = [[{**b, "text": flip(b.get("text") or "")} if b.get("callback_data") == data else b for b in row]
                    for row in rows]
            n = sum((b.get("text") or "").startswith("☑️ ") for row in rows for b in row
                    if (b.get("callback_data") or "").startswith("qm:"))
            done = f"✅ Done ({n} picked)" if n else "✅ Done (tick one or more first)"
            rows = [[{**b, "text": done} if (b.get("callback_data") or "").startswith("qd:") else b for b in row]
                    for row in rows]
            if markups is not None:
                markups[mid] = rows
            out = [("answerCallbackQuery", {"callback_query_id": cq["id"]}),
                   ("editMessageReplyMarkup", {"chat_id": chat, "message_id": mid,
                                               "reply_markup": {"inline_keyboard": rows}})]
        elif kind in _SAVING_KINDS:
            shown = re.sub(r"^\W+\s*", "", label).strip() or "your answer"
            out = [("answerCallbackQuery", {"callback_query_id": cq["id"], "text": f"Saved: {shown}"[:190]}),
                   ("editMessageReplyMarkup", {"chat_id": chat, "message_id": mid, "reply_markup": {
                       "inline_keyboard": [[{"text": f"⏳ {shown[:50]}: saving", "callback_data": f"qz:{qid}"}]]}})]
        elif kind == "qr":
            out = [("answerCallbackQuery", {"callback_query_id": cq["id"]}),
                   ("sendMessage", {"chat_id": chat, "reply_to_message_id": mid,
                                    "text": f"✍️ Type your answer to the question above [#{qid}]",
                                    "reply_markup": {"force_reply": True, "input_field_placeholder": "Type your answer"}})]
        else:
            out = [("answerCallbackQuery", {"callback_query_id": cq["id"]})]
        return out
    msg = u.get("message") or {}
    if str((msg.get("chat") or {}).get("id")) == chat and msg.get("text") and msg.get("reply_to_message"):
        return [("setMessageReaction", {"chat_id": chat, "message_id": msg["message_id"],
                                        "reaction": [{"type": "emoji", "emoji": "👍"}]})]
    return []


def _apply_updates(updates: list[dict[str, Any]], chat: str) -> int:
    """Save what the updates answer (taps and replies), under the lock; each message turns ✅."""
    saved = 0
    signed_in: list[tuple[str, dict]] = []
    with _locked():
        state = load()
        by_id = {q["id"]: q for q in state["questions"]}
        by_msg = {q.get("message_id"): q for q in state["questions"] if q.get("message_id")}
        # The "type your answer" prompts: a reply to one answers its question.
        by_msg.update({q["prompt_id"]: q for q in state["questions"] if q.get("prompt_id")})
        for u in updates:
            if int(u["update_id"]) < int(state.get("offset") or 0):
                continue  # handled already (another poll got there first)
            state["offset"] = int(u["update_id"]) + 1
            cq = u.get("callback_query")
            if cq:
                if str(cq.get("message", {}).get("chat", {}).get("id")) != chat:
                    continue
                parts = (cq.get("data") or "").split(":")
                if len(parts) == 2 and parts[0] == "sn":
                    signed_in.append((parts[1], cq["message"]))  # below, once this lock is let go
                    continue
                if len(parts) == 3 and parts[0] == "qm" and by_id.get(parts[1]) is not None \
                        and by_id[parts[1]].get("answer") is None and parts[2].isdigit() \
                        and int(parts[2]) < len(by_id[parts[1]].get("options") or []):
                    q = by_id[parts[1]]
                    opt = q["options"][int(parts[2])]
                    picked = list(q.get("picked") or [])
                    picked = [p for p in picked if p != opt] if opt in picked else picked + [opt]
                    q["picked"] = [o for o in q["options"] if o in picked]  # in the form's order
                    continue  # the tick itself was drawn at once (instant_actions)
                if len(parts) == 2 and parts[0] == "qd" and by_id.get(parts[1]) is not None \
                        and by_id[parts[1]].get("answer") is None and by_id[parts[1]].get("picked"):
                    q = by_id[parts[1]]
                    answer = list(q.pop("picked"))
                    _keep(q, answer)
                    saved += 1
                    done = f"✅ {q['question']}\n→ {_shown(answer)}\n\nSaved; the waiting job is applied on the next run."
                    _show(chat, cq["message"]["message_id"], done, _change_markup(q), bool(cq["message"].get("photo")))
                    continue
                if len(parts) == 2 and parts[0] == "qc" and by_id.get(parts[1]) is not None \
                        and by_id[parts[1]].get("answer") is not None:
                    q = by_id[parts[1]]
                    text, markup = reopen(q)
                    _show(chat, cq["message"]["message_id"], text, markup, bool(cq["message"].get("photo")))
                    q["message_id"] = cq["message"]["message_id"]
                    log.info("questions_reopened", id=q["id"], was=str(q.get("previous"))[:120])
                    continue
                if len(parts) == 2 and parts[0] == "qr":
                    # "Type my own answer": its prompt (reply box open) was sent at once by
                    # instant_actions, tagged with the question's id; the reply finds it by that.
                    continue
                q = by_id.get(parts[1]) if len(parts) == 2 else None
                if q is not None and q.get("answer") is None and parts[0] in ("qu", "qx", "qs", "qo", "ql"):
                    mid, photo = cq["message"]["message_id"], bool(cq["message"].get("photo"))
                    d = q.get("draft") or {}
                    if parts[0] == "qu" and d.get("answer") not in (None, "", []):
                        # The suggestion as it was (or "use the suggested one" after an edit).
                        answer = d["answer"]
                        q.pop("edited", None)
                        q.pop("picked", None)
                        _keep(q, answer, by=d.get("by") or "llm")
                        saved += 1
                        done = (f"✅ {q['question']}\n→ {_shown(answer)}\n\nThe suggestion, saved; "
                                "the waiting job is applied on the next run.")
                        _show(chat, mid, done, _change_markup(q), photo)
                    elif parts[0] == "qx" and d:
                        # ✏️ Edit: the suggestion comes back as text to copy (tap it), change and send.
                        import html

                        sent = _call("sendMessage", chat_id=chat, reply_to_message_id=mid, parse_mode="HTML",
                                     text=("✏️ Tap the text to copy it, change it, and send it as your reply:\n\n"
                                           f"<code>{html.escape(_shown(d.get('answer')))[:3500]}</code>"),
                                     reply_markup={"force_reply": True, "input_field_placeholder": "Your version"})
                        if sent and sent.get("message_id"):
                            q["prompt_id"], q["editing"] = sent["message_id"], True
                            by_msg[sent["message_id"]] = q
                    elif parts[0] in ("qs", "qo") and q.get("edited"):
                        mine = q.pop("edited")
                        _keep(q, mine, company_only=parts[0] == "qo")
                        saved += 1
                        where = (f"for {q.get('company') or 'this company'} only, not for other companies"
                                 if parts[0] == "qo" else "for every later form")
                        done = f"✅ {q['question']}\n→ {mine}\n\nYour version, saved {where}; the waiting job is applied on the next run."
                        _show(chat, mid, done, _change_markup(q), photo)
                    elif parts[0] == "ql":
                        # ✖️ Leave it: the edit is dropped and the question waits as it was.
                        q.pop("edited", None)
                        q.pop("editing", None)
                        text, markup = _message(q, _who(q))
                        _show(chat, mid, text, markup, photo)
                    continue
                if len(parts) == 2 and parts[0] == "qe" and by_id.get(parts[1]) is not None \
                        and by_id[parts[1]].get("answer") is None:
                    from src.autofill.facts import LEAVE_EMPTY

                    q = by_id[parts[1]]
                    _keep(q, LEAVE_EMPTY)
                    saved += 1
                    done = f"✅ {q['question']}\n→ left empty\n\nSaved; left empty on every later form, and the waiting job is applied on the next run."
                    _show(chat, cq["message"]["message_id"], done, _change_markup(q), bool(cq["message"].get("photo")))
                    continue
                if len(parts) == 2 and parts[0] == "qk" and by_id.get(parts[1]) is not None \
                        and by_id[parts[1]].get("answer") is None:
                    q = by_id[parts[1]]
                    keep_doubt(q)
                    saved += 1
                    done = f"✅ {q['question']}\n→ {q['guess']} (kept)\n\nSaved; not asked again, and the waiting job is applied on the next run."
                    _show(chat, cq["message"]["message_id"], done, _change_markup(q), bool(cq["message"].get("photo")))
                    continue
                q = by_id.get(parts[1]) if len(parts) == 3 and parts[0] == "qa" else None
                if q is None or not parts[2].isdigit() or int(parts[2]) >= len(q.get("options") or []):
                    continue
                answer = q["options"][int(parts[2])]
                _keep(q, answer)
                saved += 1
                done = f"✅ {q['question']}\n→ {answer}\n\nSaved; the waiting job is applied on the next run."
                _show(chat, cq["message"]["message_id"], done, _change_markup(q), bool(cq["message"].get("photo")))
                continue
            msg = u.get("message") or {}
            if str(msg.get("chat", {}).get("id")) != chat or not (msg.get("text") or msg.get("forward_origin")
                                                                  or msg.get("forward_from_chat")):
                continue
            origin = msg.get("forward_origin") or {}
            fchat = origin.get("chat") or msg.get("forward_from_chat") or {}
            if fchat.get("type") == "channel":
                # A post forwarded from the operator's private channel: it becomes the review channel.
                REVIEW_CHANNEL.parent.mkdir(parents=True, exist_ok=True)
                REVIEW_CHANNEL.write_text(json.dumps({"chat_id": fchat["id"], "title": fchat.get("title")}))
                _call("sendMessage", chat_id=chat, reply_to_message_id=msg["message_id"],
                      text=f"✅ Review channel connected: {fchat.get('title') or fchat['id']}. Each Applied message will link to what was sent there.")
                continue
            reply = (msg.get("reply_to_message") or {}).get("message_id")
            q = by_msg.get(reply)
            tag = _PROMPT_TAG.search((msg.get("reply_to_message") or {}).get("text") or "")
            if q is None and tag and by_id.get(tag.group(1)) is not None:
                q = by_id[tag.group(1)]  # the "Type my own answer" prompt sent at once
                q["prompt_id"] = reply
            text = (msg.get("text") or "").strip()
            if q is None and text.startswith("/start"):
                _call("sendMessage", chat_id=chat, text="Ready. I'll ask here when a form has a question I can't answer.")
                continue
            if q is None:
                # Not a reply: never matched to a question by guessing (the operator's rule).
                open_qs = [x for x in state["questions"] if x.get("answer") is None and x.get("message_id")]
                _call("sendMessage", chat_id=chat, reply_to_message_id=msg["message_id"],
                      text=("Not saved: reply to the question this answers (swipe left on it, or "
                            "long-press → Reply), so it goes to the right one.") if open_qs else
                      "No question is waiting for an answer.")
                continue
            if q.get("editing") and q.get("prompt_id") and reply == q["prompt_id"] and q.get("answer") is None:
                # Their edit of the suggestion: not saved yet; they choose what goes in, and whether it's kept.
                q["edited"] = clean_answer(text, q)
                q.pop("editing", None)
                _call("deleteMessage", chat_id=chat, message_id=reply)
                etext, emarkup = _edited_message(q)
                if not _show(chat, q.get("message_id"), etext, emarkup):
                    _call("sendMessage", chat_id=chat, text=etext, reply_markup=emarkup)
                continue
            _keep(q, clean_answer(text, q))
            saved += 1
            # The question itself turns to ✅ (as a button tap does), not a new message.
            done = f"✅ {q['question']}\n→ {text}\n\nSaved; the waiting job is applied on the next run."
            if q.get("prompt_id") and reply == q["prompt_id"]:
                # Typed into the "your answer" prompt: the prompt goes, the question itself turns ✅.
                _call("deleteMessage", chat_id=chat, message_id=reply)
                reply = q.get("message_id")
                edited = _show(chat, reply, done, _change_markup(q))
            else:
                photo = bool((msg.get("reply_to_message") or {}).get("photo"))  # a question sent with its picture
                edited = _show(chat, reply, done, _change_markup(q), photo)
            if not edited:  # a question sent before this (with a forced-reply prompt) cannot be edited
                _call("sendMessage", chat_id=chat, reply_to_message_id=msg["message_id"],
                      text="✅ Saved; the waiting job is applied on the next run.")
        save(state)
    for sid, msg in signed_in:  # takes the ATS state's lock, which a run holds while it asks here
        from src.atsapply import signin_help

        n = signin_help.done(sid)
        said = f"\n\n✅ Carrying on: {n} job{'s' if n != 1 else ''} back in the line." if n else "\n\nAlready picked up."
        _show(chat, msg["message_id"], (msg.get("text") or "") + said, None, False)
    return saved


def listen(stop: threading.Event) -> None:
    """The endpoint's listener: answers arrive within a second. Only one listener per bot
    (Telegram allows one getUpdates at a time), so runs don't poll; they only close
    questions a rule now answers (resolve_known)."""
    while not stop.is_set():
        try:
            if relay_config():
                # The tap receiver showed each tap already; collecting every 2 s is plenty.
                poll()
                stop.wait(2)
                continue
            poll(wait=25)
        except Exception as exc:  # noqa: BLE001 - keep listening
            log.warning("questions_listen_failed", error=_redact(str(exc))[:200])
            stop.wait(5)
