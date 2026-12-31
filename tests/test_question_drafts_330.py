"""#330: the questions bot comes with a suggested answer, taken or edited in one tap."""

import pytest

from src.autoapply import drafts, questions


@pytest.fixture
def bot(monkeypatch, tmp_path):
    sent, learned, updates = [], [], []
    monkeypatch.setattr(questions, "STORE", tmp_path / "questions.json")
    monkeypatch.setattr(questions, "auto_answer_on", lambda: False)  # these test asking; auto-answer has its own tests
    monkeypatch.setenv("TELEGRAM_QUESTIONS_BOT_TOKEN", "t")
    monkeypatch.delenv("QUESTIONS_RELAY_URL", raising=False)  # the laptop's relay: never in tests
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")

    def call(method, **payload):
        sent.append((method, payload))
        if method == "sendMessage":
            return {"message_id": 100 + len(sent)}
        if method == "getUpdates":
            out = list(updates)
            updates.clear()
            return out
        if method.startswith("edit"):
            return {"message_id": payload.get("message_id")}
        return {}

    monkeypatch.setattr(questions, "_call", call)
    import src.autofill.learn as learn
    monkeypatch.setattr(learn, "record_submission", lambda fields, url, **kw: learned.extend(fields))
    monkeypatch.setattr(questions, "not_reusable", lambda q, answer: None)
    monkeypatch.setattr(questions, "drafts_on", lambda: True)
    return sent, learned, updates


JOB = {"job_id": "lever-acme-1", "company": "Acme", "role": "Data Engineer", "url": "https://jobs.lever.co/acme/1"}


def _tap(updates, n, data, mid):
    updates.append({"update_id": n, "callback_query": {"id": f"c{n}", "data": data,
                                                       "message": {"message_id": mid, "chat": {"id": 42}}}})


@pytest.mark.parametrize("q", [
    {"question": "What gender do you identify as?", "options": ["Male", "Female"]},
    {"question": "What is your current CTC?"},
    {"question": "Do you hold any other offers?", "type": "combobox"},
    {"question": "Are you currently subject to any post-employment obligations?", "options": ["Yes", "No"]},
    {"question": "If yes, please briefly describe.", "type": "textarea"},
    {"question": "Kindly enter National ID number"},
    {"question": "Are you ready to work 2 days WFO?", "type": "combobox"},  # a list whose options weren't read
    {"question": "Experience with Kubernetes?", "options": ["SVGs not supported."] * 4},  # options read wrong
    {"question": "Location", "type": "file"},
    {"question": "Current location?", "note": "the box refused the city"},
])
def test_never_suggested_only_asked(q) -> None:
    assert drafts.kind(q) is None


def test_kinds() -> None:
    assert drafts.kind({"question": "How would you rate your Python?", "options": ["Basic", "Advanced"]}) == "choice"
    assert drafts.kind({"question": "Why do you want to join Figma?", "type": "textarea"}) == "essay"
    assert drafts.kind({"question": "How many years of exp you have in Python"}) == "short"


def test_a_comparable_tool_is_named_as_one(monkeypatch) -> None:
    """"Which Azure services have you used?" got a bullet about AWS and not a word on Azure (Atlas Copco, 2026-12-31)."""
    monkeypatch.setattr(drafts, "bullets", lambda: (("my role as Data Engineer at Acme", "Built a data platform on AWS in Python."),))
    drafts._bullet_keys.cache_clear()
    try:
        got = drafts.bullet_answer("Have you worked with Microsoft Azure? Describe your experience.")[0]
        assert got.startswith("My hands-on work is with AWS, which is comparable to ") and "Azure" in got and got.endswith("Acme, I built a data platform on AWS in Python.")
        assert "comparable" not in drafts.bullet_answer("Describe your experience with AWS.")[0]
    finally:
        drafts._bullet_keys.cache_clear()


def test_an_essay_naming_a_tool_is_answered_with_the_bullet_that_proves_it(monkeypatch) -> None:
    monkeypatch.setattr(drafts, "bullets", lambda: (
        ("my role as Data Engineer at Acme Corp", "Built Apache Airflow pipelines loading 2M rows a day."),
        ("my project Fraud App", "Wrote a Flask API serving fraud scores."),
    ))
    drafts._bullet_keys.cache_clear()
    try:
        got = drafts.bullet_answer("Describe your experience with Airflow in production.")
        assert got[0] == "In my role as Data Engineer at Acme Corp, I built Apache Airflow pipelines loading 2M rows a day."
        assert drafts.bullet_answer("How many years of experience do you have with Airflow?") is None
        assert drafts.bullet_answer("Describe your experience with Kubernetes.") is None  # no bullet proves it
    finally:
        drafts._bullet_keys.cache_clear()


