"""The questions bot: unknown questions asked once, answers saved for every later form."""

import pytest

from src.autoapply import questions


@pytest.fixture
def bot(monkeypatch, tmp_path):
    sent, learned, updates = [], [], []
    monkeypatch.setattr(questions, "STORE", tmp_path / "questions.json")
    monkeypatch.setattr(questions, "auto_answer_on", lambda: False)  # these test asking; auto-answer has its own tests
    monkeypatch.setenv("TELEGRAM_QUESTIONS_BOT_TOKEN", "t")
    monkeypatch.delenv("QUESTIONS_RELAY_URL", raising=False)  # the laptop's relay: never in tests
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")

    shown: dict = {}  # message id -> its current buttons and text, as Telegram holds them

    def call(method, **payload):
        sent.append((method, payload))
        mid = payload.get("message_id")
        if method == "sendMessage":
            mid = 100 + len(sent)
            shown[mid] = {"reply_markup": payload.get("reply_markup"), "text": payload.get("text")}
            return {"message_id": mid}
        if method.startswith("edit") and "reply_markup" in payload:
            shown.setdefault(mid, {})["reply_markup"] = payload["reply_markup"]
        if method == "getUpdates":
            out = list(updates)
            updates.clear()
            for u in out:  # a real tap carries its message's buttons; a reply, the replied-to text
                m = (u.get("callback_query") or {}).get("message")
                if m is not None and "reply_markup" not in m and (shown.get(m["message_id"]) or {}).get("reply_markup"):
                    m["reply_markup"] = shown[m["message_id"]]["reply_markup"]
                r = (u.get("message") or {}).get("reply_to_message")
                if r is not None and "text" not in r and (shown.get(r["message_id"]) or {}).get("text"):
                    r["text"] = shown[r["message_id"]]["text"]
            return out
        if method.startswith("edit"):  # Telegram returns the edited message
            return {"message_id": payload.get("message_id")}
        return {}

    monkeypatch.setattr(questions, "_call", call)
    import src.autofill.learn as learn
    monkeypatch.setattr(learn, "record_submission", lambda fields, url, **kw: learned.extend(fields))
    monkeypatch.setattr(questions, "not_reusable", lambda q, answer: None)  # saving is stubbed above
    return sent, learned, updates


JOB = {"job_id": "linkedin-li-1", "company": "Acme", "role": "Data Engineer"}


def test_asked_once_answered_by_button_and_kept(bot) -> None:
    sent, learned, updates = bot
    ask = {"question": "Did you graduate in 2021/2022/2023/2024?", "answer": "Yes", "options": ["Select an option", "Yes", "No"]}
    ids = questions.ask([ask], JOB)
    again = questions.ask([ask], {**JOB, "job_id": "linkedin-li-2"})   # the same question, another job
    assert ids == again and [m for m, _ in sent].count("sendMessage") == 1
    buttons = sent[0][1]["reply_markup"]["inline_keyboard"]
    assert [b[0]["text"] for b in buttons] == ["1. Yes", "2. No"]    # numbered, no placeholder button
    assert "Options:\n1. Yes\n2. No" in sent[0][1]["text"]        # every option in full in the message
    assert questions.unanswered(ids) == ids

    updates.append({"update_id": 7, "callback_query": {"id": "c", "data": buttons[1][0]["callback_data"],
                                                       "message": {"message_id": 101, "chat": {"id": 42}}}})
    assert questions.poll() == 1
    assert questions.unanswered(ids) == []
    assert learned[0]["question"].startswith("Did you graduate") and learned[0]["value"] == "No"
    assert questions.load()["questions"][0]["jobs"] == ["linkedin-li-1", "linkedin-li-2"]


def test_typed_answers_come_as_replies_and_other_chats_are_ignored(bot) -> None:
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Why do you want to join us?", "answer": "Please refer to my resume"}], JOB)
    msg_id = questions.load()["questions"][0]["message_id"]
    # An inline button on the question, not force_reply: Telegram cannot edit a forced-reply message.
    markup = sent[0][1]["reply_markup"]
    assert "force_reply" not in markup and markup["inline_keyboard"][0][0]["callback_data"] == "qr:q1"
    updates += [{"update_id": 1, "message": {"message_id": 5, "chat": {"id": 999}, "text": "spam",
                                             "reply_to_message": {"message_id": msg_id}}},
                {"update_id": 2, "message": {"message_id": 6, "chat": {"id": 42}, "text": "  The data platform work  ",
                                             "reply_to_message": {"message_id": msg_id}}}]
    assert questions.poll() == 1
    assert learned[0]["value"] == "The data platform work" and questions.unanswered(ids) == []
    assert questions.load()["offset"] == 3
    # The question message itself turns to ✅; no new "Saved" message is sent.
    after = sent[1:]
    edit = next(p for m, p in after if m == "editMessageText")
    assert edit["message_id"] == msg_id and edit["text"].startswith("✅ Why do you want to join us?")
    assert "The data platform work" in edit["text"]
    assert not any(m == "sendMessage" for m, _ in after)


