"""SmartRecruiters' single-choice lists when the page is read a second time (Sutherland, 2026-12-26): an
answer in its box stays, and a pick that fails leaves no other option behind."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as ats  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

# As the live list: a click on the chosen option takes it off, ArrowDown + Enter takes the first one listed.
PAGE = """<!doctype html><html><body>
<spl-autocomplete id="question_1" aria-label="Select Education" required></spl-autocomplete>
<spl-autocomplete id="question_2" aria-label="Select Salary"></spl-autocomplete><div id="list"></div>
<script>
const STUCK = %s, OPTIONS = {question_1: ['Higher Degree', "Bachelor's Degree"], question_2: ['0 to 2', '2 to 4']};
customElements.define('spl-dropdown-item', class extends HTMLElement {});
customElements.define('spl-autocomplete', class extends HTMLElement { connectedCallback() {
  const root = this.attachShadow({mode: 'open'}); root.innerHTML = '<input>';
  const box = root.querySelector('input'), list = document.getElementById('list'), all = OPTIONS[this.id];
  let chosen = '';
  const take = (o) => { chosen = o === chosen ? '' : o; box.value = chosen; list.innerHTML = ''; };
  box.addEventListener('click', () => { list.innerHTML = ''; for (const o of all) {
    const i = document.createElement('spl-dropdown-item'); i.textContent = o; i.style.display = 'block';
    i.onclick = () => { if (!STUCK) take(o); }; list.append(i); } });
  box.addEventListener('keydown', e => { if (e.key === 'Enter') { chosen = ''; take(all[0]); } });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') list.innerHTML = ''; });
} });
</script></body></html>"""


@pytest.fixture
def form(browser, monkeypatch):  # noqa: F811
    contexts, given = [], {"Education": "Bachelor's Degree", "Salary": "2 to 4"}
    monkeypatch.setattr(ats, "_sr_match", lambda page, job_id, found: {
        f["ref"]: {"action": "fill", "value": given[f["label"]]} for f in found})

    def show(stuck: str = "false"):
        contexts.append(browser.new_context())
        page = contexts[-1].new_page()
        page.set_content(PAGE % stuck)
        return page, lambda: [page.locator(f"#question_{i} input").input_value() for i in (1, 2)]

    yield show
    for c in contexts:
        c.close()


def test_a_second_reading_keeps_every_answer(form) -> None:
    page, shown = form()
    for _ in range(2):
        assert ats.smartrecruiters_questions(page, "job-1") == []
        assert shown() == ["Bachelor's Degree", "2 to 4"]


def test_only_the_question_asked_about_is_filled(form) -> None:
    page, shown = form()
    assert ats.smartrecruiters_questions(page, "job-1", only=["Salary *"]) == []
    assert shown() == ["", "2 to 4"]


def test_a_failed_pick_leaves_no_other_option_and_is_reported(form) -> None:
    page, shown = form("true")
    asks = ats.smartrecruiters_questions(page, "job-1", only=["Education"])
    assert shown()[0] == "" and [(d["question"], d["optional"]) for d in asks] == [("Education", False)]


def test_a_bare_number_is_not_the_first_band_it_is_written_in() -> None:
    assert ats._sr_pick(["0 to 2", "2 to 4"], "2") is None
    assert ats._sr_pick(["1", "2"], "2") == 1
    assert ats._sr_pick(["15 days", "30 days"], "15 days") == 0
