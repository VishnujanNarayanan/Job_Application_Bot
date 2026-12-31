"""The 2026-12-22 résumé layout (#375) and professional summary (#376).

Summary: opening + fixed main lines + tool slots picked by asked keywords, a
tool word at most twice on the page (an entry's first bullet not counted).
Layout: Professional Summary, Certifications, Work Experience (salaried job),
Projects (freelance and projects); bullets capped by page position; the
restyled template keeps the relocation line working on a two-line header.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

from src.scorer.keywords import Keyword
from src.scorer.summary import build_summary, fill_title, swap_title, times, track_of
from src.state.master_profile import CertificationLine, MasterProfile, SummarySpec

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "resumes" / "templates" / "example_template.docx"


def _spec(**over) -> SummarySpec:
    data = {
        "opening": "{title} with 2 years of hands-on experience.",
        "titles": ["Data Engineer", "DevOps Engineer", "Cloud Engineer"],
        "main": ["Built CI/CD pipelines with {ci} and Git."],
        "choices": {"ci": ["GitHub Actions", "Jenkins"]},
        "slot_count": 2,
        "slot_tools": 3,
        "slots": [
            {"id": "pipelines", "side": "data", "text": "Building pipelines with {tools}.",
             "tools": ["SQL", "Apache Airflow"]},
            {"id": "iac", "side": "devops", "text": "Managing infrastructure as code with {tools}.",
             "tools": ["Terraform"]},
            {"id": "containers", "side": "devops", "text": "Shipping containers with {tools}.",
             "tools": ["Docker", "Kubernetes"]},
        ],
    }
    data.update(over)
    return SummarySpec.model_validate(data)


def _kw(*tokens: str) -> tuple[Keyword, ...]:
    return tuple(Keyword(t, 1.0, True) for t in tokens)


# --- the summary ---------------------------------------------------------------


def test_slots_follow_what_the_advert_asks():
    s = build_summary(_spec(), _kw("Terraform", "Kubernetes"), [["Did a thing."]])
    assert [sid for sid, _ in s.slots] == ["iac", "containers"]
    assert "Managing infrastructure as code with Terraform." in s.lines
    # Asked tools come first in a slot.
    assert "Shipping containers with Kubernetes and Docker." in s.lines


def test_a_choice_takes_the_asked_option_else_the_first():
    asked = build_summary(_spec(), _kw("Jenkins"), [[]])
    assert asked.lines[0] == "Built CI/CD pipelines with Jenkins and Git."
    plain = build_summary(_spec(), _kw("Terraform"), [[]])
    assert plain.lines[0] == "Built CI/CD pipelines with GitHub Actions and Git."


def test_the_opening_names_the_title_of_the_salaried_entrys_alias():
    spec = _spec()
    assert fill_title(spec.opening, spec.titles, "DevOps Engineer").startswith("DevOps Engineer with")
    assert fill_title(spec.opening, spec.titles, "Software Engineer").startswith("Data Engineer with")


def test_the_advert_title_names_the_track():
    assert track_of("Devops Engineer - Specialist") == "devops"
    assert track_of("Site Reliability Engineer") == "devops"
    assert track_of("Cloud Engineer, Platform Engineering & DevOps") == "cloud"
    assert track_of("Sr Data Engineer (AWS | Multi-Cloud | Databricks)") == "data"
    assert track_of("Backend Engineer") == ""


def test_when_no_slot_adds_anything_the_advert_track_decides():
    # The bullets already show every asked tool, so every slot adds 0: the
    # pool's first (data) slot used to win on a DevOps advert (2026-12-23).
    page = [["Ran SQL, Apache Airflow, Terraform, Docker and Kubernetes."]]
    kws = _kw("SQL", "Terraform", "Docker")
    devops = build_summary(_spec(), kws, page, advert_title="DevOps Engineer")
    assert [sid for sid, _ in devops.slots] == ["iac", "containers"]
    assert devops.title == "DevOps Engineer"
    cloud = build_summary(_spec(), kws, page, advert_title="AWS Cloud Engineer")
    assert "pipelines" not in [sid for sid, _ in cloud.slots] and cloud.title == "Cloud Engineer"
    data = build_summary(_spec(), kws, page, advert_title="Data Engineer")
    assert [sid for sid, _ in data.slots][0] == "pipelines"


def test_a_slot_that_adds_an_asked_keyword_still_beats_the_track():
    s = build_summary(_spec(), _kw("Apache Airflow"), [["Did a thing."]], advert_title="DevOps Engineer")
    assert [sid for sid, _ in s.slots][0] == "pipelines"


def test_the_salaried_heading_takes_the_page_title():
    titles = ["Data Engineer", "DevOps Engineer", "Cloud Engineer"]
    assert swap_title("Data Engineer at Acme Corp, Remote", titles, "DevOps Engineer") == \
        "DevOps Engineer at Acme Corp, Remote"
    assert swap_title("Data Engineer at Acme Corp, Remote", titles, "") == "Data Engineer at Acme Corp, Remote"
    assert swap_title("Founder at X", titles, "Cloud Engineer") == "Founder at X"


def test_a_tool_shown_twice_already_is_left_out_of_a_slot(monkeypatch):
    from src.scorer import summary as sm

    monkeypatch.setattr(sm, "max_repeats", lambda: 2)
    page = [["Led with Terraform (first bullet, not counted).",
             "Terraform modules.", "More Terraform state."]]
    s = build_summary(_spec(), _kw("Terraform", "Docker"), page)
    assert not any("Terraform" in line for line in s.lines[1:])
    assert "containers" in [sid for sid, _ in s.slots]


def test_the_first_bullet_of_an_entry_does_not_count_toward_the_limit(monkeypatch):
    from src.scorer import summary as sm

    monkeypatch.setattr(sm, "max_repeats", lambda: 2)
    page = [["Terraform first.", "Terraform once more."]]
    s = build_summary(_spec(), _kw("Terraform"), page)
    assert "Managing infrastructure as code with Terraform." in s.lines


def test_times_counts_whole_words_only():
    assert times("S3", "S3 and S3, not S30") == 2
    assert times("Spark", "Apache Spark (PySpark)") == 1


def test_no_spec_no_summary():
    s = build_summary(None, _kw("SQL"), [[]])
    assert s.opening == "" and s.lines == []


def test_a_slot_needs_a_tools_placeholder():
    with pytest.raises(ValueError):
        _spec(slots=[{"id": "x", "text": "No placeholder.", "tools": ["SQL"]}])


def test_the_profile_loads_summary_and_certification_lines():
    raw = {
        "personal": {"name": "N", "email": "e@x"},
        "work_experience": [], "projects": [], "skills_pool": ["Python"],
        "summary": _spec().model_dump(),
        "certification_lines": [{"issuer": "IBM:", "text": "A course (Jan 2026)"}],
    }
    pm = MasterProfile.model_validate(raw)
    assert pm.summary.slot_count == 2
    assert pm.certification_lines == [CertificationLine(issuer="IBM:", text="A course (Jan 2026)")]


# --- position caps ---------------------------------------------------------------


def _entry(eid, kind, etype, texts):
    from src.scorer.selector import SelectedBullet, SelectedEntry

    return SelectedEntry(
        id=eid, kind=kind, block_id=f"{eid}::data", label=eid, header_left=eid, header_right="",
        bullets=[SelectedBullet(f"{eid}{i}", t, 1.0 - i / 10, i == 0) for i, t in enumerate(texts)],
        covered=set(), coverage=0.0, similarity=0.0, score=0.0, cap=8, employment_type=etype,
    )


def test_the_page_prints_the_salaried_job_first():
    from src.scorer.apply_decision import page_order

    proj = _entry("p", "project", "employment", ["x"])
    gig = _entry("f", "work", "freelance", ["x"])
    job = _entry("j", "work", "employment", ["x"])
    assert [e.id for e in page_order([proj, gig, job])] == ["j", "p", "f"]


def test_caps_by_position_keep_the_first_bullet_and_cut_what_costs_least(monkeypatch):
    from src.config import settings
    from src.scorer import apply_decision as ad

    monkeypatch.setattr(ad, "position_caps", lambda: [2, 1])
    kws = _kw("Airflow", "Spark")
    job = _entry("j", "work", "employment", ["Lead.", "Used Airflow.", "Nothing asked.", "Used Spark."])
    proj = _entry("p", "project", "employment", ["Lead p.", "Used Spark again."])
    ad.apply_position_caps([proj, job], kws)
    assert [b.text for b in job.bullets] == ["Lead.", "Used Airflow."] or \
           [b.text for b in job.bullets] == ["Lead.", "Used Spark."]
    assert job.bullets[0].text == "Lead."
    assert [b.text for b in proj.bullets] == ["Lead p."]
    assert job.cap == 2 and proj.cap == 1
    assert settings is not None


# --- template and render ---------------------------------------------------------


def _restyled(tmp_path) -> Path:
    if not EXAMPLE.exists():
        pytest.skip("no example template")
    from tools.restyle_template import restyle

    return restyle(EXAMPLE, tmp_path / "v2.docx")


def test_the_restyled_template_splits_the_contact_line_and_keeps_education_only(tmp_path):
    d = Document(str(_restyled(tmp_path)))
    texts = [p.text for p in d.paragraphs]
    assert texts[1].count("|") == 2 and texts[2].count("|") == 1
    assert texts[3] == "City, State, Country"
    assert "Education" in texts and "Education & Certificates" not in texts
    edu = texts.index("Education")
    assert texts[edu + 1].startswith("Degree, Institution")
    assert not any(t.startswith("Certificate One") for t in texts)
    src = Document(str(EXAMPLE)).sections[0]
    assert d.sections[0].left_margin.twips == src.left_margin.twips - 360


def _profile(tmp_path) -> Path:
    p = tmp_path / "p.json"
    p.write_text(json.dumps({
        "work_experience": [
            {"id": "job", "role_blocks": [{"role": "data", "entry_header": "E",
                                           "bullets": [{"id": "j0", "text": "Job bullet."}]}]},
            {"id": "gig", "role_blocks": [{"role": "data", "entry_header": "E",
                                           "bullets": [{"id": "g0", "text": "Gig bullet."}]}]},
        ],
        "projects": [{"id": "pr", "role_blocks": [{"role": "data", "entry_header": "P",
                                                   "bullets": [{"id": "p0", "text": "Project bullet."}]}]}],
        "certification_lines": [{"issuer": "IBM:", "text": "Generative AI (Jan 2026)"}],
    }))
    return p


def _selection(summary):
    from src.llm.schemas import SelectedEntryOut, StoredSelection

    def e(kind, eid, left, etype="employment"):
        return SelectedEntryOut(kind=kind, entry_id=eid, block_id=f"{eid}::data", title_alias=left,
                                header_left=left, header_right="2025", bullet_ids=[eid[0] + "0"],
                                cap=3, employment_type=etype)

    return StoredSelection(
        job_id="j", template_version="abc12345", built_at="2026-12-22T00:00:00Z",
        entries=[e("project", "pr", "Project"), e("work", "job", "Data Engineer at Co"),
                 e("work", "gig", "Data Engineer, Freelance", "freelance")],
        summary=summary,
    )


def test_sections_render_in_order_with_freelance_under_projects(tmp_path, monkeypatch):
    from src.endpoint import assembler as A

    monkeypatch.setattr(A, "SECTIONS_LAYOUT", True)
    out = tmp_path / "out.docx"
    A.assemble_docx(_selection(["Data Engineer with 2 years.", "Line one.", "Line two."]),
                    _profile(tmp_path), _restyled(tmp_path), out,
                    header_location="Relocating to Pune by 31 Oct 2026.")
    d = Document(str(out))
    texts = [p.text for p in d.paragraphs if p.text.strip()]
    order = [t for t in texts if t in ("Education", "Professional Summary", "Certifications",
                                       "Work Experience", "Projects")]
    assert order == ["Education", "Professional Summary", "Certifications", "Work Experience", "Projects"]
    work, projects = texts.index("Work Experience"), texts.index("Projects")
    assert any(t.startswith("Data Engineer at Co") for t in texts[work:projects])
    after = texts[projects:]
    assert any(t.startswith("Data Engineer, Freelance") for t in after)
    assert any(t.startswith("Project") for t in after)
    # The relocation line replaces the location, after the two contact lines.
    assert texts[3] == "Relocating to Pune by 31 Oct 2026."
    # The opening line has no bullet; the summary lines do.
    paras = d.paragraphs
    opening = next(p for p in paras if p.text == "Data Engineer with 2 years.")
    assert opening._p.find(qn("w:pPr")).find(qn("w:numPr")) is None
    line = next(p for p in paras if p.text == "Line one.")
    assert line._p.find(qn("w:pPr")).find(qn("w:numPr")) is not None
    # The certification issuer is bold, the rest is not.
    cert = next(p for p in paras if p.text.startswith("IBM:"))
    runs = [(r.text, bool(r.bold)) for r in cert.runs if r.text]
    assert runs[0] == ("IBM:", True) and not any(b for _, b in runs[1:])


def test_a_certification_line_ends_with_its_link(tmp_path, monkeypatch):
    from src.endpoint import assembler as A

    monkeypatch.setattr(A, "SECTIONS_LAYOUT", True)
    prof = _profile(tmp_path)
    data = json.loads(prof.read_text())
    url = "https://example.org/verify/ABC?a=1&b=2"
    data["certification_lines"].append({"issuer": "NPTEL:", "text": "Course (Mar 2026)", "link": url})
    prof.write_text(json.dumps(data))
    out = tmp_path / "out.docx"
    A.assemble_docx(_selection([]), prof, _restyled(tmp_path), out)
    d = Document(str(out))
    linked = next(p for p in d.paragraphs if p.text.startswith("NPTEL:"))
    assert linked.text == "NPTEL: Course (Mar 2026)\u00a0\u00a0View"
    (link,) = linked.hyperlinks
    assert (link.text, link.url) == ("View", url)
    assert not any(r.bold for r in link.runs)
    plain = next(p for p in d.paragraphs if p.text.startswith("IBM:"))
    assert plain.text == "IBM: Generative AI (Jan 2026)" and not plain.hyperlinks


def test_a_certification_link_is_a_web_page():
    assert CertificationLine(issuer="A:", text="b").link == ""
    with pytest.raises(ValueError):
        CertificationLine(issuer="A:", text="b", link="nptel.ac.in/verify/x")


def test_a_selection_without_a_summary_renders_no_summary_section(tmp_path, monkeypatch):
    from src.endpoint import assembler as A

    monkeypatch.setattr(A, "SECTIONS_LAYOUT", True)
    out = tmp_path / "out.docx"
    A.assemble_docx(_selection([]), _profile(tmp_path), _restyled(tmp_path), out)
    texts = [p.text for p in Document(str(out)).paragraphs]
    assert "Professional Summary" not in texts and "Certifications" in texts


def test_old_selections_load_without_a_summary():
    from src.llm.schemas import StoredSelection

    sel = StoredSelection.model_validate({
        "job_id": "j", "template_version": "x", "built_at": "t", "entries": []})
    assert sel.summary == []


def test_the_sections_layout_misses_the_old_render_cache(monkeypatch):
    from src.endpoint import cache
    from src.llm.schemas import StoredSelection

    sel = StoredSelection(job_id="j", template_version="abc12345", built_at="t", entries=[])
    monkeypatch.setattr(cache, "SECTIONS_LAYOUT", False)
    old = cache.render_version(sel)
    monkeypatch.setattr(cache, "SECTIONS_LAYOUT", True)
    new = cache.render_version(sel)
    assert old != new and "_" not in new