def test_a_plain_message_is_never_matched_it_asks_for_a_reply(bot) -> None:
    """The operator's rule: answers come as replies; a plain message gets a reminder."""
    sent, learned, updates = bot
    ids = questions.ask([{"question": "How many years of IT experience do you currently have?", "answer": "2"}], JOB)
    updates.append({"update_id": 3, "message": {"message_id": 9, "chat": {"id": 42}, "text": "2"}})
    assert questions.poll() == 0 and not learned and questions.unanswered(ids) == ids
    assert "reply to the question" in sent[-1][1]["text"]


def test_a_quiet_poll_does_not_rewrite_the_file(bot) -> None:
    questions.ask([{"question": "Question one?"}], JOB)
    before = questions.STORE.stat().st_mtime_ns
    assert questions.poll() == 0
    assert questions.STORE.stat().st_mtime_ns == before


def test_a_question_comes_with_its_picture(bot, monkeypatch, tmp_path) -> None:
    sent, learned, updates = bot
    pic = tmp_path / "q.png"
    pic.write_bytes(b"png")
    photos = []
    monkeypatch.setattr(questions, "_send_photo", lambda path, caption, markup: photos.append((path, caption)) or {"message_id": 77})
    ids = questions.ask([{"question": "Your current location?", "shot": str(pic),
                          "note": "LinkedIn said “Invalid input” to: Nagpur, Maharashtra, India"}], JOB)
    assert photos and photos[0][0] == str(pic) and "Your current location?" in photos[0][1]
    assert "Invalid input" in photos[0][1] and not [m for m, _ in sent if m == "sendMessage"]
    updates.append({"update_id": 5, "message": {"message_id": 8, "chat": {"id": 42}, "text": "0",
                                                "reply_to_message": {"message_id": 77}}})
    assert questions.poll() == 1 and questions.unanswered(ids) == []


def test_waiting_questions_a_rule_now_answers_are_closed(bot, monkeypatch) -> None:
    sent, learned, updates = bot
    import src.autofill.facts as facts_mod
    import src.autofill.matcher as matcher

    ids = questions.ask([{"question": "Do you have hands-on experience with Azure Data Factory?", "options": ["Yes", "No"]},
                         {"question": "Your favourite colour?"},
                         {"question": "Your Email ID?", "note": "LinkedIn said “Invalid input” to: a@b.c"}], JOB)
    monkeypatch.setattr(facts_mod, "load_facts", lambda: None)
    monkeypatch.setattr(matcher, "match_form", lambda fields, facts, job=None, site="", auto=False: [
        {"action": "fill", "value": "Yes", "source": "fact:skill_experience"} if "Azure" in fields[0]["label"]
        else {"action": "fill", "value": "a@b.c"} if "Email" in fields[0]["label"] else {"action": "unknown"}])
    assert questions.resolve_known() == 1
    assert questions.unanswered(ids) == ids[1:]     # a rejected known answer stays asked
    assert any(m == "editMessageText" and "Answered by itself, no reply needed" in p["text"] for m, p in sent)


