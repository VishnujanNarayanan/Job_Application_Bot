"""The ATS bot answers every question but an essay with the AI itself (operator, 2026-12-18)."""
from src.atsapply import apply


class Log:
    def info(self, *a, **k):
        pass


def test_short_and_choice_questions_are_answered_and_kept_essays_are_not(monkeypatch):
    from src.autoapply import drafts
    import src.autofill.learn as learn

    kept = []
    monkeypatch.setattr(learn, "record_submission", lambda rows, url, job=None: kept.extend(rows))
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "No" if q["options"] else "Bengaluru", "by": "llm"})
    asks = [{"question": "Do you have plans to join the board of directors of a for-profit company?", "options": ["Yes", "No"],
             "type": "combobox"},
            {"question": "Which city do you live in?", "options": [], "type": "text"},
            {"question": "Top 3 reasons to join us.", "options": [], "type": "textarea"},
            {"question": "Are you open to travel?", "options": ["Yes", "No"], "type": "radio", "doubt": True, "answer": "Yes"}]
    job = {"job_id": "workday-x", "company": "Micron"}
    done = apply.ai_answer(asks, job, "https://micron.wd1.myworkdayjobs.com/x", Log())
    assert [d["question"][:12] for d in done] == ["Do you have ", "Which city d", "Are you open"]
    assert [r["value"] for r in kept] == ["No", "Bengaluru", "Yes"]
    assert all(r["by"] == "llm" for r in kept)


def test_no_answer_from_the_ai_leaves_it_asked(monkeypatch):
    from src.autoapply import drafts

    monkeypatch.setattr(drafts, "draft", lambda q, job=None: None)
    done = apply.ai_answer([{"question": "What is your passport number?", "options": [], "type": "text"}],
                           {"job_id": "j", "company": "X"}, "https://x", Log())
    assert done == []


def test_workday_down_is_never_closed() -> None:
    """2026-12-19: Workday's maintenance page ("service interruption") was read as every job closed."""
    from src.autoapply.run import not_the_jobs_fault

    assert apply.WD_DOWN.search("We are experiencing a service interruption. Your service will be restored as quickly as possible.")
    assert not apply.WD_DOWN.search("This job posting is no longer available")
    assert not_the_jobs_fault("the site is down (Workday service interruption); try later")


def test_the_ai_sees_every_option_and_the_section(monkeypatch):
    """Genpact 2026-12-24: 20 of the list's languages were sent, "English" not among them."""
    from src.autoapply import drafts
    import src.autofill.learn as learn

    seen = []
    monkeypatch.setattr(learn, "record_submission", lambda rows, url, job=None: None)
    monkeypatch.setattr(drafts, "draft", lambda q, job=None: seen.append(q) or {"answer": "English", "by": "llm"})
    every = [f"Language {i}" for i in range(30)] + ["English"]
    asks = [{"question": "Main language", "options": every[:20], "all_options": every, "type": "combobox",
             "section": "Languages (also asked there: Overall)"}]
    assert apply.ai_answer(asks, {"job_id": "j", "company": "X"}, "https://x", Log()) == asks
    assert "English" in seen[0]["options"] and seen[0]["section"].startswith("Languages")


def _complete(monkeypatch, *replies):
    from src.autoapply import drafts
    from src.autofill.facts import Facts
    import src.autofill.facts as facts
    import src.llm.client as client

    prompts, left = [], list(replies)
    monkeypatch.setattr(facts, "load_facts", lambda *a, **k: Facts())
    monkeypatch.setattr(drafts, "advert", lambda ids: "")
    monkeypatch.setattr(drafts, "_near_bullets", lambda *a, **k: [])
    monkeypatch.setattr(client, "complete", lambda model, prompt, system=None: prompts.append(prompt) or left.pop(0))
    return drafts, prompts


def test_an_answer_that_is_no_option_is_asked_once_more(monkeypatch):
    from src.autoapply.drafts import Draft

    drafts, prompts = _complete(monkeypatch, Draft(can_answer=True, answer="Very good"), Draft(can_answer=True, answer="Advanced"))
    q = {"question": "Overall", "options": ["Basic", "Advanced"], "type": "combobox", "section": "Languages"}
    assert drafts._llm(q, {}, "choice")["answer"] == "Advanced"
    assert "Languages" in prompts[0] and "not one of the OPTIONS" in prompts[1] and len(prompts) == 2


def test_an_answer_the_ai_does_not_know_is_not_pressed_for(monkeypatch):
    from src.autoapply.drafts import Draft

    drafts, prompts = _complete(monkeypatch, Draft(can_answer=False))
    assert drafts._llm({"question": "Overall", "options": ["Basic", "Advanced"], "type": "combobox"}, {}, "choice") is None
    assert len(prompts) == 1
