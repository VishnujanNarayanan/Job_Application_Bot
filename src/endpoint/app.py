"""FastAPI resume endpoint — Layer 6 (§6.2).

Serves on-demand tailored resumes for matched jobs:

    GET /resume/{job_id}/{name}.pdf    (links: the path ends in the download name, #178)
    GET /resume/{job_id}/{name}.docx
    GET /resume/{job_id}.pdf           (still served: bots and older links)
    GET /resume/{job_id}.docx

Flow for each request:
  1. Look up applied.selection_json by job_id (404 if absent).
  2. Check render_cache + S3 for a valid cached render (instant).
  3. Cache miss: assemble DOCX from selection_json + master_profile.json,
     convert to PDF if needed, upload to S3, record in render_cache, serve.

Run locally:
    uvicorn src.endpoint.app:app --port 8000

On the Oracle VM (Iteration 5+) run behind a process manager (systemd /
supervisor) on port 8000 with a reverse proxy or direct access.
"""

from __future__ import annotations

import re
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import Response as FastAPIResponse
from fastapi.staticfiles import StaticFiles

from src.endpoint import autofill, dashboard
from src.endpoint.cache import StaleSelectionError, get_or_build
from src.resume_download import content_disposition
from src.state.db import session_scope

log = structlog.get_logger(__name__)


def _poll_taps(stop: threading.Event, every: float) -> None:
    """Record Telegram "Mark applied" taps while the endpoint is up (#15).

    Short polls (``getUpdates`` with timeout 0) rather than one long poll, so
    a pipeline run fetching taps at the same moment doesn't get a 409
    Conflict from Telegram. Each pass already swallows its own errors.
    """
    from src.telegram_actions import process_pending_taps

    while not stop.wait(every):
        process_pending_taps()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    from src.config import settings

    every = float(settings.notifications.get("tap_poll_seconds", 0) or 0)
    stop = threading.Event()
    if os.environ.get("JAB_NO_LISTEN"):
        # A second endpoint (a staging copy beside the live one): Telegram's updates go to one
        # listener only, the live endpoint's.
        log.info("endpoint_listeners_off")
        yield
        return
    if every > 0:
        threading.Thread(
            target=_poll_taps, args=(stop, every), name="telegram-taps", daemon=True
        ).start()
        log.info("telegram_tap_poller_started", every_seconds=every)
    from src.autoapply import questions

    # The Easy Apply questions bot: a listener, so a tap is picked up within a second.
    threading.Thread(target=questions.listen, args=(stop,), name="questions-bot", daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Job Bot", version="2.0", lifespan=_lifespan)

# Only the dashboard's own assets are served statically. `data/` is never
# mounted: the CSV index holds every JD snippet, score and gap-skill list.
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
    name="static",
)
app.include_router(dashboard.router)
app.include_router(autofill.router)

# Valid extensions
_VALID_EXT = re.compile(r"^(pdf|docx)$")


def _split_ext(filename: str) -> tuple[str, str]:
    """``("stem", "pdf")`` from ``stem.pdf``; 400 unless it ends in .pdf/.docx."""
    if "." not in filename:
        raise HTTPException(status_code=400, detail="Filename must end in .pdf or .docx")
    stem, _, ext = filename.rpartition(".")
    if not _VALID_EXT.match(ext):
        raise HTTPException(status_code=400, detail=f"Unsupported format: {ext!r}")
    return stem, ext


@app.get("/resume/{filename}")
def get_resume(filename: str) -> FastAPIResponse:
    """Serve a tailored resume PDF or DOCX for a matched job.

    ``filename`` must be of the form ``{job_id}.pdf`` or ``{job_id}.docx``.
    Returns 404 if no selection exists for the job, 400 for an unrecognised
    format, 500 if assembly or conversion fails.
    """
    job_id, ext = _split_ext(filename)
    if not job_id:
        raise HTTPException(status_code=400, detail="Missing job_id in filename")
    return _serve_resume(job_id, ext)


@app.get("/resume/{job_id}/{name}")
def get_named_resume(job_id: str, name: str) -> FastAPIResponse:
    """The same resume at a path ending in its download name (#178):
    ``/resume/{job_id}/Vishnujan_Narayanan_Resume.pdf``. Only the extension of
    ``name`` matters; Android's downloader names the file after this segment
    when it doesn't read the Content-Disposition (an ``inline`` PDF)."""
    _, ext = _split_ext(name)
    return _serve_resume(job_id, ext)


def _serve_resume(job_id: str, ext: str) -> FastAPIResponse:
    log.info("resume_request", job_id=job_id, ext=ext)

    try:
        with session_scope() as session:
            data, content_type = get_or_build(job_id, ext, session)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No resume found for job_id={job_id!r}")
    except StaleSelectionError as exc:
        # 409, not 500: nothing failed. The row predates the template pivot and is
        # kept as history, so there is no resume to serve and never will be.
        log.info("resume_request_stale", job_id=job_id, ext=ext, status=409)
        raise HTTPException(
            status_code=409,
            detail=(
                "This job was matched before the resume template changed; its "
                "stored selection cannot be rendered against the current template."
            ),
        ) from exc
    except Exception as exc:
        # Catch-all endpoint failure: assembler error, propagated conversion
        # error, DB error, etc. Distinct from pdf_convert's `render_failed`
        # (LibreOffice-specific) so the two are not conflated in CloudWatch.
        log.error("resume_request_failed", job_id=job_id, ext=ext, status=500,
                  error=str(exc), exc_info=True)
        raise HTTPException(status_code=500, detail="Resume render failed") from exc

    return FastAPIResponse(
        content=data,
        media_type=content_type,
        headers={
            # Same presentation as the S3 links (#42): PDF opens in the
            # browser's viewer, both save as "<Name>_Resume.<ext>".
            "Content-Disposition": content_disposition(ext),
            "Content-Length": str(len(data)),
        },
    )


@app.get("/health")
def health() -> dict:
    """Liveness probe."""
    return {"status": "ok"}
