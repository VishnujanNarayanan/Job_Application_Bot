"""Answers that would have been false on a form (review of the Workday branch, 2026-12-25). Made-up people and companies."""
import json
from datetime import date

import pytest

from src.autofill.facts import Facts, load_facts
from src.autofill.learn import record_submission
from src.autofill.matcher import match_form

V = {"citizenship": "India", "country": "India", "city": "Pune", "current_company": "Acme Analytics", "notice_days": 15,
     "willing_to_relocate": "Yes"}
YN = ("Yes", "No")
NA = ("Yes", "No", "Not Applicable")
HOME, US = "Pune, India", "Austin, TX, United States"


def ask(q, opts=YN, loc=HOME, kind="combobox", company="Globex", facts=None, required=True, context=None):
    f = {"ref": "r", "label": q, "context": q if context is None else context, "type": kind, "options": list(opts), "required": required}
    d = match_form([f], facts or Facts(values=dict(V), answers=[]), {"company": company, "location": loc},
                   site="workday/globex", auto=True, today=date(2026, 12, 25))[0]
    return d.get("value") if d["action"] in ("fill", "review") else None


# --- the right to work ------------------------------------------------------------------------------

@pytest.mark.parametrize("q", [
    "Do you have a non-compete that limits where you are allowed to work?",
    "Is there anything that would prevent you from being legally able to work in India?",
    "Are there any restrictions on where you are legally allowed to work?",
    "Are you subject to any agreement under which you are not allowed to work for a competitor?",
    "Have you ever been refused a work permit?",
    "Has your work authorization ever been revoked?",
    "Are you allowed to work night shifts?",
    "Are you permitted to work overtime?"])
def test_a_restriction_is_not_an_authorisation(q) -> None:
    assert ask(q) is None


@pytest.mark.parametrize("q", [
    "Are you legally authorized to work in India?",
    "Are you authorized to work in India without restriction?",
    "Are you entitled to work in India without sponsorship?",
    "Are you able to work in India without visa sponsorship?",
    "Are you legally eligible to work in India for any employer?",
    "We are not able to sponsor visas. Are you legally authorized to work in the country of this job?",
    "Applicants not authorized to work will be rejected. Do you have the right to work in India?",
    "Are you authorized to work for Globex Private Limited in India?",
    "Are you authorized for employment in the country where this position is based?",
    "Do you have the right to work in India? You will need to provide proof of your right to work."])
def test_the_plain_question_is_still_yes_at_home_and_no_abroad(q) -> None:
    assert ask(q) == "Yes"
    assert ask(q.replace("India", "the United States"), loc=US) == "No"


@pytest.mark.parametrize("q", ["Do you require a work permit to work in {}?", "Will you need work authorization to work in {}?",
                               "Do you need a residence permit to work in {}?", "Would you need to apply for a work permit in {}?"])
def test_needing_a_permit_is_the_opposite_of_having_one(q) -> None:
    for opts in (YN, NA):
        assert (ask(q.format("the United States"), opts, US), ask(q.format("India"), opts)) == ("Yes", "No")


def test_having_a_permit_and_sponsorship_are_as_before() -> None:
    assert ask("Do you possess a valid work permit for the country of this job?", NA) == "Not Applicable"
    assert ask("Do you possess a valid work permit for the country of this job?", NA, US) == "No"
    assert (ask("Will you now or in the future require sponsorship?"), ask("Will you require sponsorship?", loc=US)) == ("No", "Yes")
    for q in ("Do you need sponsorship to obtain work authorization?",
              "Will you require employer sponsorship for a visa or work authorization, now or in the future?"):
        assert (ask(q), ask(q, loc=US)) == ("No", "Yes")


def test_a_ground_that_denies_citizenship_is_never_the_citizens() -> None:
    q = "Are you legally eligible to work in the country? Which best describes you?"
    not_mine = ["I hold a work visa", "I hold a residence permit", "I am not a citizen of the country and need a visa"]
    assert ask(q, not_mine) is None
    assert ask(q, [*not_mine, "I am a citizen of the country"]) == "I am a citizen of the country"


def test_of_several_kinds_of_yes_the_citizens_is_picked() -> None:
    q = "Are you authorized to work in India?"
    assert ask(q, ["Yes, I hold a work visa", "Yes, I am a citizen", "No"]) == "Yes, I am a citizen"
    assert ask(q, ["Yes, with sponsorship", "Yes, without sponsorship", "No"]) == "Yes, without sponsorship"
    assert ask("Are you legally entitled to work in India?", ["Yes, I am a citizen of Nepal or Bhutan", "Yes, I am an Indian citizen",
                                                              "Yes, I have an OCI card", "No, I would need a visa"]) == "Yes, I am an Indian citizen"
    assert ask(q, ["Yes, on a student visa", "Yes, on a work visa", "No"]) is None


