"""A stored selection that no longer fits the profile or template is rebuilt, not rendered.

2026-12-23: after the #390 go-live (every bullet replaced, new template) every job
matched earlier failed to render: "bullet 'market_data_data_b0' is in the selection
but not in the profile".
"""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from src.endpoint import cache


def _sel(template="tmpl", ids=("a_b0",)):
    return NS(template_version=template, entries=[NS(bullet_ids=list(ids))])


@pytest.fixture
def current(monkeypatch):
    import src.builder.llm_call as llm_call
    import src.endpoint.assembler as assembler

    monkeypatch.setattr(llm_call, "_template_version", lambda: "tmpl")
    monkeypatch.setattr(assembler, "_index_profile", lambda _path: {"a_b0": "text"})


def test_a_selection_that_fits_is_kept(current):
    assert cache._outdated(_sel()) is None


def test_a_selection_for_another_template_is_outdated(current):
    assert cache._outdated(_sel(template="old")) == "template"


def test_a_selection_naming_a_removed_bullet_is_outdated(current):
    assert cache._outdated(_sel(ids=("a_b0", "market_data_data_b0"))) == "bullets"


def test_a_built_line_is_not_a_removed_bullet(current, monkeypatch):
    from src.scorer import grouped_lines

    monkeypatch.setattr(grouped_lines, "is_line", lambda bid: bid == "line:x")
    assert cache._outdated(_sel(ids=("a_b0", "line:x"))) is None


class _Session:
    def __init__(self, job):
        self.job, self.commits = job, 0

    def get(self, _model, _job_id):
        return self.job

    def commit(self):
        self.commits += 1


def test_an_outdated_selection_is_rebuilt_and_saved(monkeypatch):
    import src.state.master_profile as mp
    import src.tailor as tailor

    new = {"job_id": "j1", "template_version": "tmpl"}
    monkeypatch.setattr(cache, "_load_selection", lambda js, jid: _sel(template="old"))
    monkeypatch.setattr(cache, "_outdated", lambda sel: "template" if sel.template_version == "old" else None)
    monkeypatch.setattr(mp, "load_profile", lambda session: "profile")
    monkeypatch.setattr(tailor, "parsed_from_row", lambda job: "parsed")
    monkeypatch.setattr(tailor, "score_job", lambda *a, **k: "result")
    monkeypatch.setattr(tailor, "build_applied", lambda *a: NS(applied=NS(
        selection_json=new, template_version="tmpl", resume_skills=["AWS"])))
    monkeypatch.setattr(cache.StoredSelection, "model_validate", staticmethod(lambda js: NS(**js)))

    row = NS(selection_json={"old": True}, template_version="old", resume_skills=[], fit_score=0.5)
    session = _Session(job=NS(job_id="j1"))
    got = cache.current_selection(row, "j1", session)

    assert got.template_version == "tmpl"
    assert row.selection_json == new and row.template_version == "tmpl" and row.resume_skills == ["AWS"]
    assert row.fit_score == 0.5  # the decision's scores are left as they were
    assert session.commits == 1


def test_an_outdated_selection_with_no_stored_parse_is_stale(monkeypatch):
    import src.tailor as tailor

    monkeypatch.setattr(cache, "_load_selection", lambda js, jid: _sel(template="old"))
    monkeypatch.setattr(cache, "_outdated", lambda sel: "template")
    monkeypatch.setattr(tailor, "parsed_from_row", lambda job: None)

    with pytest.raises(cache.StaleSelectionError):
        cache.current_selection(NS(selection_json={}), "j1", _Session(job=NS(job_id="j1")))
