"""Give the operator's résumé template the 2026-12-22 look (#375).

Reads the operator's current template (``resumes/templates/headless_v1.docx`` by
default) and writes a restyled copy (``headless_v2.docx``). The source is never
changed, so the live bot keeps rendering from v1 until ``endpoint.template_path``
is pointed at v2. Both files are gitignored: they carry the operator's name and
contact details (hard rule #21).

The look, agreed with the operator over several previews on 2026-12-22:

  * Times New Roman throughout; the name 18pt bold; body text 10.5pt (the
    template's original size); line spacing 1.25, between the compact 1.0 and
    the template's 1.5.
  * Section headings 12.5pt bold, light blue, the heading TEXT underlined in the
    same blue (no full-width rule), with a little space above and below.
  * Entry lines ("Data Engineer at Citesert ... Jun 2025 - Present") bold, not
    italic, 11pt.
  * Bullets: no bold inside them; a small gap after each; the bullet glyph at
    the body size, so it no longer makes a bullet's first line taller; bullet
    and text moved left (glyph at 0.1875in, text at 0.375in).
  * Left and right margins 0.25in narrower each; right tab stops follow.
  * The contact line split in two: "phone | email | LinkedIn", then
    "portfolio | Certificates". The location line stays the line after them.
  * "Education & Certificates" becomes "Education" with the degree line only:
    certifications are their own section now, rendered per job (#375).

usage: python -m tools.restyle_template [--src PATH] [--out PATH]
"""

from __future__ import annotations

import argparse
import copy
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SRC = ROOT / "resumes" / "templates" / "headless_v1.docx"
DEFAULT_OUT = ROOT / "resumes" / "templates" / "headless_v2.docx"

FONT = "Times New Roman"
NAME_PT, BODY_PT, HEAD_PT, ENTRY_PT = 18, 10.5, 12.5, 11
BLUE = "4F81BD"
LINE = 300  # 1.25 lines (240 = single)
MARGIN_IN_TWIPS = 360  # each side margin moves in by 0.25in
IND_LEFT, IND_HANG = 540, 270  # bullet text at 0.375in, glyph at 0.1875in
HEADING_BEFORE, HEADING_AFTER = 40, 60
ENTRY_BEFORE, ENTRY_AFTER = 120, 60
BULLET_AFTER = 50

EDUCATION_HEADING = "Education"


def _child(parent, tag: str, first: bool = False):
    el = parent.find(qn(tag))
    if el is None:
        el = OxmlElement(tag)
        if first:
            parent.insert(0, el)
        else:
            parent.append(el)
    return el


def _ppr(p):
    return _child(p, "w:pPr", first=True)


def _text(p) -> str:
    return "".join(t.text or "" for t in p.iter(qn("w:t")))


def _style(p) -> str:
    pPr = p.find(qn("w:pPr"))
    s = pPr.find(qn("w:pStyle")) if pPr is not None else None
    return s.get(qn("w:val")) if s is not None else ""


def _num_id(p) -> str | None:
    pPr = p.find(qn("w:pPr"))
    n = pPr.find(qn("w:numPr")) if pPr is not None else None
    i = n.find(qn("w:numId")) if n is not None else None
    return i.get(qn("w:val")) if i is not None else None


def _spacing(p, before: int, after: int, line: int = LINE) -> None:
    sp = _child(_ppr(p), "w:spacing")
    sp.set(qn("w:before"), str(before))
    sp.set(qn("w:after"), str(after))
    sp.set(qn("w:line"), str(line))
    sp.set(qn("w:lineRule"), "auto")


def _run_font(r, size_pt: float, *, bold: bool | None = None, color: str | None = None,
              italic: bool | None = None, underline: str | None = None) -> None:
    rPr = _child(r, "w:rPr", first=True)
    fonts = _child(rPr, "w:rFonts")
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(a), FONT)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        fonts.attrib.pop(qn(a), None)
    for tag in ("w:sz", "w:szCs"):
        _child(rPr, tag).set(qn("w:val"), str(int(size_pt * 2)))
    if bold is not None:
        for tag in ("w:b", "w:bCs"):
            el = rPr.find(qn(tag))
            if bold:
                _child(rPr, tag).attrib.pop(qn("w:val"), None)
            elif el is not None:
                rPr.remove(el)
    if italic is False:
        for tag in ("w:i", "w:iCs"):
            el = rPr.find(qn(tag))
            if el is not None:
                rPr.remove(el)
    if color:
        _child(rPr, "w:color").set(qn("w:val"), color)
    if underline:
        u = _child(rPr, "w:u")
        u.set(qn("w:val"), "single")
        u.set(qn("w:color"), underline)


