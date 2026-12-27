"""New résumé style for target jobs, the older one for the others (#435, src/resume_style.py)."""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from src import resume_style
from src.endpoint import cache
from src.llm.schemas import StoredSelection

WEB = "Build web applications with React, TypeScript, Angular, Java, Spring Boot, HTML, CSS and JavaScript. " * 5


@pytest.mark.parametrize("role, here, style", [
    ("Data Engineer", True, "new"), ("Full Stack Engineer", True, "older"),
    ("Full Stack Engineer", False, "new"),   # its files are missing on this machine: never no résumé at all
])
def test_the_job_decides_the_style(monkeypatch, role, here, style):
    monkeypatch.setattr(resume_style, "available", lambda: here)
    assert resume_style.style_for(role, WEB) == style


def test_a_selection_made_before_the_styles_is_the_new_one():
    kept = {"version": 2, "job_id": "j", "entries": [], "template_version": "x", "built_at": "2026-12-26"}
    assert StoredSelection.model_validate(kept).style == "new"


class Session:
    def __init__(self, style):
        self.row = SimpleNamespace(selection_json={"style": style}, resume_skills=["React"])
        self.commits = 0

    def get(self, _model, _id): return self.row
    def commit(self): self.commits += 1
    def refresh(self, _row): pass


def test_an_older_style_resume_comes_from_its_own_process(monkeypatch):
    asked = []
    monkeypatch.setattr(cache, "render_older", lambda *a, **k: asked.append((a, k)) or b"%PDF older")
    s = Session("older")
    assert cache.get_or_build("j", "pdf", s, use_cache=False) == (b"%PDF older", "application/pdf")
    assert asked == [(("j", "pdf"), {"use_cache": False})] and s.commits == 1   # the other process reads the row
    monkeypatch.setattr(cache, "delivery", lambda: "telegram")
    assert cache.for_notification("j", s) == {"resume_pdf": b"%PDF older", "resume_skills": ["React"]}


def test_that_process_reads_the_older_settings():
    code = ("from src.config import settings as s; from src.resume_style import profile_json; "
            "print(s.endpoint.template_path, s.selection.max_entries, s.selection.summary.enabled, "
            "s.endpoint.render.layout, s.endpoint.render.section_heading, profile_json().name)")
    said = subprocess.run([sys.executable, "-c", code], cwd=resume_style.ROOT, capture_output=True, text=True, check=True,
                          env={**os.environ, "JOBBOT_RESUME_STYLE": "older"}).stdout.split("\n")[0]
    assert said == "resumes/templates/headless_v1.docx 4 False single Work & Projects master_profile_older.json"


def test_a_build_that_fails_says_why(monkeypatch):
    monkeypatch.setattr(resume_style.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stderr="no such row"))
    with pytest.raises(RuntimeError, match="no such row"):
        resume_style.render("j", "pdf")