def test_a_tap_is_acknowledged_before_it_is_saved(bot) -> None:
    sent, learned, updates = bot
    questions.ask([{"question": "Do you hold a valid passport?", "options": ["Yes", "No"]}], JOB)
    data = sent[0][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    updates.append({"update_id": 9, "callback_query": {"id": "c9", "data": data,
                                                       "message": {"message_id": 101, "chat": {"id": 42}}}})
    questions.poll(wait=25)
    calls = [m for m, _ in sent]
    assert calls.index("answerCallbackQuery") < calls.index("editMessageText")
    assert next(p for m, p in sent if m == "getUpdates")["timeout"] == 25


def test_a_bot_token_never_reaches_the_log() -> None:
    err = "HTTPSConnectionPool(host='api.telegram.org'): url: /bot9032419713:AAFTq_x-Y1/sendMessage"
    assert "AAFTq" not in questions._redact(err) and "bot<token>/sendMessage" in questions._redact(err)


def test_a_post_forwarded_from_a_channel_connects_the_review_channel(bot, monkeypatch, tmp_path) -> None:
    sent, learned, updates = bot
    monkeypatch.setattr(questions, "REVIEW_CHANNEL", tmp_path / "review_channel.json")
    monkeypatch.delenv("TELEGRAM_REVIEW_CHAT_ID", raising=False)
    questions.ask([{"question": "Question one?"}], JOB)
    updates.append({"update_id": 11, "message": {"message_id": 30, "chat": {"id": 42}, "text": "hi",
                                                 "forward_origin": {"type": "channel", "chat": {"id": -1001234567890, "type": "channel", "title": "Job Bot Reviews"}}}})
    questions.poll()
    assert questions.review_chat() == "-1001234567890"
    assert "Review channel connected" in sent[-1][1]["text"]


def test_a_typed_answer_to_a_question_with_its_picture_edits_the_caption(bot) -> None:
    sent, learned, updates = bot
    ids = questions.ask([{"question": "What is your NP?", "answer": None, "shot": "x.png"}], JOB)
    sent.clear()
    msg_id = questions.load()["questions"][0]["message_id"] or 7
    q = questions.load()
    q["questions"][0]["message_id"] = msg_id
    questions.save(q)
    updates.append({"update_id": 3, "message": {"message_id": 9, "chat": {"id": 42}, "text": "15",
                                                "reply_to_message": {"message_id": msg_id, "photo": [{}]}}})
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    calls = [(m, p) for m, p in sent if m not in ("getUpdates", "setMessageReaction")]
    assert [m for m, _ in calls] == ["editMessageCaption"] and calls[0][1]["caption"].startswith("✅ What is your NP?")


def test_type_my_own_answer_opens_the_reply_box_and_the_answer_lands_on_the_question(bot) -> None:
    """The button sends a prompt with Telegram's reply box already open: the operator just types.
    The prompt goes once answered, and the question itself turns to ✅."""
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Why us?", "answer": None}], JOB)
    msg_id = questions.load()["questions"][0]["message_id"]
    sent.clear()
    updates.append({"update_id": 4, "callback_query": {"id": "c9", "data": "qr:q1",
                                                       "message": {"message_id": msg_id, "chat": {"id": 42}}}})
    assert questions.poll() == 0 and questions.unanswered(ids) == ids
    toast = [p for m, p in sent if m == "answerCallbackQuery"]
    assert toast and not toast[0].get("show_alert")                       # no dialog box
    prompt = next(p for m, p in sent if m == "sendMessage")
    assert prompt["reply_markup"]["force_reply"] is True and prompt["reply_to_message_id"] == msg_id
    prompt_id = next(100 + i + 1 for i, (m, p) in enumerate(sent) if m == "sendMessage")
    assert "[#q1]" in prompt["text"]
    sent.clear()
    updates.append({"update_id": 5, "message": {"message_id": 9, "chat": {"id": 42}, "text": "Your data platform",
                                                "reply_to_message": {"message_id": prompt_id}}})
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert learned[0]["value"] == "Your data platform"
    assert ("deleteMessage", {"chat_id": "42", "message_id": prompt_id}) in sent
    edit = next(p for m, p in sent if m == "editMessageText")
    assert edit["message_id"] == msg_id and edit["text"].startswith("✅ Why us?")


def test_a_doubt_also_offers_type_my_own_answer(bot) -> None:
    sent, learned, updates = bot
    questions.ask([{"question": "Current CTC", "answer": "3.6 LPA", "doubt": True, "key": "current_ctc"}], JOB)
    rows = sent[0][1]["reply_markup"]["inline_keyboard"]
    assert rows[0][0]["callback_data"] == "qk:q1" and rows[-1][0]["callback_data"] == "qr:q1"


def test_a_question_sent_the_old_way_still_gets_a_saved_message(bot, monkeypatch) -> None:
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Old question?", "answer": None}], JOB)
    msg_id = questions.load()["questions"][0]["message_id"]
    base = questions._call

    def refuse_edits(method, **payload):  # Telegram: "message can't be edited"
        return None if method.startswith("edit") else base(method, **payload)

    monkeypatch.setattr(questions, "_call", refuse_edits)
    updates.append({"update_id": 5, "message": {"message_id": 11, "chat": {"id": 42}, "text": "No",
                                                "reply_to_message": {"message_id": msg_id}}})
    assert questions.poll() == 1
    assert sent[-1][0] == "sendMessage" and sent[-1][1]["text"].startswith("✅ Saved")


def test_a_dropped_connection_is_tried_again(monkeypatch) -> None:
    """"Connection reset by peer" lost questions and outcomes (#290): a send is tried again."""
    import requests

    calls = []

    class Reply:
        def json(self):
            return {"ok": True, "result": {"message_id": 5}}

    def flaky(url, **kw):
        calls.append(url)
        if len(calls) < 3:
            raise requests.ConnectionError("Connection aborted.")
        return Reply()

    monkeypatch.setattr(requests, "post", flaky)
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert questions.post("t", "sendMessage", json_body={"text": "hi"})["ok"]
    assert len(calls) == 3


def test_a_message_telegram_cant_read_as_markdown_goes_as_plain_text(monkeypatch) -> None:
    """A "_" in a company or link made Telegram refuse the Markdown, and the outcome was lost."""
    from src.autoapply import run

    sent = []

    def fake(method, **kw):
        sent.append(kw["json_body"])
        if kw["json_body"].get("parse_mode"):
            return {"ok": False, "description": "Bad Request: can't parse entities: can't find end of the entity"}
        return {"ok": True}

    monkeypatch.setattr(run, "_main_bot", fake)
    run.notify("🧪 Dry run (Greenhouse): third_bridge — Data Engineer")
    assert [m.get("parse_mode") for m in sent] == ["Markdown", None]
    assert sent[-1]["text"].endswith("Data Engineer")


def test_a_rule_doubt_is_asked_once_and_keep_confirms_the_rule(bot, monkeypatch, tmp_path) -> None:
    import src.autofill.facts as facts
    monkeypatch.setattr(facts, "CONFIRMED_PATH", tmp_path / "confirmed.yaml")
    sent, learned, updates = bot
    a = {"question": "What is your expected CTC?", "answer": "6 LPA", "key": "expected_salary", "doubt": True}
    b = {**a, "question": "Expected annual compensation (INR)?"}       # another wording, same rule
    ids = questions.ask([a], JOB) + questions.ask([b], {**JOB, "job_id": "linkedin-li-2"})
    assert ids == ["q1", "q1"] and [m for m, _ in sent].count("sendMessage") == 1
    text, markup = sent[0][1]["text"], sent[0][1]["reply_markup"]["inline_keyboard"]
    assert text.startswith("🟡") and "It would answer: 6 LPA" in text
    assert markup[0][0] == {"text": "✅ Keep: 6 LPA", "callback_data": "qk:q1"}

    updates.append({"update_id": 9, "callback_query": {"id": "c", "data": "qk:q1",
                                                       "message": {"message_id": 101, "chat": {"id": 42}}}})
    assert questions.poll() == 1
    assert questions.unanswered(ids) == []
    assert facts.confirmed_rules() == {"expected_salary"}
    assert learned == []                                  # a rule is confirmed, not frozen to one value
    assert "(kept)" in sent[-1][1]["text"]


def test_a_doubt_without_a_rule_kept_is_saved_as_the_operators_answer(bot, monkeypatch, tmp_path) -> None:
    import src.autofill.facts as facts
    monkeypatch.setattr(facts, "CONFIRMED_PATH", tmp_path / "confirmed.yaml")
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Gender pronouns", "answer": "He/Him", "doubt": True,
                          "options": ["He/Him", "She/Her", "They/Them"]}], JOB)
    markup = sent[0][1]["reply_markup"]["inline_keyboard"]
    assert [r[0]["text"] for r in markup] == ["✅ Keep: He/Him", "1. She/Her", "2. They/Them"]  # or pick another
    updates.append({"update_id": 3, "callback_query": {"id": "c", "data": "qk:q1",
                                                       "message": {"message_id": 101, "chat": {"id": 42}}}})
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert learned[0]["value"] == "He/Him" and learned[0]["asked"] is True
    assert facts.confirmed_rules() == set()


