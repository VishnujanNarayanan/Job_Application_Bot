"""#42, #178 — resumes open and save under a readable name, not their cache key or job id."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from src import resume_download as rd


@pytest.fixture(autouse=True)
def _fresh_name_cache():
    rd._candidate_name.cache_clear()
    yield
    rd._candidate_name.cache_clear()


def test_pdf_opens_in_the_browser_under_the_candidates_name():
    with patch.object(rd, "_candidate_name", return_value="Vishnujan Narayanan"):
        assert rd.content_disposition("pdf") == (
            'inline; filename="Vishnujan_Narayanan_Resume.pdf"; '
            "filename*=UTF-8''Vishnujan_Narayanan_Resume.pdf")


def test_docx_downloads_under_the_same_name():
    with patch.object(rd, "_candidate_name", return_value="Vishnujan Narayanan"):
        assert rd.content_disposition("docx") == (
            'attachment; filename="Vishnujan_Narayanan_Resume.docx"; '
            "filename*=UTF-8''Vishnujan_Narayanan_Resume.docx")


# --- #178: the link itself ends in the name -------------------------------------------------

@pytest.mark.parametrize("ext", ["pdf", "docx"])
def test_resume_links_end_in_the_download_name(ext):
    """Android's downloader ignores an inline Content-Disposition and names the
    file after the URL's last segment; that segment is now the name."""
    with patch.object(rd, "_candidate_name", return_value="Vishnujan Narayanan"):
        path = rd.resume_path("linkedin-li-4486828296", ext)
    assert path == f"/resume/linkedin-li-4486828296/Vishnujan_Narayanan_Resume.{ext}"


def test_an_odd_job_id_stays_one_path_segment():
    with patch.object(rd, "_candidate_name", return_value="A B"):
        assert rd.resume_path("ats/x y", "pdf") == "/resume/ats%2Fx%20y/A_B_Resume.pdf"


def _client_serving(data=b"%PDF-1.4", content_type="application/pdf"):
    from fastapi.testclient import TestClient

    from src.endpoint import app as app_module

    scope = MagicMock()
    scope.return_value.__enter__ = MagicMock(return_value=MagicMock())
    scope.return_value.__exit__ = MagicMock(return_value=False)
    build = MagicMock(return_value=(data, content_type))
    return TestClient(app_module.app), app_module, scope, build


@pytest.mark.parametrize("ext,ctype,mode", [
    ("pdf", "application/pdf", "inline"),
    ("docx", rd.CONTENT_TYPES["docx"], "attachment"),
])
def test_the_named_link_serves_the_jobs_resume_under_the_name(ext, ctype, mode):
    client, app_module, scope, build = _client_serving(b"bytes", ctype)
    with patch.object(app_module, "session_scope", scope), \
         patch.object(app_module, "get_or_build", build), \
         patch.object(rd, "_candidate_name", return_value="A B"):
        resp = client.get(rd.resume_path("linkedin-li-1", ext))

    assert resp.status_code == 200
    assert resp.content == b"bytes"
    assert build.call_args.args[:2] == ("linkedin-li-1", ext)
    assert resp.headers["content-disposition"] == (
        f"{mode}; filename=\"A_B_Resume.{ext}\"; filename*=UTF-8''A_B_Resume.{ext}")


def test_the_old_link_shape_still_serves():
    """The Easy Apply bot, the userscript and links already in the chat use it."""
    client, app_module, scope, build = _client_serving()
    with patch.object(app_module, "session_scope", scope), patch.object(app_module, "get_or_build", build):
        resp = client.get("/resume/linkedin-li-1.pdf")
    assert resp.status_code == 200
    assert build.call_args.args[:2] == ("linkedin-li-1", "pdf")


def test_the_named_link_refuses_an_unknown_format():
    client, *_ = _client_serving()
    assert client.get("/resume/linkedin-li-1/A_B_Resume.txt").status_code == 400


@pytest.mark.parametrize("name,stem", [
    ('Ann "Quote" O\'Neil', "Ann_Quote_O_Neil_Resume"),   # nothing that breaks the header
    ("Zoë / Doe", "Zo_Doe_Resume"),
    ("", "Resume"),                                       # no profile: still a sane name
])
def test_names_are_made_header_and_filesystem_safe(name, stem):
    with patch.object(rd, "_candidate_name", return_value=name):
        assert rd.download_stem() == stem


def test_the_template_is_configurable(monkeypatch):
    from src.config import settings

    monkeypatch.setitem(settings.storage._data, "resume_download_name", "CV_{name}")
    with patch.object(rd, "_candidate_name", return_value="A B"):
        assert rd.download_stem() == "CV_A_B"


def test_presigned_links_carry_the_type_and_name():
    from src.aws import s3

    client = MagicMock()
    client.generate_presigned_url.return_value = "https://signed"
    with patch.object(s3, "_s3", return_value=client), \
         patch.object(s3, "_bucket", return_value="b"), \
         patch.object(rd, "_candidate_name", return_value="A B"):
        assert s3.cache_presigned_url("key1", "pdf", 600) == "https://signed"

    params = client.generate_presigned_url.call_args.kwargs["Params"]
    assert params["Key"] == "pdf_cache/key1.pdf"
    assert params["ResponseContentType"] == "application/pdf"
    assert params["ResponseContentDisposition"] == (
        'inline; filename="A_B_Resume.pdf"; filename*=UTF-8\'\'A_B_Resume.pdf')


def test_uploads_are_stored_with_a_real_content_type(tmp_path):
    from src.aws import s3

    f = tmp_path / "r.docx"
    f.write_bytes(b"x")
    client = MagicMock()
    with patch.object(s3, "_s3", return_value=client), patch.object(s3, "_bucket", return_value="b"):
        s3.cache_put(f, "key1", "docx")

    assert client.upload_file.call_args.kwargs["ExtraArgs"] == {
        "ContentType": rd.CONTENT_TYPES["docx"]
    }
