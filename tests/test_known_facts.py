"""A saved fact asked for in words the rules don't know is answered from the saved fact, never by the AI's own words."""

from contextlib import nullcontext

import pytest

from src.autoapply import drafts, known_facts as K
from src.autofill.facts import Facts, Salary

INDIA = {"company": "Acme", "location": "Pune, India", "job_id": "j1"}


@pytest.fixture
def ai(monkeypatch):
    """The AI's replies, in order: what it says is asked, then its second look. Its prompts are kept."""
    facts = Facts(values={"citizenship": "India", "notice_days": 0}, salary=Salary(current=3.6, expected_min=6), answers=[
        {"key": "relatives", "asks": ["any relatives"], "answer": "No", "choose": ["No"], "source": "answers:relatives", "trusted": True},
        {"key": "nationality", "asks": ["nationality"], "answer": "Indian", "choose": ["Indian"], "source": "answers:nationality", "trusted": True},
        {"key": "pan_number", "asks": ["pan"], "answer": "SECRET123", "choose": [], "source": "answers:pan_number", "trusted": True},
        {"key": "learned_one", "asks": ["old"], "answer": "x", "choose": [], "source": "learned:l1", "trusted": True}])
    monkeypatch.setattr("src.autofill.facts.load_facts", lambda *a, **k: facts)
    import src.llm.client as client
    said = {"fact": "none", "option": "", "ok": True, "prompts": [], "more": {}}

    def complete(model, prompt, **kw):
        said["prompts"].append(prompt)
        return K.Which(fact=said["fact"], option=said["option"], **said["more"]) if model is K.Which else K.Check(true_answer=said["ok"])
    monkeypatch.setattr(client, "complete", complete)
    monkeypatch.setattr(client, "only_providers", lambda *a: nullcontext())
    return said


def ask(q, options=(), kind="text", job=INDIA):
    return (K.answer({"question": q, "options": list(options), "type": "combobox" if options else kind}, job) or {}).get("answer")


def test_the_amount_is_the_saved_one_and_is_never_sent(ai) -> None:
    ai["fact"] = "current_ctc"
    assert ask("What is your CCTC in LPA ?") == "3.6"
    assert ask("Total CTC - Fixed+Variable (INR_Annual)") == "360000"
    assert ask("What do you draw?", ["Less than 5 lacs", "5-10 lacs", "More than 50 lacs"]) == "Less than 5 lacs"
    ai["fact"] = "expected_ctc"
    assert ask("Least you would accept") == "600000"
    assert ask("What was your last bonus amount?") is None
    ai["fact"] = "current_ctc"
    assert ask("What salary do you expect?") is None  # the AI took one for the other
    assert not any(x in p for p in ai["prompts"] for x in ("3.6", "360000", "600000", "SECRET123", "pan_number", "learned_one"))


def test_a_list_takes_the_option_that_states_the_fact(ai) -> None:
    ai.update(fact="work_authorization", option="I have permanent work rights")
    opts = ["I have permanent work rights", "I require sponsorship"]
    assert ask("Which best describes your right to work?", opts) == "I have permanent work rights"
    ai["option"] = "Something the form does not offer"
    assert ask("Which best describes your right to work?", opts) is None


def test_work_rights_are_only_known_at_home(ai) -> None:
    ai.update(fact="work_authorization", option="Yes")
    for place in ("London, United Kingdom", "Remote", ""):
        assert ask("Do you have the right to work?", ["Yes", "No"], job={"company": "Acme", "location": place}) is None, place


def test_unsure_or_unknown_is_asked(ai) -> None:
    ai["fact"] = "none"
    assert ask("What is your favourite colour?") is None
    ai["fact"] = "made_up_fact"
    assert ask("What is your favourite colour?") is None
    ai.update(fact="relatives", option="No", ok=False)
    assert ask("Tick Yes if none of your family works here", ["Yes", "No"]) is None


def test_the_text_is_the_saved_answer_not_the_ais(ai) -> None:
    ai["fact"] = "nationality"
    assert ask("Which nation are you a national of?") == "Indian"
    ai["fact"] = "notice_period"
    assert ask("Time remaining if currently serving:") == "Immediately"
    ai["fact"] = "relatives"
    assert ask("If yes, please give their name and role (if no, N/A)") == "N/A"
    ai["fact"] = "nationality"
    assert ask("If yes, please give details") is None


