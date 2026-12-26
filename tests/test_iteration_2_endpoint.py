"""Layer 6 — assembler, cache, and the FastAPI app.

All tests are offline: S3 mocked with moto, DB in-memory, no LibreOffice.

The assembler tests prefer the operator's personalised template and fall back
to the committed example template (placeholders only), so they run in CI and on
a fresh clone instead of skipping. Structure is identical between the two; only
the text differs, and the assembler matches on structure alone.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from src.endpoint.assembler import _is_entry_bullet

REPO_ROOT = Path(__file__).resolve().parent.parent
#: The operator's personalised template (gitignored, may be absent).
TEMPLATE_PATH = REPO_ROOT / "resumes" / "templates" / "headless_v1.docx"
#: The committed example template (placeholders only) — always present.
EXAMPLE_PATH = REPO_ROOT / "resumes" / "templates" / "example_template.docx"


def _template() -> Path:
    for candidate in (TEMPLATE_PATH, EXAMPLE_PATH):
        if candidate.exists():
            return candidate
    pytest.skip("no Headless template available")


# ---------------------------------------------------------------------------
# Assembler
# ---------------------------------------------------------------------------


@pytest.fixture
def minimal_profile(tmp_path) -> Path:
    data = {
        "work_experience": [{
            "id": "exp1",
            "role_blocks": [{
                "role": "backend",
                "entry_header": "Backend Engineer at TechCorp, Pune",
                "entry_dates": "January 2024 to current",
                "title_aliases": ["Backend Engineer"],
                "bullets": [
                    {"id": "b1", "text": "Kept the platform running for customers."},
                    {"id": "b2", "text": "Built APIs serving 10k requests."},
                ],
                "extra_bullets": [
                    {"id": "x1", "text": "Ran services in Docker to cut setup time."},
                ],
            }],
        }],
        "projects": [{
            "id": "proj1", "name": "Stock Prediction Engine",
            "link": "https://github.com/user/stock",
            "role_blocks": [{
                "role": "ml",
                "entry_header": "Stock Prediction Engine",
                "title_aliases": ["Machine Learning Engineer"],
                "bullets": [
                    {"id": "pb1", "text": "Predicted next-minute price direction."},
                    {"id": "pb2", "text": "Modelled with scikit-learn."},
                ],
            }],
        }],
    }
    path = tmp_path / "master_profile.json"
    path.write_text(json.dumps(data))
    return path


@pytest.fixture
def minimal_selection():
    from src.llm.schemas import SelectedEntryOut, StoredSelection

    return StoredSelection(
        job_id="job001",
        template_version="abc12345",
        built_at="2026-08-31T00:00:00Z",
        jd_keywords=["Python", "Docker"],
        keyword_coverage=0.6,
        lead_entry_coverage=0.5,
        entries=[
            SelectedEntryOut(
                kind="work", entry_id="exp1", block_id="exp1::backend",
                title_alias="Backend Engineer",
                header_left="Backend Engineer at TechCorp, Pune",
                header_right="January 2024 to current",
                bullet_ids=["b1", "b2", "x1"], covered=["Docker"], cap=6,
            ),
            SelectedEntryOut(
                kind="project", entry_id="proj1", block_id="proj1::ml",
                title_alias="Machine Learning Engineer",
                header_left="Stock Prediction Engine",
                header_right="",
                header_link="https://github.com/user/stock",
                bullet_ids=["pb1", "pb2"], cap=5,
            ),
        ],
    )


def _assemble(profile, selection, tmp_path):
    from src.endpoint.assembler import assemble_docx

    out = tmp_path / "out.docx"
    assemble_docx(selection, profile, _template(), out)
    return Document(str(out))


def test_assemble_docx_renders_one_merged_section(minimal_profile, minimal_selection, tmp_path, monkeypatch):
    # The "single" layout; the "sections" layout (#375) has its own tests.
    from src.endpoint import assembler

    monkeypatch.setattr(assembler, "SECTIONS_LAYOUT", False)
    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    text = [p.text for p in doc.paragraphs]

    # v3.2: ONE heading, not two. Work, freelance and projects share a section so
    # the best-matching entry leads the page whatever kind it is. The template
    # ships a single heading and the assembler no longer mints a second.
    from src.config import settings

    heading = settings.endpoint.render.section_heading
    assert text.count(heading) == 1
    assert "Work History" not in text and "Projects" not in text
    # Both kinds render under it, in the order Layer 4 ranked them.
    assert text.index("Backend Engineer at TechCorp, Pune\tJanuary 2024 to current") > \
        text.index(heading)
    from src.endpoint.assembler import link_label

    assert text.index(
        "Stock Prediction Engine\t" + link_label("https://github.com/user/stock")
    ) > text.index(heading)

    assert "Backend Engineer at TechCorp, Pune\tJanuary 2024 to current" in text
    assert "Built APIs serving 10k requests." in text
    assert "Ran services in Docker to cut setup time." in text, (
        "an extra_bullet selected by the greedy must render like any other"
    )
    from src.config import settings

    from src.endpoint.assembler import link_label

    assert (
        "Stock Prediction Engine\t"
        f"{link_label('https://github.com/user/stock')}" in text
    )


def test_a_project_entry_shows_a_short_hyperlink_where_a_job_shows_dates(  # noqa: E501
    minimal_profile, minimal_selection, tmp_path
):
    """The full URL overflows the line — measured at 112 chars against an ~89-char
    budget at Arial 10.5 across 6.5in — so the slot carries a short link instead."""
    from src.config import settings

    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    line = next(p for p in doc.paragraphs if p.text.startswith("Stock Prediction"))
    from src.endpoint.assembler import link_label

    # A github URL is source, so the label says Code, not Demo.
    assert line.text.endswith(link_label("https://github.com/user/stock"))
    assert "Code" in line.text and "Demo" not in line.text
    # The label must never break across lines at the right tab stop.
    assert " " not in line.text.split("\t")[-1].replace("\u00a0", "")
    assert len(line.text.replace("\t", "")) < 89

    rid = line._p.find(qn("w:hyperlink")).get(qn("r:id"))
    assert doc.part.rels[rid].target_ref == "https://github.com/user/stock"


def test_a_freelance_entry_links_beside_its_title_with_dates_on_the_right(
    minimal_profile, minimal_selection, tmp_path
):
    """#141: '<title>, Freelance  View the Work ->' left of the tab, the shared
    freelance period right-aligned after it, all on one line."""
    from src.endpoint.assembler import _LINK_TEXT_WORK

    sel = minimal_selection.model_copy(deep=True)
    sel.entries[0].header_left = "Software Engineer, Freelance"
    sel.entries[0].header_right = "Nov 2024 – Jun 2025"
    sel.entries[0].left_link = "https://client.example/site"
    doc = _assemble(minimal_profile, sel, tmp_path)
    line = next(p for p in doc.paragraphs if p.text.startswith("Software Engineer, Freelance"))

    left, right = line.text.split("\t")
    assert left.endswith(_LINK_TEXT_WORK)
    assert right == "Nov 2024 – Jun 2025"
    assert len(line.text.replace("\t", "")) < 89, "must fit on one line"
    link = line._p.find(qn("w:hyperlink"))
    assert doc.part.rels[link.get(qn("r:id"))].target_ref == "https://client.example/site"
    # The link sits before the tab, not in the right slot.
    children = list(line._p)
    tab_pos = next(i for i, c in enumerate(children) if c.find(qn("w:tab")) is not None)
    assert children.index(link) < tab_pos


def test_the_minted_hyperlink_has_no_dangling_relationship(
    minimal_profile, minimal_selection, tmp_path
):
    """A dangling r:id makes LibreOffice refuse the file, which fails the PDF
    render rather than merely losing a link. This is why the relationship is
    minted through python-docx's relate_to() instead of by patching the saved zip.
    """
    from src.endpoint.assembler import assemble_docx

    out = tmp_path / "out.docx"
    assemble_docx(minimal_selection, minimal_profile, _template(), out)

    with zipfile.ZipFile(out) as z:
        doc_xml = z.read("word/document.xml").decode()
        rels = z.read("word/_rels/document.xml.rels").decode()
    used = set(re.findall(r'r:id="([^"]+)"', doc_xml))
    have = set(re.findall(r'Id="([^"]+)"', rels))
    assert not (used - have), f"dangling relationship ids: {sorted(used - have)}"


def test_every_hyperlink_run_carries_a_character_style(
    minimal_profile, minimal_selection, tmp_path
):
    """The one condition under which LibreOffice emits a PDF link annotation.

    A ``<w:hyperlink>`` whose run has direct colour/underline but no
    ``<w:rStyle>`` is a perfectly valid link in the DOCX that renders as plain
    text in the PDF — the copy a recruiter opens. Measured: bare run 0
    annotations, ``w:history="1"`` 0, empty ``rPr`` 0, ``rPr`` with only
    ``rFonts`` 0; ``rPr`` with only ``rStyle`` gets all of them. This covers the
    template's own header links as well as the minted project link, because the
    template is loaded whole.
    """
    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    runs = [
        r
        for hl in doc.element.body.iter(qn("w:hyperlink"))
        for r in hl.findall(qn("w:r"))
    ]
    assert runs, "expected at least the project link and the header links"
    unstyled = [
        "".join(t.text or "" for t in r.findall(qn("w:t")))
        for r in runs
        if (r.find(qn("w:rPr")) is None
            or r.find(qn("w:rPr")).find(qn("w:rStyle")) is None)
    ]
    assert not unstyled, f"hyperlink runs with no rStyle (dead in PDF): {unstyled}"


@pytest.mark.skipif(
    shutil.which("soffice") is None, reason="LibreOffice not installed"
)
def test_the_rendered_pdf_actually_carries_the_link_annotations(
    minimal_profile, minimal_selection, tmp_path
):
    """The assertion that cannot be faked at the XML level: read the PDF back."""
    from src.endpoint.assembler import assemble_docx

    out = tmp_path / "out.docx"
    assemble_docx(minimal_selection, minimal_profile, _template(), out)
    subprocess.run(
        ["soffice", "--headless", "--convert-to", "pdf", str(out),
         "--outdir", str(tmp_path)],
        check=True, capture_output=True,
    )
    pdf = (tmp_path / "out.pdf").read_bytes()
    uris = {u.decode() for u in re.findall(rb"/URI\s*\(([^)]*)\)", pdf)}
    assert "https://github.com/user/stock" in uris


def test_a_work_entry_still_shows_its_dates(
    minimal_profile, minimal_selection, tmp_path
):
    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    line = next(p for p in doc.paragraphs if p.text.startswith("Backend Engineer at"))
    assert line.text.endswith("January 2024 to current")
    assert line._p.find(qn("w:hyperlink")) is None


def test_frozen_prefix_unchanged(minimal_profile, minimal_selection, tmp_path):
    """Hard rules #9 and #10: nothing before the work heading may move.

    The frozen region is now a PREFIX — name, contact, citizenship AND the whole
    Education & Certificates block — because the Headless template puts education
    at the top instead of the bottom.
    """
    from src.endpoint.assembler import _frozen_canonical, _tailored_start

    template = Document(str(_template()))
    start = _tailored_start(template.element.body)
    before = _frozen_canonical(template.element.body, start)

    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    after = _frozen_canonical(doc.element.body, _tailored_start(doc.element.body))

    assert after == before
    assert start >= 6, "the frozen prefix must include the education lines"


def test_cloned_bullets_keep_their_numbering_and_entry_lines_their_tabs(
    minimal_profile, minimal_selection, tmp_path
):
    """The silent failure mode: a DOCX that opens fine and looks wrong.

    Asserting the numId VALUE, not merely that some numPr exists — a bullet
    cloned with the education numId would render with the wrong glyph and indent
    while passing a presence check.
    """
    from src.config import settings

    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    bullet = next(p for p in doc.paragraphs if p.text.startswith("Built APIs"))
    num_id = bullet._p.find(".//" + qn("w:numId"))
    assert num_id is not None, "bullet lost its <w:numPr> (no bullet glyph)"
    assert num_id.get(qn("w:val")) == str(settings.endpoint.render.bullet_num_id)

    line = next(p for p in doc.paragraphs if p.text.startswith("Backend Engineer at"))
    tabs = line._p.find(qn("w:pPr")).find(qn("w:tabs"))
    assert tabs is not None, "entry line lost its tab stops; dates would not align"


def test_a_cloned_bullet_keeps_the_prototype_formatting(
    minimal_profile, minimal_selection, tmp_path
):
    """Text differs; every formatting property must not."""
    import re

    from src.endpoint.assembler import _is_entry_bullet

    def _props(paragraph) -> str:
        """Canonical <w:pPr>, minus namespace declarations and keep-flags.

        python-docx rewrites the root nsmap on save, so the declarations carried
        on a c14n-serialised subtree differ between the template and the output
        even when every formatting property is identical.

        keepNext/keepLines are excluded because the assembler adds them
        deliberately, to stop an entry being stranded across a page break — see
        test_an_entry_is_bound_together_across_a_page_break. Everything else
        must survive cloning untouched.
        """
        xml = etree.tostring(paragraph._p.find(qn("w:pPr")), method="c14n").decode()
        xml = re.sub(r'\sxmlns(:\w+)?="[^"]*"', "", xml)
        return re.sub(r"<w:keep(?:Next|Lines)[^>]*></w:keep(?:Next|Lines)>", "", xml)

    template = Document(str(_template()))
    proto = next(p for p in template.paragraphs if _is_entry_bullet(p._p))

    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    bullet = next(p for p in doc.paragraphs if p.text.startswith("Built APIs"))
    assert _props(bullet) == _props(proto)


def test_a_missing_bullet_is_an_error_not_a_blank_line(
    minimal_profile, minimal_selection, tmp_path
):
    from src.endpoint.assembler import AssemblerError, assemble_docx

    minimal_selection.entries[0].bullet_ids = ["b1", "nonexistent"]
    with pytest.raises(AssemblerError, match="nonexistent"):
        assemble_docx(minimal_selection, minimal_profile, _template(), tmp_path / "o.docx")


def test_education_over_the_cap_is_rejected(minimal_profile, minimal_selection, tmp_path):
    """The static region can only drift when the operator edits the template —
    exactly when nobody is checking."""
    from src.endpoint.assembler import AssemblerError, assemble_docx, _tailored_start
    import copy as _copy

    doc = Document(str(_template()))
    body = doc.element.body
    start = _tailored_start(body)
    edu = [c for c in list(body)[:start]
           if c.tag == qn("w:p") and c.find(".//" + qn("w:numId")) is not None]
    for _ in range(2):  # push it over the 3-line cap
        body.insert(start - 1, _copy.deepcopy(edu[0]))
    fat = tmp_path / "fat.docx"
    doc.save(str(fat))

    with pytest.raises(AssemblerError, match="caps it at 3"):
        assemble_docx(minimal_selection, minimal_profile, fat, tmp_path / "o.docx")


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


def test_a_pre_pivot_selection_is_refused_rather_than_rendered():
    """v1 rows reference a profile that no longer exists and describe sections the
    template does not have. Rendering one would produce a resume that is not the
    one the operator was notified about, so it must fail loudly."""
    from src.endpoint.cache import StaleSelectionError, _load_selection

    v1 = {
        "job_id": "old1", "summary_id": "data_s1",
        "experiences": [{"exp_id": "e1", "title_alias": "Data Engineer",
                         "bullet_ids": ["market_data_b1"]}],
        "projects": [], "skills": {"categories": [], "familiar_with": []},
        "section_order": ["Work", "Skills", "Projects"],
        "cover_letter_text": "", "template_version": "deadbeef",
        "built_at": "2026-01-01T00:00:00Z",
    }
    with pytest.raises(StaleSelectionError, match="pre-pivot"):
        _load_selection(v1, "old1")


def test_a_current_selection_loads(minimal_selection):
    from src.endpoint.cache import _load_selection

    loaded = _load_selection(minimal_selection.model_dump(), "job001")
    assert loaded.version == 2
    assert len(loaded.entries) == 2


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------


def test_app_404_on_unknown_job():
    """GET /resume/unknown.docx returns 404."""
    from fastapi.testclient import TestClient
    from src.endpoint.app import app

    client = TestClient(app, raise_server_exceptions=False)

    with patch("src.endpoint.app.session_scope") as mock_scope:
        mock_session = MagicMock()
        mock_scope.return_value.__enter__ = MagicMock(return_value=mock_session)
        mock_scope.return_value.__exit__ = MagicMock(return_value=False)

        with patch("src.endpoint.app.get_or_build", side_effect=KeyError("not found")):
            resp = client.get("/resume/unknown_job.docx")
            assert resp.status_code == 404


def test_app_400_on_bad_extension():
    """GET /resume/job123.txt returns 400."""
    from fastapi.testclient import TestClient
    from src.endpoint.app import app

    client = TestClient(app)
    resp = client.get("/resume/job123.txt")
    assert resp.status_code == 400


def test_app_health():
    """GET /health returns 200."""
    from fastapi.testclient import TestClient
    from src.endpoint.app import app

    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_an_entry_flows_across_a_page_break(
    minimal_profile, minimal_selection, tmp_path
):
    """A header must never end a page alone, so it carries keepNext and is bound
    to its first `keep_with_first_bullets` bullets. Nothing after that is bound:
    binding 66% of the entry made Word move the whole group to the next page
    whenever it did not fit, leaving up to half a page blank (#82)."""
    from docx.oxml.ns import qn as _qn

    from src.config import settings

    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    bound = max(1, int(settings.endpoint.render.keep_with_first_bullets))

    def keep_next(p):
        pPr = p._p.find(_qn("w:pPr"))
        el = pPr.find(_qn("w:keepNext")) if pPr is not None else None
        return el is not None and el.get(_qn("w:val")) in ("1", "true")

    paras = doc.paragraphs
    header_i = next(i for i, p in enumerate(paras)
                    if p.text.startswith("Backend Engineer at"))
    bullets = []
    for p in paras[header_i + 1:]:
        if not _is_entry_bullet(p._p):
            break
        bullets.append(p)

    assert len(bullets) > bound, "fixture needs more bullets than the bound"
    assert keep_next(paras[header_i]), "header is not bound to its first bullet"
    for i, b in enumerate(bullets[: bound - 1]):
        assert keep_next(b), f"bullet {i} should be bound to the next"
    for i, b in enumerate(bullets[bound - 1:], start=bound - 1):
        assert not keep_next(b), f"bullet {i} must flow, not hold the group"


def test_every_bullet_keeps_its_own_lines_together(
    minimal_profile, minimal_selection, tmp_path
):
    """A single bullet wrapping across a page boundary is the other half of the
    problem, and is what keepLines prevents."""
    from docx.oxml.ns import qn as _qn

    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    for p in doc.paragraphs:
        if not _is_entry_bullet(p._p):
            continue
        pPr = p._p.find(_qn("w:pPr"))
        el = pPr.find(_qn("w:keepLines")) if pPr is not None else None
        assert el is not None and el.get(_qn("w:val")) in ("1", "true"), (
            f"bullet may split across pages: {p.text[:40]!r}"
        )


# ---------------------------------------------------------------------------
# JD keywords in bold (docs/PIVOT_V3.md D17)
# ---------------------------------------------------------------------------


def _bold_pieces(paragraph) -> list[str]:
    from src.endpoint.assembler import _is_bold

    return [r.text for r in paragraph.runs if r.text and _is_bold(r._r)]


@pytest.fixture
def bolding(monkeypatch):
    from src.endpoint import assembler

    monkeypatch.setattr(assembler, "BOLD_JD_KEYWORDS", True)


@pytest.fixture
def docker_twice(minimal_profile):
    """The project's first bullet also mentions Docker, after the work entry did."""
    data = json.loads(minimal_profile.read_text())
    data["projects"][0]["role_blocks"][0]["bullets"][0]["text"] = (
        "Packaged the model in Docker with Python."
    )
    minimal_profile.write_text(json.dumps(data))
    return minimal_profile


def test_a_jd_keyword_is_bold_at_its_first_appearance_only(
    bolding, docker_twice, minimal_selection, tmp_path
):
    doc = _assemble(docker_twice, minimal_selection, tmp_path)
    first = next(p for p in doc.paragraphs if p.text.startswith("Ran services"))
    later = next(p for p in doc.paragraphs if p.text.startswith("Packaged the model"))

    assert _bold_pieces(first) == ["Docker"]
    # Docker was already shown; Python makes its first appearance here.
    assert _bold_pieces(later) == ["Python"]


def test_bolding_changes_no_text(bolding, docker_twice, minimal_selection, tmp_path):
    doc = _assemble(docker_twice, minimal_selection, tmp_path)
    texts = [p.text for p in doc.paragraphs]
    assert "Ran services in Docker to cut setup time." in texts
    assert "Packaged the model in Docker with Python." in texts


def test_a_bold_piece_differs_from_the_plain_text_only_by_bold(
    bolding, minimal_profile, minimal_selection, tmp_path
):
    """Font, size, colour and highlight come from the template's run, untouched."""
    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    p = next(p for p in doc.paragraphs if p.text.startswith("Ran services"))

    def props(run, drop_bold):
        rPr = copy.deepcopy(run._r.find(qn("w:rPr")))
        if drop_bold:
            for tag in ("w:b", "w:bCs"):
                for el in rPr.findall(qn(tag)):
                    rPr.remove(el)
        return re.sub(r'\sxmlns(:\w+)?="[^"]*"', "", etree.tostring(rPr).decode())

    plain = next(r for r in p.runs if r.text == "Ran services in ")
    bold = next(r for r in p.runs if r.text == "Docker")
    assert props(plain, True) == props(bold, True)


def test_entry_title_lines_are_never_bolded(
    minimal_profile, minimal_selection, tmp_path, monkeypatch
):
    """A keyword in a title is not evidence; only bullets carry keyword bold.

    The title line must come out byte-identical with the switch on and off.
    """
    from src.endpoint import assembler

    selection = minimal_selection.model_copy(
        update={"jd_keywords": ["Backend Engineer", "Stock Prediction"]}
    )

    def title_xml(flag, sub):
        monkeypatch.setattr(assembler, "BOLD_JD_KEYWORDS", flag)
        out = tmp_path / sub
        out.mkdir()
        doc = _assemble(minimal_profile, selection, out)
        return [
            etree.tostring(p._p, method="c14n")
            for p in doc.paragraphs
            if p.text.startswith(("Backend Engineer at", "Stock Prediction Engine"))
        ]

    on, off = title_xml(True, "on"), title_xml(False, "off")
    assert len(on) == 2 and on == off


def test_bolded_bullets_are_never_mistaken_for_section_headings(
    bolding, minimal_profile, minimal_selection, tmp_path
):
    from src.endpoint.assembler import _is_section_heading

    selection = minimal_selection.model_copy(
        update={"jd_keywords": ["Built APIs serving 10k requests"]}
    )
    doc = _assemble(minimal_profile, selection, tmp_path)
    p = next(p for p in doc.paragraphs if p.text.startswith("Built APIs"))
    assert _bold_pieces(p) == ["Built APIs serving 10k requests"]
    assert not _is_section_heading(p._p)


def test_no_bold_when_the_switch_is_off(minimal_profile, minimal_selection, tmp_path, monkeypatch):
    from src.endpoint import assembler

    monkeypatch.setattr(assembler, "BOLD_JD_KEYWORDS", False)
    doc = _assemble(minimal_profile, minimal_selection, tmp_path)
    for p in doc.paragraphs:
        if _is_entry_bullet(p._p):
            assert _bold_pieces(p) == [], p.text


def test_frozen_prefix_unchanged_with_bolding(
    bolding, minimal_profile, minimal_selection, tmp_path
):
    test_frozen_prefix_unchanged(minimal_profile, minimal_selection, tmp_path)


def test_link_label_follows_the_url_not_a_fixed_string():
    """Promising a demo and landing the reader in a source tree is worse than
    promising nothing, so the label is derived from the host."""
    from src.endpoint.assembler import link_label

    for repo in (
        "https://github.com/VishnujanNarayanan/minute-level-stock-prediction",
        "https://gitlab.com/x/y",
        "https://bitbucket.org/x/y",
    ):
        assert "Code" in link_label(repo)

    for demo in (
        "https://product-explorer-two.vercel.app",
        "https://quotes-demo.streamlit.app/",
        "https://huggingface.co/spaces/Vishnujann/nn-from-scratch-breast-cancer",
        "https://www.smartnperfectlegal.legal/",
    ):
        assert "Demo" in link_label(demo)


def test_the_link_label_can_never_break_across_lines():
    """It did: at the right-aligned tab stop Word broke the space before the arrow
    and dropped the arrow onto its own line."""
    from src.endpoint.assembler import link_label

    for url in ("https://github.com/x/y", "https://x.vercel.app"):
        assert " " not in link_label(url), "every gap must be U+00A0"
        assert " " in link_label(url)
