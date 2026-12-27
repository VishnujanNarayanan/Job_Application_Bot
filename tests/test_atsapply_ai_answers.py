"""The ATS bot answers every question but an essay with the AI itself (operator, 2026-12-18)."""
import pytest

from src.atsapply import apply


class Log:
    def info(self, *a, **k):
        pass


def test_short_choice_and_essay_questions_are_answered_and_kept(monkeypatch):
    """Essays too, by Easy Apply's writer (operator, 2026-12-27); one about the company is kept for it alone."""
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
    apply._RUN_ANSWERS.clear()
    done = apply.ai_answer(asks, job, "https://micron.wd1.myworkdayjobs.com/x", Log())
    assert [d["question"][:12] for d in done] == ["Do you have ", "Which city d", "Top 3 reason", "Are you open"]
    assert [(r["value"], r["company_only"]) for r in kept] == [("No", False), ("Bengaluru", False), ("Bengaluru", True)]  # the doubt goes as it stands, never saved
    assert all(r["by"] == "llm" for r in kept)
    assert apply.essays_text() == "✍️ Top 3 reasons to join us.\nBengaluru"  # told with the "Applied" message
    apply._RUN_ANSWERS.clear()


def test_no_answer_from_the_ai_leaves_it_asked(monkeypatch):
    from src.autoapply import drafts

    monkeypatch.setattr(drafts, "draft", lambda q, job=None: None)
    done = apply.ai_answer([{"question": "What is your passport number?", "options": [], "type": "text"}],
                           {"job_id": "j", "company": "X"}, "https://x", Log())
    assert done == []


@pytest.mark.parametrize("label, asked", [("To month", False), ("From year", False), ("Start date", False),
                                          ("What is your notice period in months?", True)])
def test_a_bare_date_box_is_never_the_ais(monkeypatch, label, asked):
    """Jabil's "To month" was answered with the wanted pay, "50000" (2026-12-26)."""
    from src.autoapply import drafts
    from src.autofill import learn

    monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": "50000"})
    monkeypatch.setattr(learn, "record_submission", lambda *a, **k: None)
    done = apply.ai_answer([{"question": label, "options": [], "type": "text"}], {"job_id": "j", "company": "X"}, "https://x", Log())
    assert bool(done) is asked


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


@pytest.fixture
def forms(monkeypatch, tmp_path):
    """The saved answers and the matcher as they are, on invented facts: (ask, decide)."""
    import json

    import src.autofill.learn as learn
    from src.autoapply import drafts
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form

    (tmp_path / "p.json").write_text(json.dumps({"personal": {"name": "Test Person", "location": "Pune, India"}}))
    (tmp_path / "a.yaml").write_text("answers:\n  citizenship: India\n  sponsorship_abroad: true\n")
    paths = (tmp_path / "p.json", tmp_path / "a.yaml", tmp_path / "ats_learned.yaml")
    real = learn.record_submission
    monkeypatch.setattr(learn, "record_submission",
                        lambda rows, url, job=None: real(rows, url, job, path=paths[2], answers_path=paths[1]))
    monkeypatch.setattr(apply, "_RUN_ANSWERS", [])

    def decide(q, options, kind, company, place=""):
        field = {"ref": "r", "label": q, "context": q, "type": kind, "options": options, "required": True}
        d = match_form([field], load_facts(*paths), {"company": company, "location": place},
                       site="greenhouse/" + company.lower(), auto=True)[0]
        return d["action"], d.get("value")

    def ask(q, options, kind, answer, doubt=False, company="Alpha"):
        monkeypatch.setattr(drafts, "draft", lambda q, job=None: {"answer": answer, "by": "llm"})
        a = {"question": q, "options": options, "type": kind, "doubt": doubt, "answer": answer if doubt else None}
        return apply.ai_answer([a], {"job_id": "j", "company": company, "role": "Data Engineer"},
                               f"https://job-boards.greenhouse.io/{company.lower()}/1", Log())

    return ask, decide


US = "Austin, TX, United States"


@pytest.mark.parametrize("q, answer", [("Will you require sponsorship for employment visa status?", "No"),
                                       ("Are you legally authorized to work in the country where this job is located?", "Yes")])
