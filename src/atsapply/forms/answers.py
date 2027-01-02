"""Where the form filler gets its answers (docs/question_answers.md): the rules and saved answers first, each held
against its question (src/autofill/kinds.py); what they leave open, or gave an unfitting answer to, the AI answers while
the form stays open. The filler waits for it. With no safe answer a needed box stays empty, which keeps the form from
being sent, and its question is in ``left`` for the operator."""

from __future__ import annotations

import re
import time
from typing import Any, Callable

EMPTY = (None, "", [])
#: Where the applicant lives, or was: known or not, and never the nearest name the AI finds in a list.
PLACE = re.compile(r"\b(city|town|village|district|state|province|county|country|locality|taluk\w*)\b", re.I)


class Answers:
    """``match(fields)`` -> the endpoint's decisions. ``ai(asks)`` puts an ``ai_answer`` on each ask it can answer.
    ``out()``: how often the AI could not be reached so far. ``wait``: the seconds a form may wait for it in all."""

    def __init__(self, match: Callable[[list[dict]], list[dict]], ai: Callable[[list[dict]], Any], out: Callable[[], int] = lambda: 0,
                 wait: float = 180, pause: Callable[[float], None] = time.sleep, look: Callable[[list[dict]], dict[int, str]] | None = None,
                 spent: Callable[[], bool] = lambda: False) -> None:
        """``look(items)`` -> {place: why its answer does not fit}: a second look at new questions (src/autofill/fits.py).
        ``spent()``: every free AI has given all it gives in a day. Waiting brings nothing then, and ``dry`` says so."""
        self.look, self.spent, self.dry = look, spent, False
        self.judged: dict[tuple, str] = {}  # one question with one answer is looked at once, whatever its list showed by then
        self.match, self.ai, self.out, self.wait, self.pause = match, ai, out, wait, pause
        self.sheet: dict[tuple, tuple[Any, str]] = {}
        self.how: dict[str, str] = {}
        self.left: list[dict] = []

    @staticmethod
    def field(ref: str, question: str, kind: str, options: list[str], box: dict) -> dict:
        return {"ref": ref, "label": question, "type": kind, "options": options[:2000], "required": box["must"],
                "group": box.get("section") or "", "id": box.get("ident") or ""}

    def rules(self, fields: list[dict]) -> list[dict]:
        """What the rules and saved answers say. They say something on every question, so silence is a request that failed: it is made again."""
        for step in (3.0, 10.0, 0):
            try:
                if found := self.match(fields):
                    return found
            except Exception:  # noqa: BLE001 - not reached, or half a reply
                pass
            if step:
                self.pause(step)
        return []

    def by_ai(self, asks: list[dict]) -> None:
        """Those it cannot reach the AI for are asked again, after a while."""
        todo, step = asks, 15.0
        while todo:
            before = self.out()
            self.ai(todo)
            todo = [a for a in todo if a.get("ai_answer") in EMPTY]
            if todo and self.out() != before and self.spent():
                self.dry = True
                break
            if not todo or self.out() == before or self.wait < step:
                break  # all answered, or it was reached and has no answer
            self.wait -= step
            self.pause(step)
            step *= 2
        self.left += [a for a in asks if a.get("ai_answer") in EMPTY and a["question"] not in {x["question"] for x in self.left}]

    def seen_again(self, items: list[dict]) -> dict[int, str]:
        name = lambda x: (x["question"], x["heading"], str(x["answer"]))
        new = [x for x in items if name(x) not in self.judged]
        try:
            wrong = self.look(new) if self.look and new else {}
        except Exception:  # noqa: BLE001 - a look that fails changes no answer
            return {}
        self.judged.update({name(x): wrong.get(i, "") for i, x in enumerate(new)})
        return {i: why for i, x in enumerate(items) if (why := self.judged.get(name(x)))}

    def doubt(self, asks: list[tuple[str, str, list[str], dict]], got: dict[Any, dict]) -> None:
        """A saved answer that does not fit its question is none: a needed one goes to the AI, any other stays empty."""
        at = [i for i in range(len(asks)) if (d := got.get(f"u{i}")) and d.get("action") in ("fill", "review") and d.get("value") not in EMPTY]
        wrong = self.seen_again([{"question": asks[i][0], "type": asks[i][1], "options": asks[i][2], "heading": asks[i][3].get("section") or "",
                                  "answer": got[f"u{i}"]["value"], "fact": got[f"u{i}"].get("key") or got[f"u{i}"].get("source") or ""} for i in at])
        for n, why in wrong.items():
            got[f"u{at[n]}"] = {"ref": f"u{at[n]}", "action": "unknown", "reason": why}

    def fetch(self, asks: list[tuple[str, str, list[str], dict]]) -> None:
        """All these questions in one request; what is left goes to the AI together."""
        found = self.rules([self.field(f"u{i}", *a) for i, a in enumerate(asks)])
        if not found:  # the rules were not reached: the AI must not stand in for all of them
            for question, kind, options, box in asks:
                self.sheet[(question, kind, tuple(options), box.get("section") or "")] = (None, "the rules did not answer")
                if box["must"]:
                    self.left.append({"question": question, "type": kind, "options": options, "why": "the rules did not answer"})
            return
        got = {d.get("ref"): d for d in found}
        self.doubt(asks, got)
        open_ = []
        for i, (question, kind, options, box) in enumerate(asks):
            d, key = got.get(f"u{i}") or {}, (question, kind, tuple(options), box.get("section") or "")
            if d.get("action") in ("fill", "review") and d.get("value") not in EMPTY:
                self.sheet[key] = (d["value"], "saved")
            elif d.get("action") == "skip" or not box["must"]:
                self.sheet[key] = (None, f"left ({d.get('action')})")
            elif options and len(question) < 60 and PLACE.search(question) and "not among" in (d.get("reason") or ""):
                self.sheet[key] = (None, "not in the list")
                self.left.append({"question": question, "type": kind, "options": options, "why": d["reason"]})
            else:
                more = box.get("more") or ""  # the label was only a title: the AI is given the question under it
                open_.append((key, {"question": f"{question} {more}" if more and more not in question else question, "type": kind, "options": options, "all_options": options,
                                    "section": box.get("section") or "", "why": d.get("reason") or ""}))
        self.by_ai([a for _, a in open_])
        wrong = self.seen_again([{"question": a["question"], "answer": a.get("ai_answer"), "options": a["options"], "type": a["type"], "heading": a["section"]} for _, a in open_])
        for n, (key, a) in enumerate(open_):
            answer = a.get("ai_answer")
            if n in wrong:
                self.sheet[key] = (None, f"NO ANSWER (the AI's own: {wrong[n]})")
                self.left.append({**a, "ai_answer": None, "why": wrong[n]})
                continue
            self.sheet[key] = (None, "NO ANSWER") if answer in EMPTY else (answer, f"AI ({a['why']})" if a["why"] else "AI")

    def __call__(self, question: str, kind: str, options: list[str], box: dict) -> Any:
        key = (question, kind, tuple(options), box.get("section") or "")
        if key not in self.sheet:
            self.fetch([(question, kind, options, box)])
        value, self.how[question] = self.sheet[key]
        return value

    def saved(self, question: str, box: dict) -> Any:
        """The saved answer alone, without AI: a long list is searched for it first."""
        d = (self.rules([self.field("u0", question, "combobox", [], box)]) or [{}])[0]
        return d.get("value") if d.get("action") in ("fill", "review") else None