def test_a_list_answer_must_be_one_of_its_options(monkeypatch) -> None:
    import src.llm.client as client

    monkeypatch.setattr(drafts, "advert", lambda ids: "")
    q = {"question": "Open to an early stage startup?", "options": ["Yes", "No"], "type": "radio"}
    monkeypatch.setattr(client, "complete", lambda model, prompt, system=None: drafts.Draft(
        can_answer=True, answer="yes ", source="saved answer"))
    assert drafts.draft(q) == {"answer": "Yes", "source": "saved answer", "by": "llm"}
    monkeypatch.setattr(client, "complete", lambda model, prompt, system=None: drafts.Draft(
        can_answer=True, answer="Maybe", source="x"))
    assert drafts.draft(q) is None                                   # not an option: no suggestion
    monkeypatch.setattr(client, "complete", lambda model, prompt, system=None: drafts.Draft(can_answer=False))
    assert drafts.draft(q) is None


def test_a_dressed_option_takes_the_answer_that_names_it(monkeypatch) -> None:
    """Greenhouse's "- Yes" / "- No" (6sense, 2026-12-17): the LLM's "Yes" is that option, not dropped."""
    import src.llm.client as client

    monkeypatch.setattr(drafts, "advert", lambda ids: "")
    q = {"question": "Would you be comfortable working in a hybrid mode?", "options": ["- Yes", "- No"], "type": "combobox"}
    monkeypatch.setattr(client, "complete", lambda model, prompt, system=None: drafts.Draft(
        can_answer=True, answer="Yes", source="saved answers"))
    assert drafts.draft(q) == {"answer": "- Yes", "source": "saved answers", "by": "llm"}
    # Two options alike once dressing is gone: neither is guessed.
    assert drafts._one_of("30 days", ["<30 days", ">30 days"]) is None


def test_the_prompt_carries_the_options_and_no_private_facts(monkeypatch) -> None:
    from src.autofill.facts import Facts, Salary

    facts = Facts(values={"email": "me@x.com", "phone": "+91 9", "date_of_birth": "2000", "city": "Chennai",
                          "years_experience": 2}, salary=Salary(current=3.6, expected_min=6), answers=[])
    q = {"question": "Which AWS tools have you used?", "options": ["IAM", "CloudTrail", "None of these"],
         "type": "checkbox_group"}
    prompt = drafts._prompt(q, {"company": "Acme", "role": "SRE"}, facts, "", "choice")
    assert "- IAM" in prompt and "- CloudTrail" in prompt and "several answers allowed" in prompt
    assert "Chennai" in prompt and "me@x.com" not in prompt and "+91" not in prompt and "2000" not in prompt


def test_use_and_save_takes_the_suggestion(bot, monkeypatch) -> None:
    sent, learned, updates = bot
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "I built Airflow pipelines.",
                                                               "source": "bullet (Airflow)", "by": "bullet"})
    ids = questions.ask([{"question": "Describe your Airflow experience", "type": "textarea"}], JOB)
    text, markup = sent[0][1]["text"], sent[0][1]["reply_markup"]["inline_keyboard"]
    assert "🤖 Suggested: I built Airflow pipelines." in text and "(from bullet (Airflow))" in text
    assert [r[0]["text"] for r in markup][:2] == ["✅ Use & save", "✏️ Edit"]
    assert questions.unanswered(ids) == ids                        # nothing saved before a tap
    _tap(updates, 1, "qu:q1", 101)
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert learned[0]["value"] == "I built Airflow pipelines." and learned[0]["by"] == "bullet"


def _edit(bot, monkeypatch):
    sent, learned, updates = bot
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "LLM text", "source": "bullets", "by": "llm"})
    ids = questions.ask([{"question": "Why do you want to join Acme?", "type": "textarea"}], JOB)
    _tap(updates, 1, "qx:q1", 101)
    questions.poll()
    prompt = next(p for m, p in sent if m == "sendMessage" and "force_reply" in str(p.get("reply_markup")))
    assert "<code>LLM text</code>" in prompt["text"]               # the suggestion, to copy and change
    pid = questions.load()["questions"][0]["prompt_id"]
    updates.append({"update_id": 2, "message": {"message_id": 9, "chat": {"id": 42}, "text": "My own text",
                                                "reply_to_message": {"message_id": pid}}})
    assert questions.poll() == 0 and questions.unanswered(ids) == ids  # an edit is not saved by itself
    shown = [p for m, p in sent if m == "editMessageText"][-1]
    labels = [r[0]["text"] for r in shown["reply_markup"]["inline_keyboard"]]
    assert "Your version: My own text" in shown["text"] and labels[0] == "💾 Save & use mine"
    assert labels[1].startswith("↩️") and labels[2].startswith("📌 Use mine for Acme only") and labels[3] == "✖️ Leave it"
    return ids


