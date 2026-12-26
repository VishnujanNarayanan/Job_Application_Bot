"""Micron on Workday, 2026-12-26: a bond question that names the school got the university's name."""
from datetime import date

from src.autofill.facts import load_facts
from src.autofill.matcher import _key_for, match_form

MICRON = "Are you bonded by your current company/school? If yes, pls state the bond value."


def test_a_bond_question_is_not_the_school():
    assert _key_for({"label": MICRON, "type": "text", "options": []}, {}) is None
    assert _key_for({"label": "What is the name of your school?", "type": "text", "options": []}, {}) == "university"


def test_the_saved_answer_about_bonds_is_used(tmp_path):
    bank = tmp_path / "answers.yaml"
    bank.write_text('answers:\n  bond:\n    asks: ["bonded by your"]\n    answer: "No"\n')
    f = {"ref": "q", "label": MICRON, "type": "text", "options": [], "required": True}
    got = match_form([f], load_facts(answers_path=bank), {"company": "Micron"}, site="workday/micron",
                     today=date(2026, 12, 26), auto=True)[0]
    assert (got["action"], got["value"]) == ("fill", "No")
