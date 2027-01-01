"""The files a new user fills in: the examples load, a blank is never an answer, a filled one is."""
import re
from pathlib import Path

import pytest
import yaml

from src.autofill.facts import load_facts
from src.autofill.matcher import match_form
from src.cli import check

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "config" / "ats_answers.example.yaml"

FIELDS = [
    ("What is your notice period (in days)?", [], "notice_days", 30, "30"),
    ("Gender", ["Male", "Female", "Prefer not to say"], "gender", "Prefer not to say", "Prefer not to say"),
    ("Are you willing to work in shifts?", ["Yes", "No"], "shifts", "No", "No"),
    ("Willing to travel?", ["Yes", "No"], "travel", "Yes", "Yes"),
    ("10th percentage", [], "tenth", "81%", "81"),
    ("Do you have any active backlogs?", ["Yes", "No"], "backlogs", "No", "No"),
    ("Reason for job change", [], "why_new_job", "I want to build larger systems.", "I want to build larger systems."),
]


def _match(path, label, options):
    facts = load_facts(path.with_name("none.json"), path, path.with_name("learned.yaml"))
    field = {"ref": "1", "label": label, "type": "radio" if options else "text", "options": options, "required": True}
    return match_form([field], facts, {})[0]


def _example(tmp_path, **filled):
    data = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    for key, value in filled.items():
        entry = data["answers"][key]
        if isinstance(entry, dict):
            entry["answer"] = value
        else:
            data["answers"][key] = value
    path = tmp_path / "ats_answers.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


@pytest.mark.parametrize("label, options, key, value, want", FIELDS)
def test_a_filled_answer_is_used_and_a_blank_one_is_not(tmp_path, label, options, key, value, want):
    blank = _match(_example(tmp_path), label, options)
    assert blank["action"] == "unknown", blank
    got = _match(_example(tmp_path, **{key: value}), label, options)
    assert got["action"] in ("fill", "review") and str(got["value"]).startswith(want), got


def test_the_example_holds_no_answer_but_the_harmless_one():
    data = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert not any(data["salary"].values())
    given = {k for k, v in data["answers"].items() if (v.get("answer") if isinstance(v, dict) else v) is not None}
    assert given == {"how_heard"}


def test_the_check_counts_blank_answers_without_blocking(tmp_path, monkeypatch):
    import src.autofill.facts as F

    monkeypatch.setattr(F, "ANSWERS_PATH", _example(tmp_path))
    [(mark, text)] = check.check_answers()
    assert mark == check.NOTE and re.search(r"\d+ of \d+ answers are blank", text)
    monkeypatch.setattr(F, "ANSWERS_PATH", tmp_path / "absent.yaml")
    assert check.check_answers()[0][0] == check.NOTE


def test_placeholders_are_named_by_where_they_are():
    left = check._placeholders({"personal": {"name": "REPLACE_ME", "email": "a@b.c"}, "jobs": [{"company": "REPLACE_ME: x"}]})
    assert left == ["personal.name", "jobs[1].company"]