def test_ids_logins_and_other_people_never_reach_the_ai(ai) -> None:
    for q in ("Kindly enter National ID number", "Telegram Username", "Your supervisor's name", "Enter your employee ID"):
        assert ask(q) is None
    assert ai["prompts"] == []


def test_a_barred_topic_goes_through_the_saved_facts(ai) -> None:
    ai["fact"] = "current_ctc"
    q = {"question": "What is your CCTC in LPA ?", "options": [], "type": "text"}
    assert drafts.kind(q) is None and drafts.draft(q, INDIA)["answer"] == "3.6"


def test_relatives_elsewhere_are_not_the_saved_fact(ai) -> None:
    ai.update(fact="relatives", option="No")
    assert ask("Is any of your kin on our payroll?", ["Yes", "No"]) == "No"
    assert ask("Do any of your relatives work for a competitor of Acme?", ["Yes", "No"]) is None


def test_a_salary_is_converted_here_not_by_the_ai(ai, monkeypatch) -> None:
    monkeypatch.setattr("src.autofill.matcher._rates", lambda: {"USD": 80.0})
    ai["fact"] = "expected_ctc"
    for more, q, want in (({"currency": "USD"}, "Pay wanted, in USD?", "7500"), ({"period": "month"}, "Monthly pay wanted, in $?", "625"),
                          ({"currency": "INR", "period": "hour"}, "Hourly pay wanted, in dollars?", "3.61"),
                          ({"period": "month"}, "What do you want a month?", "50000"), ({"currency": "USD"}, "What pay would you want?", None),
                          ({"currency": "USD"}, "Pay wanted, in yen?", None)):
        ai["more"] = more
        assert ask(q) == want, q
    ai["more"] = {"currency": "INR"}  # wrong, and overruled by what the form shows
    assert ask("Pay wanted", ["$0 - $5k", "$5k - $10k", "$10k+"]) == "$5k - $10k"
    assert ask("Pay wanted", ["$40,000 - $60,000", "$60,000 - $80,000"]) == "$40,000 - $60,000"  # the closest
    assert not any(x in p for p in ai["prompts"] for x in ("600000", "7500", "50000"))


def test_a_hike_and_both_salaries_are_worked_out(ai) -> None:
    ai["fact"] = "expected_hike"
    assert ask("What percentage hike do you expect?") == "67"
    assert ask("What hike do you expect?", ["10-20%", "20-40%", "More than 40%"]) == "More than 40%"
    ai["fact"] = "current_ctc"
    assert ask("What percentage hike do you expect?") is None  # the AI took one for the other
    ai["fact"] = "both_ctc"
    assert ask("Please share your present and wanted CTC") == "Current: 3.6 LPA, Expected: 6 LPA"


def test_a_worked_out_answer_needs_the_second_look(ai) -> None:
    ai.update(fact="notice_period", more={"worked_out": "2 weeks"})
    assert ask("Notice, in weeks?") == "2 weeks"
    ai["ok"] = False
    assert ask("Notice, in weeks?") is None


def test_the_ask_in_dollars_is_multiplied_the_current_salary_is_not(ai, monkeypatch) -> None:
    from src.autofill.facts import load_facts
    from src.autofill.matcher import match_form

    monkeypatch.setattr("src.autofill.matcher._rates", lambda: {"USD": 80.0, "EUR": 100.0})
    facts = load_facts()  # the fixture's
    facts.salary.usd_times = 2
    ai["fact"] = "expected_ctc"
    assert ask("Pay wanted, in USD?") == "15000"
    assert ask("Pay wanted", ["$0 - $10k", "$10k - $20k"]) == "$10k - $20k"
    assert ask("Pay wanted, in EUR?") == "6000" and ask("What pay would you want?") == "600000"
    ai["fact"] = "current_ctc"
    assert ask("What do you earn now, in USD?") == "4500"

    def rule(q, options=()):
        f = {"ref": "q", "label": q, "type": "combobox" if options else "text", "options": list(options), "required": True}
        return match_form([f], facts, {}, auto=True)[0].get("value")
    assert rule("Expected salary in USD") == "15000" and rule("Current salary in USD") == "4500"
    assert rule("Expected CTC") == "600000" and rule("Expected salary in EUR") == "6000"
    assert rule("Expected salary", ["$0 - $10k", "$10k - $20k"]) is None
