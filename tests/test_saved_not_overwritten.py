"""A pick from one form's list is never written over an answer saved for another box, nor the AI's over the operator's (#443)."""
import yaml

from src.autofill.learn import record_submission

URL = "https://boards.greenhouse.io/acme/jobs/1"
Q = "What is your notice period?"


def saved(tmp_path, first, *then):
    path, none = tmp_path / "learned.yaml", tmp_path / "answers.yaml"
    none.write_text("{}")
    for f in (first, *then):
        record_submission([{"type": "text", "source": "", "filled": None, "asked": True, "options": [], **f}], URL, path=path, answers_path=none)
    rows = yaml.safe_load(path.read_text())
    return rows if isinstance(rows, list) else next(v for v in rows.values() if isinstance(v, list))


OWN = {"question": Q, "value": "15 days"}
LIST = {"options": ["<30 Days", "30 to 60 days", "More"], "type": "select"}


def test_the_ais_pick_from_a_list_leaves_the_operators_answer(tmp_path):
    rows = saved(tmp_path, OWN, {"question": "What is your Notice Period?", "value": "<30 Days", "by": "llm", **LIST})
    assert [r["answer"] for r in rows if not r.get("by")] == ["15 days"]
    assert [(r["answer"], r["options"]) for r in rows if r.get("by") == "llm"] == [("<30 Days", LIST["options"])]


def test_the_ai_never_replaces_what_the_operator_said(tmp_path):
    rows = saved(tmp_path, OWN, {"question": Q, "value": "30 days", "by": "llm"})
    assert "15 days" in [r["answer"] for r in rows if not r.get("by")]


def test_each_list_keeps_its_own_pick(tmp_path):
    other = {"options": ["Immediate", "15 Days", "1 Month"], "type": "select"}
    rows = saved(tmp_path, {"question": Q, "value": "<30 Days", "by": "llm", **LIST}, {"question": Q, "value": "15 Days", "by": "llm", **other})
    assert {r["answer"]: r["options"] for r in rows} == {"<30 Days": LIST["options"], "15 Days": other["options"]}


def test_the_operators_correction_still_counts(tmp_path):
    rows = saved(tmp_path, {"question": "Do you own a car?", "value": "Yes", "by": "llm"}, {"question": "Do you own a car?", "value": "No", "options": ["Yes", "No"], "type": "radio"})
    assert [r["answer"] for r in rows] == ["No"] and not rows[0].get("by")
    rows = saved(tmp_path, {"question": "Shift?", "value": "Day", "by": "llm", "options": ["Day", "Night"]}, {"question": "Shift?", "value": "Night", "options": ["Day", "Night"]})
    assert [r["answer"] for r in rows if r["ask"] == "Shift?"] == ["Night"]