def _tap(updates, uid, data, mid=101):
    updates.append({"update_id": uid, "callback_query": {"id": "c", "data": data,
                                                         "message": {"message_id": mid, "chat": {"id": 42}}}})


def test_a_wrong_tap_is_changed_with_the_change_button(bot) -> None:
    """Operator, 2026-12-11: a wrong click is fixed on Telegram; the choices come back."""
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Are you willing to relocate?", "options": ["Yes", "No"]}], JOB)
    _tap(updates, 1, "qa:q1:1")                                    # "No", by mistake
    assert questions.poll() == 1 and learned[-1]["value"] == "No"
    done = sent[-1][1]
    assert done["reply_markup"]["inline_keyboard"][0][0] == {"text": "✏️ Change answer", "callback_data": "qc:q1"}

    _tap(updates, 2, "qc:q1")
    assert questions.poll() == 0 and questions.unanswered(ids) == ids  # open again
    shown = sent[-1][1]
    assert "was: No" in shown["text"] and [r[0]["text"] for r in shown["reply_markup"]["inline_keyboard"]] == ["1. Yes", "2. No"]
    assert questions.resolve_known() == 0                           # never settled by the old answer

    _tap(updates, 3, "qa:q1:0")
    assert questions.poll() == 1 and learned[-1]["value"] == "Yes" and questions.unanswered(ids) == []
    assert "changing" not in questions.load()["questions"][0]


