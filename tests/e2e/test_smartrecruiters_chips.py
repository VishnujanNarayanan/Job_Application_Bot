"""SmartRecruiters' multi-selects (src/atsapply/apply.py): each pick is a chip, and the list is a set of
switches: a click on a chosen option takes it off. The chips are built as the live pages build them."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from src.atsapply import apply as ats  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

# CHIP "label": Sutherland's (2026-12-26), the words in the label and the shadow root, none of its own.
# CHIP "text": LinkedIn's (2026-12-23), the words in the chip's own text, then "Remove".
PAGE = """<!doctype html><html><body><spl-multiselect-autocomplete id="question_1"></spl-multiselect-autocomplete><div id="list"></div>
<script>
const OPTIONS = ['Linux & Unix', 'Java', 'JavaScript', 'Amazon'], CHIP = '%s', chosen = %s;
customElements.define('spl-dropdown-item', class extends HTMLElement {});
customElements.define('spl-tag', class extends HTMLElement { connectedCallback() { if (CHIP === 'label')
  this.attachShadow({mode: 'open'}).innerHTML = '<div role="option"><slot></slot><div class="c-spl-tag-label">' +
    this.getAttribute('label').replace('&', '&amp;') + '</div><span>Remove</span><button>\\u2715</button></div>'; } });
customElements.define('spl-tags-list', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'open'}); } });
customElements.define('spl-multiselect-autocomplete', class extends HTMLElement { connectedCallback() {
  const root = this.attachShadow({mode: 'open'}); root.innerHTML = '<spl-tags-list></spl-tags-list><input>';
  const tags = root.querySelector('spl-tags-list').shadowRoot, list = document.getElementById('list');
  const draw = () => { tags.innerHTML = ''; for (const o of chosen) { const t = document.createElement('spl-tag');
    if (CHIP === 'label') t.setAttribute('label', o); else t.textContent = o + ' Remove ' + o; tags.append(t); } };
  root.querySelector('input').addEventListener('click', () => { list.innerHTML = ''; for (const o of OPTIONS) {
    const i = document.createElement('spl-dropdown-item'); i.textContent = o; i.style.display = 'block';
    i.onclick = () => { const at = chosen.indexOf(o); at < 0 ? chosen.push(o) : chosen.splice(at, 1); draw(); list.innerHTML = ''; };
    list.append(i); } });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') list.innerHTML = ''; });
  draw(); } });
</script></body></html>"""


@pytest.fixture
def form(browser):  # noqa: F811
    contexts = []

    def show(chip: str, chosen: str = "[]"):
        contexts.append(browser.new_context())
        page = contexts[-1].new_page()
        page.set_content(PAGE % (chip, chosen))
        return page, page.locator("spl-multiselect-autocomplete")

    yield show
    for c in contexts:
        c.close()


@pytest.mark.parametrize("chip", ["label", "text"])
def test_each_pick_is_seen_as_a_chip(form, chip) -> None:
    page, host = form(chip)
    assert ats._sr_multi(page, host, ["Linux & Unix", "Amazon"])
    assert ats._sr_tags(host) == ["Linux & Unix", "Amazon"]


@pytest.mark.parametrize("chip", ["label", "text"])
def test_an_option_chosen_already_is_left_chosen(form, chip) -> None:
    page, host = form(chip, "['Amazon']")
    assert ats._sr_multi(page, host, ["Amazon", "Linux & Unix"])
    assert ats._sr_tags(host) == ["Amazon", "Linux & Unix"]


def test_a_longer_name_is_not_the_option(form) -> None:
    """"JavaScript" chosen is not "Java" chosen."""
    page, host = form("label", "['JavaScript']")
    assert ats._sr_multi(page, host, ["Java"])
    assert ats._sr_tags(host) == ["JavaScript", "Java"]


@pytest.mark.parametrize("required", [False, True])
def test_only_an_optional_box_that_takes_no_answer_is_let_go(form, monkeypatch, required) -> None:
    import structlog

    page, host = form("label")
    host.evaluate("(e, r) => { e.setAttribute('aria-label', 'Select Your skills'); if (r) e.setAttribute('required', ''); }", required)
    monkeypatch.setattr(ats, "_sr_match", lambda page, job_id, found: {f["ref"]: {"action": "fill", "value": ["Fortran"]} for f in found})
    asks = ats.smartrecruiters_questions(page, "job-1")
    assert [d["question"] for d in asks] == ["Your skills"]
    left = ats._without_optional(asks + [{"question": "Unknown?"}], "job-1", structlog.get_logger())
    assert [d["question"] for d in left] == (["Your skills"] if required else []) + ["Unknown?"]
