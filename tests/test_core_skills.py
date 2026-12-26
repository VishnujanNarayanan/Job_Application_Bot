"""#412: a career-site job goes on for the core skills its advert names, never for its title."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import yaml

from src import ats_pipeline as pipe
from src import core_skills
from src.state import registry
from tests.test_ats_pipeline import RULES, _p

ON = {**RULES, "min_core_skills": 2, "short_description_chars": 500,
      "focus_titles": [r"\bdata engineer\b"], "remote_any_job_type": True}
PAD = " We value curiosity and kindness in our team." * 15


@pytest.mark.parametrize("text,want", [
    ("You will run Airflow and Snowflake.", {"Airflow": "data", "Snowflake": "data"}),
    ("AWS Glue, Glue and glue jobs.", {"Glue": "data"}),                    # one skill, however spelt
    ("k8s on EKS", {"Kubernetes": "devops", "EKS": "cloud"}),
    ("React, TypeScript and Figma.", {}),
    ("Python and SQL.", {"Python": "general", "SQL": "general"}),
])
def test_named(text, want):
    assert core_skills.named("Engineer", text) == want


def test_general_skills_count_only_when_asked():
    assert core_skills.named("Engineer", "Python and SQL.", general=False) == {}


def test_every_listed_skill_is_one_the_registry_knows_by_that_name():
    raw = yaml.safe_load(core_skills.PATH.read_text(encoding="utf-8"))
    reg = registry.load()
    for skill in (s for skills in raw.values() for s in skills):
        assert [m.casefold() for m in reg.skills(skill)] == [skill.casefold()], skill


def test_reading_only_the_names_that_matter_gives_the_same_answer(monkeypatch):
    texts = ["Azure Data Factory, Spark SQL, Data Lake Storage and Azure DevOps pipelines on Microsoft Azure.",
             "Apache Kafka, Kafka Streams; CI/CD with GitLab CI, Helm charts, AWS Lambda, Terraform Cloud.",
             "Linux kernel drivers, Embedded Linux, shell scripting, cloud-native monitoring with Grafana Loki."]
    few = [core_skills.named("Engineer", t) for t in texts]
    every = tuple((t, t.casefold()) for t in registry.reader_terms())
    monkeypatch.setattr(core_skills, "_terms", lambda: every)
    assert [core_skills.named("Engineer", t) for t in texts] == few and all(few)


@pytest.mark.parametrize("title", ["Subject Matter Expert", "Senior Project Manager", "VP Engineering", "Account Executive"])
def test_a_title_never_drops_a_job_when_on(title):
    assert pipe.classify(_p(title=title), ON) is None
    assert pipe.classify(_p(title=title), {**ON, "min_core_skills": 0}) is not None


@pytest.mark.parametrize("kw,reason", [
    (dict(etype="Contract"), "type:contract"),
    (dict(etype="Contract", location="Remote", remote=True), None),
    (dict(etype="Part-time", location="Remote, India", remote=True), None),
    (dict(title="Data Engineering Intern"), "title"),
    (dict(title="Data Engineering Intern", location="India (Remote)"), None),
    (dict(title="Data Engineering Intern", location="Bengaluru, India (Hybrid Remote)"), "title"),
    (dict(etype="Contract", location="Remote - US", remote=True), "place:remote_locked"),
])
def test_contract_part_time_and_internships_only_when_remote(kw, reason):
    assert pipe.classify(_p(**kw), ON) == reason


def test_the_parsed_job_type_follows_the_same_rule():
    def wanted(loc, on=True):
        return pipe.job_type_wanted(SimpleNamespace(location=loc), "fulltime", remote_any=on)
    assert wanted("India (Remote)") is None
    assert wanted("Pune, India") == wanted("India (Remote)", on=False) == "fulltime"


@pytest.mark.parametrize("title,desc,reason", [
    ("Subject Matter Expert", "Airflow and Snowflake." + PAD, None),
    ("Subject Matter Expert", "Airflow." + PAD, "relevance:core=1"),
    ("Data Engineer", "Excel." + PAD, "relevance:core=0"),
    ("Subject Matter Expert", "Join us.", None),                    # too short to name its skills
])
def test_decide(title, desc, reason):
    assert pipe.decide(_p(title=title, desc=desc), ON) == reason


def test_likely_titles_are_read_first_and_none_is_left_out():
    now = datetime(2026, 12, 26, tzinfo=timezone.utc)
    items = []
    for title, hours in [("Account Executive", 1), ("Technical Lead", 5), ("Data Engineer", 9), ("Data Engineer", 2)]:
        p = _p(title=title)
        p.posted_at = now - timedelta(hours=hours)
        items.append((p, None))
    got = [(p.title, p.posted_at.hour) for p, _ in pipe.likely_first(items, ON)]
    assert got == [("Data Engineer", 22), ("Data Engineer", 15), ("Technical Lead", 19), ("Account Executive", 23)]


def test_the_shipped_settings_are_the_operators_choice():
    """Two core skills, Python and SQL not counted; remote contract, part-time and intern jobs stay (2026-12-26)."""
    from src.config import settings

    rules = pipe.rules_from(settings)
    assert (rules["min_core_skills"], rules["core_general"], rules["remote_any_job_type"]) == (2, False, True)
