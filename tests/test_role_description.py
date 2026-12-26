"""A job's own box asks what was done there (Alcon's Workday, 2026-12-24)."""
import yaml

from src.autofill.facts import Facts, work_entries
from src.autofill.learn import record_submission
from src.autofill.matcher import match_form

PROFILE = {"work_experience": [{"actual_title": "Engineer", "company": "Acme", "start_date": "2025-06", "end_date": "present",
                                "role_blocks": [{"bullets": [{"id": "a", "text": "Built a **data** platform."},
                                                             {"id": "b", "text": "Ran it daily."}]}]}]}


def _ask(required: bool, **extra):
    f = {"ref": "r", "label": "Role Description", "context": "Role Description", "type": "textarea", "options": [],
         "group": "Work Experience 1", "required": required, **extra}
    return match_form([f], Facts(values={"_work": work_entries(PROFILE)}), {"company": "Alcon"}, site="workday/alcon", auto=True)[0]


def test_a_required_one_gets_the_jobs_own_bullets() -> None:
    d = _ask(True)
    assert (d["action"], d["value"]) == ("fill", "- Built a data platform.\n- Ran it daily.")


def test_an_optional_one_stays_empty() -> None:
    assert _ask(False)["action"] not in ("fill", "review")


def test_country_of_citizenship_as_a_question() -> None:
    f = {"ref": "r", "label": "In which country/region do you have citizenship?", "context": "", "type": "combobox",
         "options": ["Iceland", "India", "Indonesia"], "required": True}
    d = match_form([f], Facts(values={"citizenship": "India", "state": "Kerala"}), {"company": "Amazon"}, site="atoz.amazon.work", auto=True)[0]
    assert (d["action"], d["value"]) == ("fill", "India")


def test_an_answer_is_not_written_over_another_questions(tmp_path) -> None:
    learned, answers = tmp_path / "learned.yaml", tmp_path / "answers.yaml"
    other = "What aspect of the role description is of particular interest to you?"
    learned.write_text(yaml.safe_dump({"learned": [{"id": "l1", "ask": other, "type": "textarea", "answer": "The pipelines.",
                                                    "replaces": "unanswered:Role Description", "company": None}]}))
    answers.write_text(yaml.safe_dump({"unanswered": [{"ask": "Role Description", "answer": None}]}))
    record_submission([{"question": "Role Description", "value": "I ran pipelines.", "filled": None, "type": "textarea",
                        "options": [], "source": "", "asked": True}], "https://alcon.wd5.myworkdayjobs.com/x",
                      {"company": "Alcon"}, path=learned, answers_path=answers)
    rows = yaml.safe_load(learned.read_text())["learned"]
    assert next(r for r in rows if r["id"] == "l1")["answer"] == "The pipelines."
    assert [r["answer"] for r in rows if r["ask"] == "Role Description"] == ["I ran pipelines."]