def _indent(pPr) -> None:
    ind = _child(pPr, "w:ind")
    for k in list(ind.attrib):
        del ind.attrib[k]
    ind.set(qn("w:left"), str(IND_LEFT))
    ind.set(qn("w:hanging"), str(IND_HANG))


def split_contact(body) -> None:
    """One contact line of five links becomes two (phone | email | LinkedIn,
    then portfolio | Certificates); a line that is not five links is left alone."""
    paras = [c for c in body if c.tag == qn("w:p")]
    contact = paras[1]
    links = [c for c in contact if c.tag == qn("w:hyperlink")]
    seps = [c for c in contact if c.tag == qn("w:r") and "|" in _text(c)]
    if len(links) != 5 or not seps:
        return
    sep = seps[0]
    for c in list(contact):
        if c.tag != qn("w:pPr"):
            contact.remove(c)
    second = copy.deepcopy(contact)

    def fill(par, items):
        for i, it in enumerate(items):
            if i:
                par.append(copy.deepcopy(sep))
            par.append(it)

    # Template order: phone, email, portfolio, LinkedIn, Certificates.
    fill(contact, [links[0], links[1], links[3]])
    fill(second, [links[2], links[4]])
    contact.addnext(second)


def education_only(body) -> None:
    """"Education & Certificates" -> "Education", keeping the first line only."""
    paras = [c for c in body if c.tag == qn("w:p")]
    heading = next((p for p in paras if _style(p) in ("Heading2", "Heading 2")), None)
    if heading is None:
        return
    runs = heading.findall(qn("w:r"))
    if runs:
        runs[0].find(qn("w:t")).text = EDUCATION_HEADING
        for r in runs[1:]:
            t = r.find(qn("w:t"))
            if t is not None:
                t.text = ""
    edu_lines = []
    nxt = heading.getnext()
    while nxt is not None and nxt.tag == qn("w:p") and _num_id(nxt) is not None:
        edu_lines.append(nxt)
        nxt = nxt.getnext()
    for extra in edu_lines[1:]:
        body.remove(extra)


def restyle(src: Path, out: Path) -> Path:
    doc = Document(str(src))
    body = doc.element.body

    split_contact(body)
    education_only(body)

    # Margins, and the right tab stops that sit on the old right edge.
    sect = body.find(qn("w:sectPr"))
    mar = sect.find(qn("w:pgMar"))
    for side in ("w:left", "w:right"):
        mar.set(qn(side), str(max(360, int(mar.get(qn(side))) - MARGIN_IN_TWIPS)))
    usable = (int(sect.find(qn("w:pgSz")).get(qn("w:w")))
              - int(mar.get(qn("w:left"))) - int(mar.get(qn("w:right"))))

    # New runs (summary, certifications) inherit the font from Normal.
    normal = doc.styles["Normal"]
    normal.font.name = FONT
    rpr = normal.element.get_or_add_rPr()
    fonts = _child(rpr, "w:rFonts")
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(a), FONT)

    name_done = False
    for p in [c for c in body if c.tag == qn("w:p")]:
        style, runs = _style(p), list(p.iter(qn("w:r")))
        if not name_done and _text(p).strip():
            for r in runs:
                _run_font(r, NAME_PT, bold=True)
            name_done = True
            continue
        if style in ("Heading2", "Heading 2"):
            for r in runs:
                _run_font(r, HEAD_PT, bold=True, color=BLUE, underline=BLUE)
            _spacing(p, HEADING_BEFORE, HEADING_AFTER)
            continue
        if _num_id(p) is not None:
            for r in runs:
                _run_font(r, BODY_PT, bold=False)
            _spacing(p, 0, BULLET_AFTER)
            _indent(_ppr(p))
        elif style in ("Heading3", "Heading 3"):
            for r in runs:
                _run_font(r, ENTRY_PT, bold=True, italic=False)
            _spacing(p, ENTRY_BEFORE, ENTRY_AFTER)
        else:
            for r in runs:
                _run_font(r, BODY_PT)
            _spacing(p, 0, 0)
        for tab in p.iter(qn("w:tab")):
            if tab.get(qn("w:val")) == "right" and tab.get(qn("w:pos")) is not None:
                tab.set(qn("w:pos"), str(usable))

    # The bullet glyph at the body size, and every list's first level moved left.
    numbering = doc.part.numbering_part.element
    for lvl in numbering.iter(qn("w:lvl")):
        rPr = lvl.find(qn("w:rPr"))
        if rPr is not None:
            for tag in ("w:sz", "w:szCs"):
                el = rPr.find(qn(tag))
                if el is not None:
                    el.set(qn("w:val"), str(int(BODY_PT * 2)))
        if lvl.get(qn("w:ilvl")) == "0":
            _indent(_child(lvl, "w:pPr"))

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    print(restyle(args.src, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