# --- agreeing ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", [
    "I acknowledge that I am bound by a non-compete agreement with my previous employer",
    "I acknowledge I have a relative or family member working at Globex",
    "I agree that my spouse works for a customer of Globex",
    "I agree to a notice period of 90 days",
    "Do you accept the terms of a 2 year service bond?",
    "Do you understand and have you ever violated our policy?"])
def test_a_fact_about_the_applicant_is_not_agreed_to(q) -> None:
    assert ask(q) is None
    assert ask(q, (), kind="checkbox") is not True


@pytest.mark.parametrize("q", ["I confirm that I have 10 years of experience in COBOL", "I certify that I hold a pilot licence"])
def test_nor_ticked(q) -> None:
    assert ask(q, (), kind="checkbox") is not True


@pytest.mark.parametrize("q", ["I authorize Globex to send me marketing emails", "I agree to receive job alerts by SMS"])
def test_marketing_is_refused_even_when_an_answer_is_required(q) -> None:
    assert ask(q) == "No"
    assert ask(q, (), kind="checkbox", required=False) is not True


@pytest.mark.parametrize("q", [
    "I acknowledge that I have read the privacy notice",
    "I agree to the privacy policy, which covers marketing",
    "I consent to the transfer of my personal data outside my country",
    "I certify that the information in this application is true and accurate",
    "I confirm that I have provided accurate information",
    "I certify that my answers are true and complete to the best of my knowledge",
    "I understand that I will be contacted by email about my application",
    "I understand that I am required to give accurate information",
    "I accept the terms and conditions",
    "I acknowledge my right to refrain from disclosing confidential information during the interview",
    "I agree that Globex may keep my candidate profile in its candidate pool"])
def test_required_compliance_is_still_agreed_to(q) -> None:
    assert ask(q, (), kind="checkbox") is True
    assert ask(q, ["I acknowledge"]) == "I acknowledge"
    if q.startswith(("I agree", "I consent", "I accept", "I acknowledge")):
        assert ask(q) == "Yes"


def test_a_bare_i_agree_takes_its_meaning_from_the_words_around_it() -> None:
    assert ask("I agree", (), kind="checkbox", context="Globex handles your personal data as its privacy notice says.") is True
    assert ask("I acknowledge", (), kind="checkbox", context="I confirm that I have a relative working at Globex.") is not True


# --- employed by a named company --------------------------------------------------------------------

def _worked() -> Facts:
    return Facts(values={**V, "_employers": [{"company": "Acme Analytics", "current": True},
                                             {"company": "Initech Software Private Limited", "current": False},
                                             {"company": "Umbrella Labs", "current": False}]}, answers=[])


@pytest.mark.parametrize("q, want", [
    ("Have you ever been employed by Initech or its subsidiaries?", "Yes"),
    ("Are you currently or have you ever been employed by Initech?", "Yes"),
    ("Have you previously been employed by Umbrella Labs?", "Yes"),
    ("Have you ever been employed by Acme Analytics?", "Yes"),
    ("Are you currently employed by Initech?", "No"),
    ("Are you currently employed by Acme Analytics?", None),
    ("Have you ever been employed by Hooli?", "No"),
    ("Have you ever been employed by Hooli or one of its affiliates? This does not include Hooli partners.", "No"),
    ("Have you ever been employed by Initech's competitors?", None),
    ("Have you ever been employed by Umbrella Foods?", None),       # perhaps the same, perhaps not
    ("Have you ever been employed by a competitor of Initech?", None)])
def test_every_employer_in_the_profile_counts(q, want) -> None:
    assert ask(q, facts=_worked()) == want


def test_a_past_employer_applied_to_again() -> None:
    for q in ("Have you ever been employed by Initech?", "Have you ever worked for us?", "Have you previously worked at Initech?"):
        assert ask(q, facts=_worked(), company="Initech") == "Yes"
        assert ask(q.replace("Initech", "Globex"), facts=_worked()) == "No"
    assert ask("Are you currently employed by Initech?", facts=_worked(), company="Initech") == "No"


def test_a_no_saved_for_another_company_does_not_hide_a_past_employer() -> None:
    f = _worked()
    f.answers = [{"key": None, "asks": ["Have you ever been employed by Hooli?"], "answer": "No", "asked": True, "trusted": True,
                  "options": list(YN), "company_name": "Hooli", "source": "learned:l1"}]
    assert ask("Have you ever been employed by Initech?", facts=f, company="Initech") == "Yes"


