"""How a tailored resume presents itself when the operator opens it (#42).

Both places that hand out a resume -- presigned S3 links on the Telegram
buttons, and the laptop endpoint's ``/resume/{job_id}.{ext}`` -- used to
serve it under its cache key (``linkedin-li-4475197639_30f55250-kb1.pdf``)
and, for S3, as ``binary/octet-stream``. A browser treats that as an unknown
file and downloads it on the spot, under a name nobody would submit.

Now:

- **PDF** goes out as ``application/pdf`` with ``inline``, so the browser
  OPENS it in its viewer instead of downloading it. Saving from the viewer is
  a deliberate act and starts from the name below.
- **DOCX** can't be viewed in a browser, so it stays an ``attachment`` -- but
  under the same readable name.

Whether the browser then asks WHERE to save is its own setting (Firefox:
Settings > General > Downloads > "Always ask you where to save files");
no header can force a save dialog.

Links end in the file's own name (#178): ``/resume/{job_id}/<Name>_Resume.pdf``.
Android's downloader (``URLUtil.guessFileName``, used by the Telegram in-app
browser and other WebViews) only reads the name out of an ``attachment``
Content-Disposition; for the ``inline`` PDF it falls back to the URL's last
path segment, which was ``{job_id}.pdf`` -- ``linkedin-li-4486828296.pdf`` on
the phone, while the laptop browser honoured the header. With the name in the
path every client lands on the same name, header read or not.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_TEMPLATE = "{name}_Resume"


@lru_cache(maxsize=1)
def _candidate_name() -> str:
    """``personal.name`` from the canonical profile JSON, or "" if unreadable."""
    try:
        data = json.loads((_ROOT / "master_profile.json").read_text())
        return str(data.get("personal", {}).get("name") or "")
    except (OSError, ValueError):
        return ""


def download_stem() -> str:
    """``Vishnujan_Narayanan_Resume``: the template from config, filled in and
    reduced to characters every filesystem and header accepts."""
    from src.config import settings

    template = str(settings.storage.get("resume_download_name") or _DEFAULT_TEMPLATE)
    stem = template.format(name=_candidate_name()).strip()
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    return stem or "Resume"


def download_filename(ext: str) -> str:
    """``Vishnujan_Narayanan_Resume.pdf``: what the operator saves and submits."""
    return f"{download_stem()}.{ext}"


def resume_path(job_id: str, ext: str) -> str:
    """The endpoint path for a job's resume, ending in its download name
    (``/resume/linkedin-li-1/Vishnujan_Narayanan_Resume.pdf``), so a client
    that names the file after the URL still saves it under that name."""
    return f"/resume/{quote(job_id, safe='')}/{quote(download_filename(ext))}"


def content_disposition(ext: str) -> str:
    """The header value: view a PDF in the browser, download a DOCX. The name
    goes in both ``filename=`` and RFC 6266/5987 ``filename*=``, which some
    clients prefer."""
    mode = "inline" if ext == "pdf" else "attachment"
    name = download_filename(ext)
    return f"{mode}; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"