def test_changing_a_kept_doubt_offers_its_guess_again(bot, monkeypatch, tmp_path) -> None:
    import src.autofill.facts as facts
    monkeypatch.setattr(facts, "CONFIRMED_PATH", tmp_path / "confirmed.yaml")
    sent, learned, updates = bot
    questions.ask([{"question": "Gender pronouns", "answer": "He/Him", "doubt": True,
                    "options": ["He/Him", "She/Her", "They/Them"]}], JOB)
    _tap(updates, 1, "qk:q1")
    _tap(updates, 2, "qc:q1")
    questions.poll()
    assert [r[0]["text"] for r in sent[-1][1]["reply_markup"]["inline_keyboard"]] == ["1. He/Him", "2. She/Her", "3. They/Them"]


def test_a_typed_answer_can_be_changed_too(bot) -> None:
    sent, learned, updates = bot
    questions.ask([{"question": "Why do you want to join us?"}], JOB)
    mid = questions.load()["questions"][0]["message_id"]
    updates.append({"update_id": 1, "message": {"message_id": 6, "chat": {"id": 42}, "text": "typo",
                                                "reply_to_message": {"message_id": mid}}})
    questions.poll()
    _tap(updates, 2, "qc:q1", mid)
    questions.poll()
    assert sent[-1][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "qr:q1"
    updates.append({"update_id": 3, "message": {"message_id": 7, "chat": {"id": 42}, "text": "The data work",
                                                "reply_to_message": {"message_id": mid}}})
    assert questions.poll() == 1 and learned[-1]["value"] == "The data work"


LANGS = ["Go", "Python", "Node.js / TypeScript", "Java", "Rust", "Other (please specify in open text)"]


def test_select_all_that_apply_takes_several_answers(bot) -> None:
    """Jeeves (Lever), 2026-12-11: a tick-all question stopped at one tap."""
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Which server-side languages have you used professionally? (Select all that apply)",
                          "options": LANGS, "type": "checkbox_group"}], JOB)
    rows = sent[0][1]["reply_markup"]["inline_keyboard"]
    assert rows[0][0] == {"text": "⬜ 1. Go", "callback_data": "qm:q1:0"} and rows[-2][0]["callback_data"] == "qd:q1"
    assert rows[-1][0] == {"text": "🚫 None of these apply", "callback_data": "qe:q1"}
    _tap(updates, 1, "qd:q1")                     # Done with nothing ticked: ignored
    _tap(updates, 2, "qm:q1:2")
    _tap(updates, 3, "qm:q1:1")
    _tap(updates, 4, "qm:q1:3")
    _tap(updates, 5, "qm:q1:3")                   # untick Java
    assert questions.poll() == 0 and questions.unanswered(ids) == ids
    marks = sent[-1][1]["reply_markup"]["inline_keyboard"]
    assert sent[-1][0] == "editMessageReplyMarkup" and [r[0]["text"].split()[0] for r in marks[:4]] == ["⬜", "☑️", "☑️", "⬜"]
    assert marks[-2][0]["text"] == "✅ Done (2 picked)"
    _tap(updates, 6, "qd:q1")
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert learned[-1]["value"] == ["Python", "Node.js / TypeScript"]     # in the form's order
    assert "Python, Node.js / TypeScript" in sent[-1][1]["text"]


