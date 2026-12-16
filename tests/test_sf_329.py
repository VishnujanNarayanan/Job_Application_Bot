"""SuccessFactors (#329) answer rules found on HCLTech's application, 2026-12-16."""
from src.atsapply.apply import _country_of, _degree_level
from src.autofill.facts import Facts
from src.autofill.matcher import mask_company, match_form


def _facts(**values):
    return Facts(values={"citizenship": "India", **values}, answers=[{"key": "gender", "answer": "Male", "asks": ["gender"]}])


def _one(field, company="HCLTech", **values):
    return match_form([{"ref": "a", "required": True, **field}], _facts(**values), {"company": company}, auto=True)[0]


def test_degree_level_picks_graduation_not_eu_or_undergraduate():
    opts = ["Bachelor(EU)", "CICA", "Graduation", "Post Graduation", "Undergraduate"]
    assert opts[_degree_level(opts, "B.Tech")] == "Graduation"
    assert opts[_degree_level(opts, "Bachelor(EU)")] == "Graduation"
    assert _degree_level(opts, "M.Tech") is None


def test_nationality_from_a_country_list():
    countries = ["Niger", "Nigeria", "India", "Indonesia"]
    assert countries[_country_of(countries, "Indian")] == "India"
    assert countries[_country_of(countries, "Nigerian")] == "Nigeria"


def test_short_brand_is_the_company():
    assert mask_company("Have you worked with HCL in the past?", ["HCLTech"]) == "have you worked with company in the past"
    assert mask_company("Have you worked with us?", ["YouTube"]) == "have you worked with us"


def test_title_is_salutation_from_gender():
    d = _one({"label": "Title", "type": "select", "options": ["Dr.", "Mr.", "Mrs.", "Ms.", "Mx."]})
    assert (d["action"], d["value"]) == ("fill", "Mr.")


def test_nationality_fact():
    assert _one({"label": "Nationality", "type": "select", "options": ["Albania", "India"]})["value"] == "India"
    assert _one({"label": "Nationality", "type": "select", "options": ["Indian", "Indonesian"]})["value"] == "Indian"


def test_employee_id_follow_up_is_na():
    d = _one({"label": "If Yes, then provide your employee ID, else enter N/A", "type": "text", "options": []})
    assert (d["action"], d["value"]) == ("fill", "N/A")


def test_date_box_never_yes_and_visa_country_empty():
    assert _one({"label": "Start Date of Work Permit", "type": "date", "options": []}, )["action"] != "fill"
    assert _one({"label": "Country - Visa", "type": "select", "options": ["India", "Japan"]})["action"] != "fill"
