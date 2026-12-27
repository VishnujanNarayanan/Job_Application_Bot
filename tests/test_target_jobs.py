"""Which jobs the Easy Apply bot is after (#434, src/target_jobs.py)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.autoapply import run
from src.config import settings
from src.target_jobs import kind, near

DATA = "You will build data pipelines with Apache Spark, Airflow, Snowflake, dbt and Kafka. " * 5
WEB = ("Build web applications with React, TypeScript, Angular, Java, Spring Boot, Hibernate, MySQL, Redis, "
       "GraphQL, HTML, CSS and JavaScript. Knowledge of AWS and Docker is a plus. ") * 3
PY = "Build services in Python with Django, FastAPI, PostgreSQL, Redis and REST APIs. " * 5
PHP = "Build services in PHP with Laravel, MySQL, Redis, jQuery, HTML and CSS. " * 5


@pytest.mark.parametrize("title,advert,expected", [
    ("Senior Data Engineer", "", "data"),
    ("Senior Data Eng..", WEB, "data"),
    ("Analytics Engineer", WEB, "data"),
    ("Associate Vice President - Senior Lead Data Engineer", DATA, "data"),
    ("Software Engineer", DATA, "data"),            # the advert is data work
    ("Full Stack Engineer", WEB, None),
    ("Product Engineer II", WEB, None),
    ("Technical Presales Manager", DATA, None),     # sells it, does not build it
    ("Backend Developer", PY, "python"),
    ("Backend Developer", PHP, None),
    ("Python Developer", PY, "python"),
    ("DevOps Engineer", "Kubernetes, Terraform, Docker, Jenkins, Ansible and AWS. " * 8, "devops"),
    ("Analytics Cloud Developer", WEB.replace("AWS and Docker", "SAP"), None),   # "cloud" is a product's name
    ("AI Platform Engineer", "Python, LLM, LangChain, RAG, PyTorch, TensorFlow, React, Java, C++, Go. " * 8, "ai"),
    ("AI Operations Executive", "Handle ERP entries, invoices and Excel reports for the office team. " * 8, None),
])
def test_the_kind_of_job(title, advert, expected) -> None:
    assert kind(title, advert, settings.target_jobs) == expected


PARTLY = ("Build API integrations, webhooks and data pipelines. Strong JavaScript, TypeScript and Node.js, REST APIs, "
          "JSON, SQL, PostgreSQL, BigQuery, Python, HTML, CSS, Git, React and Next.js. Good to have: HubSpot, Braze, Salesforce, Docker, Jest, dbt, Google Cloud. ") * 2


@pytest.mark.parametrize("title,advert,close", [
    ("Full Stack Engineer", WEB, True), ("Sr. Fullstack .NET Developer", PHP, True),   # fine too (operator, 2026-12-27)
    ("Forward Deployed Engineer", PARTLY, True),      # just short of the data share
    ("Web Engineer", WEB, False),
    ("Technical Presales Manager", DATA, False),
    ("ERP Executive", "Handle ERP entries, invoices and Excel reports for the office team. " * 8, False),
])
def test_close_enough_to_apply_to_with_the_older_resume(title, advert, close) -> None:
    assert kind(title, advert, settings.target_jobs) is None
    assert near(title, advert, settings.target_jobs) is close


def test_the_others_are_recorded_once_and_the_match_says_why(monkeypatch, tmp_path) -> None:
    import contextlib

    told, adverts = [], {"a": DATA, "b": WEB}
    monkeypatch.setattr(run, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(run, "tell", lambda *a, **kw: told.append(a))

    class Rows:
        def execute(self, q):
            return self

        def tuples(self):
            return self

        def all(self):
            return list(adverts.items())
    monkeypatch.setattr("src.state.db.session_scope", lambda: contextlib.nullcontext(Rows()))
    jobs = [{"job_id": "a", "role": "Engineer"}, {"job_id": "b", "role": "Web Engineer"}]
    state: dict = {"tried": {}}
    assert [(j["job_id"], j["kind"]) for j in run.only_targets(jobs, state)] == [("a", "data")]
    assert state["tried"]["b"]["status"] == "not_target" and told[0][0] == "b" and told[0][2] is None
    assert run.load_state()["tried"].keys() == {"b"}
    state = {"tried": {}}
    assert len(run.only_targets(jobs, state, dry=True)) == 1 and not state["tried"] and len(told) == 1


@pytest.mark.parametrize("hour,due,mode", [(12, False, "fresh"), (18, False, "backlog"), (18, True, "fresh")])
def test_older_postings_only_in_the_evening_between_new_searches(monkeypatch, tmp_path, hour, due, mode) -> None:
    from src.autoapply import edge

    monkeypatch.setattr(run, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(run, "now_local", lambda: datetime(2026, 12, 7, hour, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
    monkeypatch.setattr(run.rhythm, "allowed", lambda plan, at: (True, ""))
    monkeypatch.setattr(run.rhythm, "fresh_due", lambda *a: due)
    asked = []
    monkeypatch.setattr(run.rhythm, "next_fresh_at", lambda *a: asked.append("older"))

    def stop():
        raise SystemExit
    monkeypatch.setattr(edge, "attached", stop)
    with pytest.raises(SystemExit):
        run.run_once()
    assert (asked == ["older"]) == (mode == "backlog")


def test_older_postings_are_searched_within_their_limit() -> None:
    from src.autoapply import discover

    asked = []

    class Page:
        def goto(self, url, **kw):
            asked.append(url)
            return type("R", (), {"status": 200, "url": url})()

        def content(self):
            return ""
    discover.discover_unseen(Page(), "data engineer", "India", skip=set(), seconds=3 * 86400)
    assert "f_TPR=r259200" in asked[0]