def test_edit_then_save_mine(bot, monkeypatch) -> None:
    ids = _edit(bot, monkeypatch)
    _, learned, updates = bot
    _tap(updates, 3, "qs:q1", 101)
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert learned[0]["value"] == "My own text" and not learned[0]["company_only"] and learned[0]["by"] is None


def test_edit_then_use_the_suggested_one(bot, monkeypatch) -> None:
    ids = _edit(bot, monkeypatch)
    _, learned, updates = bot
    _tap(updates, 3, "qu:q1", 101)
    assert questions.poll() == 1 and questions.unanswered(ids) == [] and learned[0]["value"] == "LLM text"


def test_edit_then_mine_for_this_company_only(bot, monkeypatch) -> None:
    ids = _edit(bot, monkeypatch)
    sent, learned, updates = bot
    _tap(updates, 3, "qo:q1", 101)
    assert questions.poll() == 1 and questions.unanswered(ids) == []
    assert learned[0]["value"] == "My own text" and learned[0]["company_only"] is True
    assert "for Acme only" in [p for m, p in sent if m == "editMessageText"][-1]["text"]


def test_edit_then_leave_it_keeps_the_question_waiting(bot, monkeypatch) -> None:
    ids = _edit(bot, monkeypatch)
    sent, learned, updates = bot
    _tap(updates, 3, "ql:q1", 101)
    assert questions.poll() == 0 and questions.unanswered(ids) == ids and not learned
    back = [p for m, p in sent if m == "editMessageText"][-1]
    assert back["text"].startswith("❓ Why do you want to join Acme?") and "🤖 Suggested: LLM text" in back["text"]


def test_a_company_only_answer_stays_with_that_company(tmp_path) -> None:
    from src.autofill.facts import load_facts
    from src.autofill.learn import record_submission
    from src.autofill.matcher import match_form

    learned, answers = tmp_path / "ats_learned.yaml", tmp_path / "ats_answers.yaml"
    answers.write_text("answers: {}\n")
    record_submission([{"question": "What draws you to this team?", "value": "Their data platform", "options": [],
                        "type": "text", "source": "", "filled": None, "asked": True, "company_only": True}],
                      "https://www.linkedin.com/jobs/", job={"company": "Acme"}, path=learned, answers_path=answers)
    facts = load_facts(profile_path=tmp_path / "none.json", answers_path=answers, learned_path=learned)
    field = [{"ref": "a", "label": "What draws you to this team?", "type": "text", "options": [], "required": True}]
    here = match_form(field, facts, {"company": "Acme"}, site="www.linkedin.com", auto=True)[0]
    other = match_form(field, facts, {"company": "Globex"}, site="www.linkedin.com", auto=True)[0]
    assert here.get("value") == "Their data platform"
    assert other.get("value") != "Their data platform"