def test_a_tick_all_answer_reopens_with_its_ticks(bot) -> None:
    sent, learned, updates = bot
    questions.ask([{"question": "Cloud platforms used? (Select all that apply)", "options": ["AWS", "GCP", "Azure"]}], JOB)
    _tap(updates, 1, "qm:q1:0")
    _tap(updates, 2, "qd:q1")
    _tap(updates, 3, "qc:q1")
    questions.poll()
    assert [r[0]["text"] for r in sent[-1][1]["reply_markup"]["inline_keyboard"][:3]] == ["☑️ 1. AWS", "⬜ 2. GCP", "⬜ 3. Azure"]


def test_a_tick_all_doubt_comes_with_the_bots_picks_ticked(bot) -> None:
    sent, learned, updates = bot
    questions.ask([{"question": "Languages used (select all that apply)", "options": LANGS, "type": "checkbox_group",
                    "answer": ["Python", "Go"], "doubt": True}], JOB)
    rows = sent[0][1]["reply_markup"]["inline_keyboard"]
    assert [r[0]["text"].split()[0] for r in rows[:3]] == ["☑️", "☑️", "⬜"] and rows[-2][0]["text"] == "✅ Done (2 picked)"


def test_a_question_answered_for_this_job_and_asked_again_is_flagged(bot) -> None:
    """LinkedIn on SmartRecruiters, 2026-12-11: answered, yet the same box asked every 4 minutes."""
    sent, learned, updates = bot
    ask = {"question": "Gender", "options": ["Male", "Female"]}
    questions.ask([ask], JOB)
    _tap(updates, 1, "qa:q1:0")
    questions.poll()
    assert questions.answered_before([ask], JOB) == ["Gender"]
    assert questions.answered_before([ask], {**JOB, "job_id": "linkedin-li-9"}) == []   # another job: fine
    assert questions.answered_before([{"question": "Pronouns"}], JOB) == []


def test_relayed_taps_are_saved_without_drawing_them_again_and_acknowledged(bot, monkeypatch) -> None:
    """The tap receiver (Cloudflare Worker) already showed the tap; the laptop only saves it."""
    sent, learned, updates = bot
    ids = questions.ask([{"question": "Are you willing to relocate?", "options": ["Yes", "No"]}], JOB)
    mid = questions.load()["questions"][0]["message_id"]
    sent.clear()
    calls = []
    held = [{"update_id": 900, "callback_query": {"id": "c", "data": "qa:q1:0",
                                                  "message": {"message_id": mid, "chat": {"id": 42}}}}]

    def relay(method, path, cfg, body=None):
        calls.append((method, path, body))
        return list(held) if path == "/updates" else {"deleted": 1}

    monkeypatch.setenv("QUESTIONS_RELAY_URL", "https://relay.example")
    monkeypatch.setenv("QUESTIONS_RELAY_KEY", "k")
    monkeypatch.setattr(questions, "_relay", relay)
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert not [m for m, _ in sent if m in ("getUpdates", "answerCallbackQuery", "editMessageReplyMarkup")]
    assert ("POST", "/ack", {"offset": 901}) in calls
    # collected again (an ack lost): handled once only
    assert questions.poll() == 0 and len(learned) == 1


def test_a_tapped_answer_shows_at_once_before_it_is_saved() -> None:
    u = {"update_id": 1, "callback_query": {"id": "c", "data": "qa:q7:1", "message": {
        "message_id": 5, "chat": {"id": 42},
        "reply_markup": {"inline_keyboard": [[{"text": "1. Yes", "callback_data": "qa:q7:0"}],
                                             [{"text": "2. No", "callback_data": "qa:q7:1"}]]}}}}
    acts = questions.instant_actions(u, "42")
    assert acts[0] == ("answerCallbackQuery", {"callback_query_id": "c", "text": "Saved: 2. No"})
    assert acts[1][1]["reply_markup"]["inline_keyboard"][0][0]["text"].startswith("⏳ 2. No")
    assert questions.instant_actions({**u, "callback_query": {**u["callback_query"],
                                     "message": {**u["callback_query"]["message"], "chat": {"id": 1}}}}, "42") == []