def test_employers_are_read_from_the_profile(tmp_path) -> None:
    (tmp_path / "p.json").write_text(json.dumps({"personal": {"name": "Test Person"}, "work_experience": [
        {"company": "Acme Analytics", "start_date": "2025-06", "end_date": "present"},
        {"company": "Umbrella Labs", "employment_type": "freelance"},
        {"company": "Independent (retail client)", "employment_type": "freelance", "start_date": "2024-01", "end_date": "2024-05"}]}))
    v = load_facts(tmp_path / "p.json", tmp_path / "none.yaml", tmp_path / "none2.yaml").values
    assert v["_employers"] == [{"company": "Acme Analytics", "current": True}, {"company": "Umbrella Labs", "current": False}]


# --- questions about the job's own country ----------------------------------------------------------

AUTH = "Are you authorized for employment in the country where this position is based?"
CITIZEN = "Are you a Citizen of the country you are applying to?"
RESIDENT = "Are you a resident of the country you are applying to?"
OTHER = "Do you have legal rights to be in the country this job is located in?"      # no rule knows it


def _saved(tmp_path, q, answer="Yes", by="llm") -> Facts:
    (tmp_path / "p.json").write_text(json.dumps({"personal": {"name": "Test Person", "location": "Pune, India"}}))
    (tmp_path / "a.yaml").write_text("answers:\n  citizenship: India\n")
    record_submission([{"question": q, "value": answer, "options": list(YN), "type": "radio", "source": "", "filled": None,
                        "asked": True, "by": by, "company_only": False}], "https://initech.wd1.myworkdayjobs.com/x",
                      job={"company": "Initech"}, path=tmp_path / "ats_learned.yaml", answers_path=tmp_path / "a.yaml")
    return load_facts(tmp_path / "p.json", tmp_path / "a.yaml", tmp_path / "ats_learned.yaml")


@pytest.mark.parametrize("q", [AUTH, CITIZEN, RESIDENT])
def test_the_jobs_country_beats_the_bots_saved_yes(tmp_path, q) -> None:
    f = lambda: _saved(tmp_path, q)
    assert ask(q, loc=US, facts=f()) == "No"
    assert ask(q, loc=HOME, facts=f()) == ask(q, loc="Bengaluru", facts=f()) == "Yes"


@pytest.mark.parametrize("q", [AUTH, CITIZEN, RESIDENT])
def test_and_the_bots_saved_no_at_home(tmp_path, q) -> None:
    assert ask(q, loc=HOME, facts=_saved(tmp_path, q, "No")) == "Yes"


def test_a_country_not_known_does_not_reuse_the_bots_answer(tmp_path) -> None:
    for q in (CITIZEN, RESIDENT, OTHER):
        assert ask(q, loc="", facts=_saved(tmp_path, q)) is None
    d = match_form([{"ref": "r", "label": AUTH, "type": "radio", "options": list(YN), "required": True}], _saved(tmp_path, AUTH),
                   {"company": "Globex"}, auto=True)[0]
    assert str(d["source"]).startswith("fact:")


def test_a_question_no_rule_knows_uses_it_at_home_only(tmp_path) -> None:
    assert (ask(OTHER, loc=HOME, facts=_saved(tmp_path, OTHER)), ask(OTHER, loc=US, facts=_saved(tmp_path, OTHER))) == ("Yes", None)


@pytest.mark.parametrize("q", [AUTH, CITIZEN, RESIDENT, OTHER])
@pytest.mark.parametrize("loc", [HOME, US, ""])
def test_the_operators_own_answer_still_wins(tmp_path, q, loc) -> None:
    for mine in YN:
        assert ask(q, loc=loc, facts=_saved(tmp_path, q, mine, by=None)) == mine


def test_correcting_the_bots_answer_makes_it_the_operators(tmp_path) -> None:
    _saved(tmp_path, CITIZEN, "Yes", by="llm")
    assert ask(CITIZEN, loc=US, facts=_saved(tmp_path, CITIZEN, "Yes", by=None)) == "Yes"
    # what the bot says later never takes the place of what the operator said (2026-12-31)
    assert ask(CITIZEN, loc=US, facts=_saved(tmp_path, CITIZEN, "Yes", by="llm")) == "Yes"


def test_other_saved_bot_answers_are_used_as_before(tmp_path) -> None:
    q = "This role is based in the location shown in the advert. Can you work this way?"
    assert ask(q, loc=US, facts=_saved(tmp_path, q)) == "Yes"
    q = "Are you a citizen of a country other than the one you are applying to?"
    assert ask(q, loc=HOME, facts=_saved(tmp_path, q, "No")) == "No"
