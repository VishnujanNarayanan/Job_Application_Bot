"""Wipro's SuccessFactors one-page form (2026-12-16): long lists drawn in part, picklists that take
their first suggestion on losing focus, a profile resume that looks like the tailored one."""
from datetime import date

from src.atsapply import apply as A
from src.autofill.facts import Facts
from src.autofill.matcher import match_form

COUNTRIES = ["No Selection", "Aaland Islands", "Afghanistan"] + [f"Country {i}" for i in range(97)]


def _facts():
    return Facts(values={"citizenship": "India", "country": "India", "phone_country_code": "+91"},
                 answers=[{"key": "gender", "answer": "Male", "asks": ["gender"]}])


def _one(field):
    return match_form([{"ref": "a", "required": True, **field}], _facts(), {"company": "Wipro"}, auto=True)[0]


def test_work_authorization_country_is_a_country_not_yes():
    d = _one({"label": "Work Authorization Country", "type": "combobox", "options": COUNTRIES})
    assert (d["action"], d["value"]) == ("fill", "India")


def test_phone_code_past_the_drawn_list_is_typed_as_the_site_writes_it():
    codes = ["No Selection"] + [f"A{chr(65 + i // 26)}{chr(65 + i % 26)} (+{i + 1})" for i in range(99)]
    d = _one({"label": "Country Code", "type": "combobox", "options": codes})
    assert d["value"] == "IND (+91)"


def test_education_type_is_college_or_university():
    d = _one({"label": "Education Type", "type": "combobox", "options": ["No Selection", "College", "ITI", "Polytechnic"]})
    assert (d["action"], d["value"]) == ("fill", "College")


def test_pick_is_the_exact_row_not_no_selection():
    assert A._sr_pick(["No Selection", "No", "Yes"], "No") == 1
    assert A._sr_pick(["British Indian Ocean Territory", "India"], "India") == 1


def test_resume_from_an_earlier_day_is_not_the_tailored_one():
    text = "Resume/CV Vishnujan_Narayanan_Resume.pdf (12/16/2026) Cover Letter"
    stem = "Vishnujan_Narayanan_Resume"
    assert A.stale_resume(text, stem, date(2026, 12, 17))
    assert not A.stale_resume(text, stem, date(2026, 12, 16))
    assert not A.stale_resume(text.replace("12/16", "16/12"), stem, date(2026, 12, 16))  # day first
    assert not A.stale_resume("Resume/CV Vishnujan_Narayanan_Resume.pdf uploaded", stem, date(2026, 12, 17))
    assert not A.stale_resume("no resume here", stem, date(2026, 12, 17))


def test_a_question_is_dropped_once_its_redrawn_box_was_filled():
    asks = {"Are you legally authorized?": {"question": "Are you legally authorized?", "answer": None},
            "Visa Status": {"question": "Visa Status", "answer": None},
            "Citizenship": {"question": "Citizenship", "answer": "Indian", "doubt": True}}
    boxes = [{"label": "Are you legally authorized? *", "value": "Yes"}, {"label": "Visa Status", "value": ""},
             {"label": "Citizenship", "value": "Indian"}]
    assert sorted(A._still_empty(asks, boxes)) == ["Citizenship", "Visa Status"]
