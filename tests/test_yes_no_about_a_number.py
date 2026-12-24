"""A Yes / No question that mentions the mobile number (Concentrix's Workday, 2026-12-24)."""
from src.autofill.facts import Facts
from src.autofill.matcher import match_form

LINKED = {"key": "linked", "asks": ["aadhaar linked"], "answer": "Yes", "source": "answers:linked", "trusted": True}


def _ask(label: str, options=(), kind: str = "combobox"):
    f = {"ref": "r", "label": label, "context": label, "type": kind, "options": list(options), "required": True}
    return match_form([f], Facts(values={"phone": "9000000000"}, answers=[dict(LINKED)]), {"company": "CNX"}, site="workday/cnx", auto=True)[0]


def test_the_saved_answer_is_given() -> None:
    assert _ask("Is your Aadhaar linked with your mobile number?", ["Yes", "No"]).get("value") == "Yes"


def test_the_box_for_the_number_still_gets_it() -> None:
    assert "9000000000" in str(_ask("Mobile number", kind="text").get("value"))