def test_questions_already_waiting_get_their_suggestion(bot, monkeypatch) -> None:
    sent, learned, updates = bot
    monkeypatch.setattr(questions, "drafts_on", lambda: False)    # asked before #330
    ids = questions.ask([{"question": "Why do you want to join Acme?", "type": "textarea"},
                         {"question": "What gender do you identify as?", "options": ["Male", "Female"]}], JOB)
    assert "Suggested" not in sent[0][1]["text"]                 # asked before #330: no suggestion
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: drafts.kind(q) and
                        {"answer": "Their data platform", "source": "advert", "by": "llm"})
    assert questions.suggest_open() == 1
    edit = [p for m, p in sent if m == "editMessageText"][-1]
    assert edit["message_id"] == questions.load()["questions"][0]["message_id"]
    assert "🤖 Suggested: Their data platform" in edit["text"]
    assert edit["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "qu:q1"
    assert questions.unanswered(ids) == ids


@pytest.mark.parametrize("label,options,want", [
    ("I identify my gender as:", ["Male", "Female", "Non-binary"], "Male"),
    ("Please confirm your gender", ["Woman", "Man", "Prefer not to say"], "Man"),
    ("Gender", ["Cisgender woman", "Cisgender man"], "Cisgender man"),
    ("Sex", ["F", "M"], "M"),
    ("Gender", [], "Male"),
])
def test_gender_is_one_fact_however_it_is_worded(label, options, want) -> None:
    from src.autofill.facts import Facts, Salary
    from src.autofill.matcher import match_form

    facts = Facts(values={"gender": "Male"}, salary=Salary(current=None, expected_min=None), answers=[])
    d = match_form([{"ref": "a", "label": label, "type": "select" if options else "text", "options": options,
                     "required": True}], facts, {"company": "X"}, site="greenhouse", auto=True)[0]
    assert (d["action"], d["value"]) == ("fill", want)


def test_gender_with_no_man_in_the_list_is_asked_not_skipped() -> None:
    from src.autofill.facts import Facts, Salary
    from src.autofill.matcher import match_form

    facts = Facts(values={"gender": "Male"}, salary=Salary(current=None, expected_min=None), answers=[])
    f = {"ref": "a", "label": "Gender identity", "type": "select", "options": ["Cisgender", "Transgender"], "required": True}
    assert match_form([f], facts, {"company": "X"}, site="greenhouse", auto=True)[0]["action"] == "unknown"


def test_the_message_names_the_company_and_hides_an_old_guess_beside_a_suggestion(monkeypatch) -> None:
    from src.autoapply import questions

    monkeypatch.setattr(questions, "_job_of", lambda jid: {"company": "IFS", "role": "Lead Data Engineer"})
    q = {"id": "q1", "question": "Detail where your skills meet the role", "type": "textarea", "jobs": ["j1"],
         "guess": "2", "draft": {"answer": "My ETL work...", "source": "bullets", "by": "llm"}}
    text, _ = questions._message(q, questions._who(q))
    assert "Asked by IFS — Lead Data Engineer" in text and "guess would have been" not in text


def test_an_answer_that_begins_one_option_is_that_option() -> None:
    """JLL (2026-12-18): "Yes" for "Yes, I consent to the use of AI ..." was dropped and asked."""
    from src.autoapply import drafts

    opts = ["Select One", "Yes, I consent to the use of AI on this job application",
            "No, I do not consent to the use of AI on this job application"]
    assert drafts._one_of("Yes", opts) == opts[1]
    assert drafts._one_of("No", opts) == opts[2]
    assert drafts._one_of("Yes", ["Yes, full time", "Yes, part time", "No"]) is None  # two begin so


# --- answered on the spot (operator, 2026-12-23) -------------------------------------------


def test_a_suggested_answer_is_saved_at_once_and_the_operator_is_told(bot, monkeypatch) -> None:
    sent, learned, _ = bot
    monkeypatch.setattr(questions, "auto_answer_on", lambda: True)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "Yes", "source": "facts", "by": "llm"})
    ids = questions.ask([{"question": "Are you willing to work from Hyderabad?", "options": ["Yes", "No"]}], JOB)
    assert questions.unanswered(ids) == []
    assert learned and learned[0]["value"] == "Yes"
    text = next(p["text"] for m, p in sent if m == "sendMessage")
    assert text.startswith("🤖 Answered for you (Acme — Data Engineer)") and "→ Yes" in text
    q = questions.load()["questions"][0]
    assert q["auto"] is True and q["by"] == "llm"


def test_a_question_nothing_can_answer_is_still_asked(bot, monkeypatch) -> None:
    sent, learned, _ = bot
    monkeypatch.setattr(questions, "auto_answer_on", lambda: True)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: None)
    ids = questions.ask([{"question": "Does any near relative work here?", "options": ["Yes", "No"]}], JOB)
    assert questions.unanswered(ids) == ids
    assert not learned
    assert not any("Answered for you" in p.get("text", "") for m, p in sent)


def test_open_questions_are_answered_by_the_backlog_pass(bot, monkeypatch) -> None:
    sent, learned, _ = bot
    monkeypatch.setattr(questions, "auto_answer_on", lambda: False)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "15", "source": "facts", "by": "llm"})
    ids = questions.ask([{"question": "Notice period in days?"}], JOB)
    assert questions.unanswered(ids) == ids          # asked, as before
    answered, left = questions.answer_open()
    assert (answered, left) == (1, 0)
    assert learned[-1]["value"] == "15"
