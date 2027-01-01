"""The cover letter and the portfolio a form insists on (#444)."""
import zipfile
from pathlib import Path

import pytest
import yaml

from src import documents as d

TEXT = yaml.safe_load(Path("config/documents.example.yaml").read_text("utf-8"))


@pytest.mark.parametrize("question, kind", [("Cover Letter Attach Cover Letter", "letter"), ("Motivation letter *", "letter"), ("Portfolio Attach Portfolio", "portfolio"),
                                            ("Work samples", "portfolio"), ("Resume/CV", ""), ("Degree certificate", ""), ("Passport", "")])
def test_which_paper_is_asked_for(question, kind):
    assert d.wanted(question) == kind


@pytest.mark.parametrize("role, company, want", [
    ("Data Engineer", "Acme Corp", "I would like to apply for the Data Engineer position at Acme Corp."),
    ("", "Acme Corp", "I would like to apply for this role at Acme Corp."),
    ("Data Engineer", "", "I would like to apply for the Data Engineer position."),
    ("", "", "I would like to apply for this role."),
])
def test_the_letter_reads_on_whatever_is_known(role, company, want):
    said = [p.text for p in d.letter(TEXT, role, company).paragraphs]
    assert want in said and not any(c in " ".join(said) for c in "{}") and "COMPANY" not in " ".join(said)


def test_a_gap_is_never_sent():
    with pytest.raises(ValueError):
        d.fill_in("Dear {name},")


def test_the_portfolio_has_its_links(tmp_path):
    d.portfolio(TEXT).save(str(tmp_path / "p.docx"))
    assert "https://example.com/map" in zipfile.ZipFile(tmp_path / "p.docx").read("word/_rels/document.xml.rels").decode()


def test_without_a_text_there_is_no_paper(tmp_path):
    assert d.make("letter", tmp_path, source=tmp_path / "none.yaml") is None
