"""One program at a time in a Job Bot Edge, and nothing read or sent on another job's page (#473)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.autoapply import edge, linkedin

ROOT = Path(__file__).resolve().parents[1]
MINE = "https://www.linkedin.com/jobs/view/4400000001/"
OTHER = "https://www.linkedin.com/jobs/view/4400000002/"

HOLD = """
import sys, tempfile
tempfile.tempdir = sys.argv[1]
from src.autoapply import edge
edge._relay_port = lambda: int(sys.argv[2])
with edge._only_driver():
    print("held", flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def holder(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(tmp_path), "9224"], cwd=ROOT, text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert p.stdout.readline().strip() == "held"
    yield p
    p.kill()
    p.wait()


def test_a_second_program_is_kept_off_the_same_edge(holder, monkeypatch) -> None:
    monkeypatch.setattr(edge, "_relay_port", lambda: 9224)
    with pytest.raises(RuntimeError, match=f"process {holder.pid}"):
        with edge._only_driver(wait_s=0.1):
            pass
    monkeypatch.setattr(edge, "_relay_port", lambda: 9225)  # another bot's own Edge is free
    with edge._only_driver(wait_s=0.1):
        pass


def test_a_program_that_died_leaves_the_edge_free(holder, monkeypatch) -> None:
    monkeypatch.setattr(edge, "_relay_port", lambda: 9224)
    holder.kill()
    holder.wait()
    with edge._only_driver(wait_s=5):
        pass


def test_attaching_takes_the_lock_before_touching_edge(holder, monkeypatch) -> None:
    monkeypatch.setattr(edge, "_relay_port", lambda: 9224)
    monkeypatch.setattr(edge, "ensure_edge", lambda *a, **k: pytest.fail("touched an Edge in use"))
    only = edge._only_driver
    monkeypatch.setattr(edge, "_only_driver", lambda: only(wait_s=0.1))
    with pytest.raises(RuntimeError, match="another program"):
        with edge.attached():
            pass


class Page:
    def __init__(self, url: str) -> None:
        self.url = url

    def goto(self, url: str, **_) -> None:
        pass  # the tab is sent elsewhere by the other program

    def evaluate(self, *_):
        return "Posted 2 hours ago"


@pytest.mark.parametrize("url,other", [
    (MINE, ""), (MINE + "apply/?companyName=Acme", ""), ("https://www.linkedin.com/feed/", ""),
    (OTHER, "4400000002"), ("https://www.linkedin.com/jobs/view/data-engineer-at-acme-4400000002", "4400000002"),
    ("https://in.linkedin.com/jobs/view/data-engineer-at-acme-4400000001?trk=x", ""),
])
def test_which_job_the_tab_is_on(url, other) -> None:
    assert linkedin.other_job(Page(url), MINE) == other


@pytest.mark.parametrize("state", ["external", "unknown", "applied", "closed", "easy"])
def test_another_jobs_page_decides_nothing(monkeypatch, state) -> None:
    monkeypatch.setattr(linkedin, "_pause", lambda *a: None)
    monkeypatch.setattr(linkedin, "limit_reached", lambda p: False)
    monkeypatch.setattr(linkedin, "page_state", lambda p: state)
    monkeypatch.setattr(linkedin, "_easy_button", lambda p: pytest.fail("looked for a button on another job"))
    out = linkedin._easy_apply(Page(OTHER), "linkedin-li-4400000001", MINE, dry_run=False, log=None)
    assert (out.status, "another job" in out.detail) == ("error", True)


def test_submit_is_never_pressed_once_the_tab_is_elsewhere(monkeypatch) -> None:
    """The tab leaves while the Review page is being recorded, just before Submit."""
    page = Page(MINE)
    button = type("B", (), {"click": lambda self, **k: None})()
    submit = type("B", (), {"click": lambda self, **k: pytest.fail("pressed Submit on another job")})()
    modal = type("M", (), {"query_selector": lambda self, s: True})()
    for name, fake in {
        "_pause": lambda *a: None, "limit_reached": lambda p: False, "page_state": lambda p: "easy",
        "on_job": lambda *a: None, "_easy_button": lambda p: button, "_through_interstitials": lambda p: None,
        "_modal": lambda p: modal, "_primary": lambda m: (submit, "Submit application"), "_inject": lambda *a: None,
        "capture_step": lambda *a: None, "_resume_step": lambda m: True, "upload_tailored": lambda *a: True,
        "_problems": lambda m: [],
    }.items():
        monkeypatch.setattr(linkedin, name, fake)
    page.evaluate = lambda js, *a: [] if "Fallbacks" in js else "Posted 2 hours ago"

    def review(p, job_id):
        p.url = OTHER
        return [], ""

    monkeypatch.setattr(linkedin, "record_review", review)
    out = linkedin._easy_apply(page, "linkedin-li-4400000001", MINE, dry_run=False, log=None)
    assert (out.status, "another job" in out.detail) == ("error", True)
