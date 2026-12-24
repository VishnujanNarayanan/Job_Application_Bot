"""Workday's required Skills box (Genpact, 2026-12-24)."""
import pytest
import structlog

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as A  # noqa: E402
from src.autoapply import drafts  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

PAGE = """<div data-automation-id=formField-skills><label for=s>Type to Add Skills*</label><div id=chips></div>
<input id=s data-uxi-widget-type=selectinput aria-required=%s></div><div id=list></div><script>
const ALL = ['Python', 'Python Scripting', 'Docker', 'Dockerfile', 'Terraform Cloud', 'Sparkling Wine'];
const s = document.getElementById('s'), list = document.getElementById('list');
const chip = (t) => { const c = document.createElement('div'); c.setAttribute('data-automation-id', 'selectedItem');
  c.innerHTML = '<p data-automation-id=promptOption>' + t + '</p><span data-automation-id=DELETE_charm></span>'; c.querySelector('span').style.cssText = 'display:inline-block;width:12px;height:12px'; c.querySelector('span').onclick = () => c.remove();
  document.getElementById('chips').append(c); list.innerHTML = ''; };
s.onkeydown = (e) => { if (e.key === 'Escape') { list.innerHTML = ''; return; } if (e.key !== 'Enter') return;
  const q = s.value.toLowerCase(); list.innerHTML = '';
  const hits = ALL.filter((t) => t.toLowerCase().includes(q));
  if (hits.length === 1) return setTimeout(() => chip(hits[0]), 200);   // Workday picks a lone match itself
  setTimeout(() => hits.forEach((t) => { const o = document.createElement('div'); o.setAttribute('data-automation-id', 'promptOption');
    o.textContent = t; o.onclick = () => chip(t); list.append(o); }), 200); };</script>"""


@pytest.fixture
def page(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(drafts, "proven_skills", lambda job_id, company="": ["Python", "Docker", "Spark", "Airflow"])
    p = browser.new_page()
    yield p
    p.close()


def test_only_the_very_skills_are_added(page) -> None:
    page.set_content(PAGE % "true")
    assert A.wd_skills(page, {"job_id": "j"}, structlog.get_logger()) == ["Python", "Docker"]
    chips = [t.strip() for t in page.locator("[data-automation-id=selectedItem]").all_inner_texts()]
    assert chips == ["Python", "Docker"]                      # not "Sparkling Wine", picked by the page itself
    assert A.wd_skills(page, {"job_id": "j"}, structlog.get_logger()) == []      # once


def test_an_optional_box_is_left(page) -> None:
    page.set_content(PAGE % "false")
    assert A.wd_skills(page, {"job_id": "j"}, structlog.get_logger()) == []


def test_same_skill() -> None:
    assert A._same_skill("Apache Spark", "Spark") and A._same_skill("python", "Python (Programming Language)")
    assert not A._same_skill("Sparkling Wine", "Spark") and not A._same_skill("Terraform Cloud", "Terraform")
    assert not A._same_skill("AWS", "Amazon") and not A._same_skill("AWS Lambda", "AWS")
