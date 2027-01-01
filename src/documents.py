"""The papers some forms insist on beside the resume: a cover letter and a portfolio, as PDF (#444).

Both are the operator's own text, kept in ``data/documents.yaml`` (never in git; ``config/documents.example.yaml`` shows its
shape). Nothing is written by an AI: the letter only takes the job's title and the company, and reads on without them.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
TEXT = ROOT / "data" / "documents.yaml"
LETTER = re.compile(r"\b(cover(ing)? ?letter|letter of (motivation|application|interest)|motivation(al)? letter)\b", re.I)
PORTFOLIO = re.compile(r"\b(portfolio|work samples?|samples? of (your )?(work|projects?)|examples? of (your )?work)\b", re.I)


def wanted(question: str) -> str:
    """Which paper a file box asks for: "letter", "portfolio" or ""."""
    return "letter" if LETTER.search(question) else "portfolio" if PORTFOLIO.search(question) else ""


def fill_in(text: str, role: str = "", company: str = "") -> str:
    """``{at:...}`` stands only with a company, ``{role}`` is "this role" without a title: no gap is ever sent."""
    role, company = " ".join(role.split()), " ".join(company.split())
    text = re.sub(r"\{at:([^{}]*)\}", lambda m: m[1].replace("COMPANY", company) if company else "", text)
    text = re.sub(r"\{company\|([^{}]*)\}", lambda m: company or m[1], text)
    text = re.sub(r"\{role\|([^{}]*)\}", lambda m: m[1].replace("ROLE", role) if role else "this role", text)
    if re.search(r"[{}]", text):
        raise ValueError(f"a gap is left in the text: {text[:80]!r}")
    return text


def _link(par: Any, text: str, url: str, size: float = 0) -> None:
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), par.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
    run = par.add_run(text)
    run.font.color.rgb = BLUE()
    if size:
        run.font.size = Pt(size)
    link.append(run._r)
    par._p.append(link)


def BLUE() -> Any:
    from docx.shared import RGBColor

    return RGBColor(0x1F, 0x4E, 0x9E)


def _page(margin: float) -> Any:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    doc = Document()
    s = doc.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin = s.right_margin = Cm(margin)
    s.top_margin = s.bottom_margin = Cm(margin * .7)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Liberation Sans", Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "Liberation Sans")
    style.paragraph_format.space_after, style.paragraph_format.line_spacing = Pt(0), 1.12
    return doc


def _head(doc: Any, me: dict[str, str]) -> None:
    from docx.shared import Pt

    name = doc.add_paragraph()
    run = name.add_run(me["name"])
    run.bold, run.font.size = True, Pt(20)
    if me.get("tagline"):
        doc.add_paragraph().add_run(me["tagline"]).font.size = Pt(11)
    at = [(me[k], "") for k in ("location", "phone") if me.get(k)] + [(me["email"], f"mailto:{me['email']}")]
    web = [(re.sub(r"^https?://(www\.)?|/$", "", me[k]), me[k]) for k in ("website", "github", "linkedin") if me.get(k)]
    for parts in filter(None, (at, web)):
        line = doc.add_paragraph()
        for i, (text, url) in enumerate(parts):
            if i:
                line.add_run("  |  ").font.size = Pt(9.5)
            if url:
                _link(line, text, url, 9.5)
            else:
                line.add_run(text).font.size = Pt(9.5)
    line.paragraph_format.space_after = Pt(10)


def _title(doc: Any, text: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    par = doc.add_paragraph()
    par.paragraph_format.space_before, par.paragraph_format.space_after, par.paragraph_format.keep_with_next = Pt(10), Pt(5), True
    run = par.add_run(text)
    run.bold, run.font.size, run.font.color.rgb = True, Pt(12.5), BLUE()
    edge, line = OxmlElement("w:pBdr"), OxmlElement("w:bottom")
    for k, v in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", "B8C4D6")):
        line.set(qn(f"w:{k}"), v)
    edge.append(line)
    par._p.get_or_add_pPr().append(edge)


def letter(text: dict[str, Any], role: str = "", company: str = "") -> Any:
    from docx.shared import Pt

    doc = _page(2.4)
    _head(doc, text["me"])
    for part in text["letter"]:
        par = doc.add_paragraph(fill_in(part, role, company))
        par.paragraph_format.space_after = Pt(9)
    end = doc.add_paragraph("Sincerely,")
    end.paragraph_format.space_before = Pt(4)
    doc.add_paragraph(text["me"]["name"])
    return doc


def portfolio(text: dict[str, Any]) -> Any:
    from docx.shared import Pt

    doc, p = _page(2.0), text["portfolio"]
    _head(doc, text["me"])
    doc.add_paragraph(p["intro"])
    for part in p["parts"]:
        _title(doc, part["title"])
        for x in part["items"]:
            par = doc.add_paragraph()
            par.paragraph_format.keep_with_next, par.paragraph_format.space_before = True, Pt(4)
            par.add_run(x["name"]).bold = True
            if x.get("link"):
                par.add_run("  ")
                _link(par, x.get("shows") or "View", x["link"])
            does = doc.add_paragraph(x["does"])
            does.paragraph_format.keep_together = True
            if x.get("tools"):
                does.paragraph_format.keep_with_next = True
                tools = doc.add_paragraph()
                tools.paragraph_format.space_after = Pt(4)
                run = tools.add_run(x["tools"])
                run.italic, run.font.size = True, Pt(9.5)
    return doc


def make(kind: str, out: str | Path | None = None, role: str = "", company: str = "", source: Path | None = None) -> Path | None:
    """The PDF of a "letter" or a "portfolio"; None while the operator has no text for it."""
    from src.endpoint.pdf_convert import to_pdf

    source = source or TEXT
    text = yaml.safe_load(source.read_text("utf-8")) if source.exists() else {}
    if not text.get(kind) or not text.get("me"):
        return None
    doc = letter(text, role, company) if kind == "letter" else portfolio(text)
    out = Path(out or tempfile.mkdtemp(prefix="jab-papers-"))
    out.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"\s+", "_", text["me"]["name"].strip())
    path = out / f"{name}_{'Cover_Letter' if kind == 'letter' else 'Portfolio'}.docx"
    doc.save(str(path))
    return to_pdf(path, out)
