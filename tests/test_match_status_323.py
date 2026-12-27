"""#323: the job's own match message carries what the bots did with it, edited in place."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from src import match_status as ms

MARKUP = {"inline_keyboard": [[{"text": "Apply", "url": "https://acme.com/apply"}]]}


class _Session:
    def __init__(self, rows: dict):
        self.rows = rows

    def get(self, model, key):
        return self.rows.get((model.__tablename__, key))


@pytest.fixture
def world(monkeypatch):
    """One stored match message, a fake database and a fake Telegram."""
    from src.autoapply import questions
    from src.state import db

    applied = SimpleNamespace(telegram_message={"id": 7, "text": "*Data Engineer* at *Acme*", "markup": MARKUP})
    job = SimpleNamespace(location="Pune")
    session = _Session({("applied", "j1"): applied, ("all_jobs", "j1"): job})

    @contextmanager
    def scope():
        yield session

    calls: list[dict] = []
    reply = {"ok": True}
    monkeypatch.setattr(db, "session_scope", scope)
    monkeypatch.setattr(ms, "_sibling_lines", lambda s, job_id, loc: ["Also open in: [Mumbai](https://x)"])
    monkeypatch.setattr(questions, "post", lambda token, method, json_body=None, **kw: calls.append(
        {"method": method, **json_body}) or reply)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    return SimpleNamespace(applied=applied, calls=calls, reply=reply)


def test_the_status_goes_under_the_match_with_its_openings_and_buttons(world) -> None:
    assert ms.set_status("j1", "🤖 Job Bot will apply (Greenhouse)")
    call = world.calls[-1]
    assert call["method"] == "editMessageText" and call["message_id"] == 7
    assert call["text"] == ("*Data Engineer* at *Acme*\n\nAlso open in: [Mumbai](https://x)\n\n"
                            "🤖 Job Bot will apply (Greenhouse)")
    assert call["reply_markup"] == MARKUP  # Telegram drops the buttons from an edit otherwise
    assert world.applied.telegram_message["status"] == "🤖 Job Bot will apply (Greenhouse)"


def test_a_later_status_replaces_the_earlier_one(world) -> None:
    ms.set_status("j1", "🤖 Job Bot will apply (Greenhouse)")
    ms.set_status("j1", "✅ Applied by Job Bot (Greenhouse), 14:05, 24 Dec")
    assert world.calls[-1]["text"].endswith("\n\n✅ Applied by Job Bot (Greenhouse), 14:05, 24 Dec")
    assert "will apply" not in world.calls[-1]["text"]


def test_the_opening_status_never_overwrites_an_outcome(world) -> None:
    ms.set_status("j1", "✅ Applied by Job Bot (Greenhouse), 14:05, 24 Dec")
    n = len(world.calls)
    assert ms.set_status("j1", "🤖 Job Bot will apply (Greenhouse)", only_if_new=True)
    assert len(world.calls) == n and world.applied.telegram_message["status"].startswith("✅")


def test_a_failed_edit_is_reported_and_nothing_is_kept(world) -> None:
    world.reply.update(ok=False, description="Bad Request: message to edit not found")
    assert not ms.set_status("j1", "✅ Applied")
    assert "status" not in world.applied.telegram_message


def test_an_unchanged_message_counts_as_shown(world) -> None:
    world.reply.update(ok=False, description="Bad Request: message is not modified")
    assert ms.set_status("j1", "✅ Applied")


def test_a_job_without_a_stored_message_is_not_edited(world) -> None:
    world.applied.telegram_message = None
    assert not ms.set_status("j1", "✅ Applied") and world.calls == []


def test_the_opening_status_says_who_applies() -> None:
    on = ["greenhouse", "ashby"]
    assert ms.opening_status("ats:greenhouse", on) == "🤖 Job Bot will apply (Greenhouse)"
    assert ms.opening_status("ats:lever", on) == "✋ Apply by hand: Job Bot doesn't apply on Lever"
    assert ms.opening_status("ats:workday", on) == "✋ Apply by hand: Job Bot doesn't apply on Workday"
    assert ms.opening_status("naukri", on) == "✋ Apply by hand: Job Bot doesn't apply on naukri"
    assert ms.opening_status("ats:greenhouse", on, "Shanghai, China") \
        == "✋ Apply by hand: Job Bot leaves this Greenhouse job out"
    assert ms.opening_status("ats:greenhouse", on, held=["acme"], job_id="greenhouse-acme-1").startswith("✋")
    assert ms.opening_status("linkedin", on) is None  # Easy Apply shows only on the job's page


def test_a_phenom_match_applied_to_on_workday_is_not_marked_by_hand(world, monkeypatch) -> None:
    direct = "https://acme.wd3.myworkdayjobs.com/careers/job/Pune/Data-Engineer_R1/apply"
    rows = [SimpleNamespace(job_id=j, site="ats:phenom", location="Pune", job_url_direct=u)
            for j, u in (("front", direct), ("other", "https://jobs.example.com/1"))]
    from src.state import db

    @contextmanager
    def scope():
        yield SimpleNamespace(execute=lambda q: SimpleNamespace(all=lambda: rows))

    said = {}
    monkeypatch.setattr(db, "session_scope", scope)
    monkeypatch.setattr(ms.time, "sleep", lambda s: None)
    monkeypatch.setattr(ms, "set_status", lambda j, status, **k: said.update({j: status}) or True)
    assert ms.mark_new(["workday"], set()) == 2
    assert said["front"] == "🤖 Job Bot will apply (Workday)"
    assert said["other"] == "✋ Apply by hand: Job Bot doesn't apply on Phenom"


def test_markdown_in_a_reason_cannot_break_the_message() -> None:
    assert ms.plain("needs *an* [answer] to my_field`") == "needs an answer to myfield"


def test_the_openings_give_way_when_the_message_is_too_long() -> None:
    stored = {"text": "match", "status": "✅ Applied"}
    assert ms.render(stored, ["x" * 5000]) == "match\n\n✅ Applied"


@pytest.fixture
def told(monkeypatch):
    """``tell`` with its thread run at once and the messages it would send recorded."""
    import src.autoapply.run as li

    out: list[tuple] = []

    class _Now:
        def __init__(self, target, daemon=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr("threading.Thread", _Now)
    monkeypatch.setattr(li, "notify", lambda t: out.append(("text", t)))
    monkeypatch.setattr(li, "_photo_now", lambda t, p: out.append(("photo", t, p)))
    monkeypatch.setattr(li, "post_review", lambda title, pics, text: out.append(("review", title, pics)) or "https://t.me/c/1/9")
    return out


def test_an_outcome_edits_the_match_and_sends_nothing_new(told, monkeypatch) -> None:
    import src.autoapply.run as li

    shown = []
    monkeypatch.setattr(ms, "set_status", lambda job_id, status, **kw: shown.append(status) or True)
    li.tell("j1", "✋ Apply by hand: Job Bot (Ashby) couldn't: no Submit button", "⚠ Not applied ...",
            title="Ashby: Acme", photo="/tmp/shot.png")
    assert shown == ["✋ Apply by hand: Job Bot (Ashby) couldn't: no Submit button\n🔎 [Screenshot](https://t.me/c/1/9)"]
    assert told == [("review", "Ashby: Acme", ["/tmp/shot.png"])]  # the picture went to the review channel only


def test_without_a_match_message_the_old_message_is_sent(told, monkeypatch) -> None:
    import src.autoapply.run as li

    monkeypatch.setattr(ms, "set_status", lambda job_id, status, **kw: False)
    li.tell("j1", "✅ Applied by Job Bot (Greenhouse), 14:05, 24 Dec", "✅ Applied (Greenhouse): Acme",
            title="Applied", shots=["a.png"], review_text="Name")
    assert told[-1] == ("text", "✅ Applied (Greenhouse): Acme\n\n🔎 See what was sent → https://t.me/c/1/9")


def test_an_outcome_with_nothing_to_send_stays_silent_when_it_cannot_edit(told, monkeypatch) -> None:
    import src.autoapply.run as li

    monkeypatch.setattr(ms, "set_status", lambda job_id, status, **kw: False)
    li.tell("j1", "🚫 Closed: Greenhouse says the job is no longer open", None)
    assert told == []


def test_an_applied_job_links_the_resume_it_went_with(told, monkeypatch) -> None:
    import src.autoapply.run as li

    shown, asked = [], []
    monkeypatch.setattr(ms, "set_status", lambda job_id, status, **kw: shown.append(status) or True)
    monkeypatch.setattr(li, "post_resume", lambda *a: asked.append(a) or ("https://t.me/c/1/10", a[2] == "verified ab"))
    li.tell("j1", "✅ Applied", "x", title="Acme", shots=["a.png"], resume="verified ab")
    li.tell("j1", "✅ Applied", "x", title="Acme", resume="")
    li.tell("j1", "🚫 Closed", None)  # not applied: no résumé
    assert shown[0] == "✅ Applied\n🔎 [What was sent](https://t.me/c/1/9)\n📎 [Résumé sent](https://t.me/c/1/10)"
    assert shown[1] == "✅ Applied\n📎 [Résumé sent](https://t.me/c/1/10)" + li.UNCHECKED
    assert shown[2] == "🚫 Closed" and len(asked) == 2
    monkeypatch.setattr(ms, "set_status", lambda job_id, status, **kw: False)
    li.tell("j1", "✅ Applied", "✅ Acme", title="Acme", resume="verified ab")
    assert told[-1] == ("text", "✅ Acme\n📎 Résumé sent → https://t.me/c/1/10")


def test_the_resume_is_posted_as_a_file_and_compared(monkeypatch) -> None:
    import io
    import urllib.request

    import requests

    import src.autoapply.run as li
    from src.autoapply import questions

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setattr(questions, "review_chat", lambda: "-10042")
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=0: io.BytesIO(b"%PDF one"))
    monkeypatch.setattr("src.resume_fingerprint.fingerprint", lambda data: "ab" if data == b"%PDF one" else "?")
    sent = []

    class Reply:
        def json(self):
            return {"ok": True, "result": {"message_id": 7}}
    monkeypatch.setattr(requests, "post", lambda url, **kw: sent.append((url, kw)) or Reply())
    assert li.post_resume("j 1", "Acme", "verified ab") == ("https://t.me/c/42/7", True)
    assert li.post_resume("j 1", "Acme", "attached ab")[1] and not li.post_resume("j 1", "Acme", "unread")[1]
    assert sent[0][0].endswith("/sendDocument") and sent[0][1]["files"]["document"][1] == b"%PDF one"
    assert li.post_resume("j 1", "Acme", "wrong cd") is None and len(sent) == 3
    monkeypatch.setattr(requests, "post", lambda url, **kw: (_ for _ in ()).throw(ValueError("no")))
    assert li.post_resume("j 1", "Acme", "verified ab") is None  # the outcome is still told