def test_a_doubt_from_a_job_with_no_place_never_answers_for_a_us_job(forms, q, answer):
    ask, decide = forms
    before = decide(q, ["Yes", "No"], "combobox", "Beta", US)
    assert ask(q, ["Yes", "No"], "combobox", answer, doubt=True)  # settled: not asked
    assert decide(q, ["Yes", "No"], "combobox", "Beta", US) == before != ("fill", answer)


@pytest.mark.parametrize("q, options, kind, answer", [
    ("Preferred work location", [], "text", "Pune"),
    ("How many years of experience do you have in the role you are applying for?", [], "text", "1"),
    ("Are you able to commute to the office for this position?", ["Yes", "No"], "radio", "Yes")])
def test_an_answer_tied_to_one_job_stays_with_it(forms, q, options, kind, answer):
    ask, decide = forms
    before = [decide(q, options, kind, c, US) for c in ("Alpha", "Beta")]
    assert ask(q, options, kind, answer)
    assert [decide(q, options, kind, c, US) for c in ("Alpha", "Beta")] == before
    # This form still gets it, as the endpoint has none.
    assert apply._run_answer(q, {"type": kind, "options": options}) == answer


def test_a_companys_own_question_is_kept_for_it_and_a_general_one_for_all(forms):
    ask, decide = forms
    q = "Do you know anyone at our organisation?"
    assert ask(q, ["Yes", "No"], "radio", "No")
    assert decide(q, ["Yes", "No"], "radio", "Alpha") == ("fill", "No")
    assert decide(q, ["Yes", "No"], "radio", "Beta") != ("fill", "No")
    q = "Do you hold a full driving licence?"
    assert ask(q, ["Yes", "No"], "radio", "No")
    assert decide(q, ["Yes", "No"], "radio", "Beta") == ("fill", "No")


@pytest.mark.parametrize("q, holds", [
    ("Are you willing to relocate?", "job"), ("Which city do you live in?", "any"), ("Which office do you prefer?", "job"),
    ("Do you live within 50 miles of Austin?", "job"), ("Rate your Python skills", "any"), ("Years with COBOL", "any"),
    ("Have you used Alpha before?", "company"), ("What do you like about us?", "company"),
    ("Do you have experience as a Data Engineer?", "job"), ("What is your highest qualification?", "any")])
def test_how_far_an_answer_holds(q, holds):
    from src.autoapply import drafts

    assert drafts.scope(q, "x", {"company": "Alpha", "role": "Data Engineer"}, "https://jobs.lever.co/alpha/1") == holds


def test_this_runs_answer_fills_only_what_has_no_answer(monkeypatch):
    import json

    decisions = [{"ref": "a", "question": "Preferred work location *", "action": "unknown", "reason": "x"},
                 {"ref": "b", "question": "Preferred work location", "action": "fill", "value": "Delhi"},
                 {"ref": "c", "question": "Preferred work location", "action": "unknown"}]
    monkeypatch.setattr(apply, "_forward", lambda r: {"status": 200, "text": json.dumps({"decisions": decisions})})
    monkeypatch.setattr(apply, "_RUN_ANSWERS", [{"question": "Preferred work location", "value": "Pune"}])
    fields = [{"ref": "a", "type": "text"}, {"ref": "b", "type": "text"}, {"ref": "c", "type": "select", "options": ["Goa"]}]
    got = json.loads(apply._forward_ats({"url": "http://x/autofill/match", "data": json.dumps({"fields": fields})})["text"])["decisions"]
    assert [(d["action"], d.get("value")) for d in got] == [("fill", "Pune"), ("fill", "Delhi"), ("unknown", None)]


@pytest.mark.parametrize("again, stuck", [([], []), ([{"question": "Notice board size?"}], ["Notice board size?"])])
def test_a_components_answer_is_checked_by_reading_the_form_again(monkeypatch, again, stuck):
    """SmartRecruiters and SuccessFactors draw their own fields: filled by the second reading."""
    class Page:
        def evaluate(self, js, arg=None):
            return [] if "__jabShows" in js else 0

    monkeypatch.setattr(apply, "wait_filled", lambda page, after=0: None)
    asked = {"question": "Notice board size?", "answer": None, "component": True, "ai_answer": "Large"}
    kept = {"question": "Open to travel?", "answer": "Yes", "doubt": True}
    out = apply.put_answers(Page(), "j", [asked, kept], lambda: again, Log())
    assert [d["question"] for d in out] == stuck and all("Large" in d["note"] for d in out)
