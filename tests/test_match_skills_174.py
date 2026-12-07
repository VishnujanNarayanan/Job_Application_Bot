"""#174: the match message says why a job matched: matched, on the resume, gaps."""

from __future__ import annotations

from types import SimpleNamespace

from src.notifications import SKILLS_SHOWN, skill_lines
from src.tailor import compute_gap_skills, resume_skills, split_required_skills


def test_matched_and_gaps_are_one_split_of_the_required_skills():
    required = ["Python", "Kafka", "Scala, Terraform"]
    pool = ["Python", "Apache Kafka"]
    bullets = ("built the pipeline in python with kafka",)
    matched, gaps = split_required_skills(required, pool, bullets)
    assert "Python" in matched and "Kafka" in matched
    assert "Scala" in gaps and "Terraform" in gaps
    assert not set(matched) & set(gaps)
    assert compute_gap_skills(required, pool, bullets) == gaps


def test_resume_skills_are_the_covered_checklist_keywords_in_order():
    sel = SimpleNamespace(
        jd_keywords=["Python", "Kafka", "Airflow", "Docker"],
        entries=[SimpleNamespace(covered=["Docker", "python"]), SimpleNamespace(covered=["Kafka"])])
    assert resume_skills(sel) == ["Python", "Kafka", "Docker"]


def test_skill_lines_show_the_count_and_all_three_lists():
    lines = skill_lines(["Python", "SQL"], ["Python"], ["Scala"])
    assert lines == ["", "Matched skills (2/3): Python, SQL", "On the resume: Python", "Gap skills: Scala"]


def test_skill_lines_cap_long_lists_and_leave_out_empty_ones():
    many = [f"S{i}" for i in range(SKILLS_SHOWN + 3)]
    lines = skill_lines(many, [], [])
    assert lines[1].startswith(f"Matched skills ({len(many)}/{len(many)}): S0, ")
    assert lines[1].endswith(", +3 more")
    assert len(lines) == 2
    assert skill_lines([], [], []) == []
