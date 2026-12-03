"""Operator dashboard — Layer 6, browser surface (§6.3).

Views over the pipeline's state, a way to start a run, and the operator's own
decision record:

    GET  /                        -> redirect to /dashboard
    GET  /dashboard               matches awaiting a decision
    GET  /dashboard/applied       jobs the operator has applied to
    GET  /dashboard/skipped       jobs that scored below the threshold
    GET  /dashboard/tailor        paste an advert, get a tailored resume (#20)
    GET  /api/jobs                match data as JSON
    POST /api/jobs/{job_id}/status   record applied / pending / dismissed
    POST /api/run                 start a run (local subprocess or GitHub)
    GET  /api/run/status          poll for progress and log lines
    POST /api/tailor              tailor a resume for pasted advert text

The applied flow exists because the system deliberately never submits an
application: the operator does that on the portal, so only they know it
happened. Clicking Apply opens the posting and arms a confirmation; when they
come back to this tab the page asks whether they applied, and a yes moves the
job into Applied with a timestamp.

The dashboard reads Postgres directly rather than the CSV index, so it shows
runs that happened anywhere — including a phone-triggered GitHub Actions run.
Loading ``/dashboard`` also regenerates the CSVs, which is what pulls remote
runs into the local files with no manual sync step.

There is no authentication: the whole surface is reachable only over the
operator's private Tailscale network (see README).
"""

from __future__ import annotations

from src.endpoint.relocation import printed_location
from src.state.selection_compat import title_alias_of

from pathlib import Path

import structlog
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from types import SimpleNamespace

from src.config import settings
from src.endpoint import runner
from src.state.db import session_scope
from src.state import status_queue
from src.state.job_status import STATUSES as _STATUSES

log = structlog.get_logger(__name__)

_HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(_HERE / "templates"))

router = APIRouter()

# `_STATUSES` (from src.state.job_status) are the values `applied.user_status`
# may take. "dismissed" is the operator saying "not interested" — distinct from
# "skipped", which is the scorer's verdict.


# ---------------------------------------------------------------------------
# Data shaping
# ---------------------------------------------------------------------------

def _title_of(selection_json, fallback: str) -> str:
    """The chosen title alias, so the page agrees with the resume.

    Reads both selection shapes: the 85 pre-pivot rows are still listed here.
    """
    return title_alias_of(selection_json, fallback)


def _view(applied, job, queued: tuple | None = None, *, title: str | None = None) -> dict:
    """One row, shared by every view and the JSON API.

    ``queued`` is a click not yet flushed to Postgres (``status_queue``); it
    wins over the stored status, as the newer decision.
    """
    status = applied.user_status or "pending"
    actioned_at = applied.user_status_at
    if queued is not None:
        status, actioned_at = queued[0], (None if queued[0] == "pending" else queued[1])
    return {
        "job_id": job.job_id,
        "company": job.company or "—",
        "title": title if title is not None else _title_of(applied.selection_json, job.role or "—"),
        "scraped_role": job.role or "",
        "score": applied.final_score,
        "fit": applied.fit_score,
        "success_prob": applied.success_prob,
        "location": job.location or "",
        "location_type": job.location_type or "",
        "header": printed_location(job.location, job.jd_text) or "",
        "salary": f"{job.salary_max_lpa:.0f} LPA" if job.salary_max_lpa else "",
        "source": job.site or "",
        "status": status,
        "gap_skills": list(applied.gap_skills or []),
        "apply_url": job.job_url_direct or job.job_url or "",
        "pdf_url": f"/resume/{job.job_id}.pdf",
        "docx_url": f"/resume/{job.job_id}.docx",
        "built_at": applied.built_at.isoformat() if applied.built_at else None,
        "scraped_at": job.scraped_at.isoformat() if job.scraped_at else None,
        "actioned_at": actioned_at.isoformat() if actioned_at else None,
    }


#: The match cards' columns. ``title_alias`` follows title_alias_of: v1
#: rows (version 1, or no numeric version and an "experiences" list) take
#: the first experience's alias, every other object its first entry's; an
#: empty alias counts as none.
_MATCH_SQL = """
    SELECT p.job_id, p.user_status, p.user_status_at, p.final_score, p.fit_score, p.success_prob,
           p.gap_skills, p.built_at, a.company, a.role, a.location, a.location_type, a.salary_max_lpa,
           a.site, a.job_url, a.job_url_direct, a.scraped_at, md5(a.jd_text) AS jd_md5,
           NULLIF(CASE
               WHEN jsonb_typeof(p.selection_json) IS DISTINCT FROM 'object' THEN NULL
               WHEN (jsonb_typeof(p.selection_json -> 'version') = 'number'
                     AND (p.selection_json ->> 'version')::numeric = 1)
                 OR (jsonb_typeof(p.selection_json -> 'version') IS DISTINCT FROM 'number'
                     AND p.selection_json ? 'experiences')
                 THEN p.selection_json -> 'experiences' -> 0 ->> 'title_alias'
               ELSE p.selection_json -> 'entries' -> 0 ->> 'title_alias'
           END, '') AS title_alias
    FROM applied p JOIN all_jobs a ON a.job_id = p.job_id
    WHERE p.user_status = :status OR p.job_id = ANY(CAST(:queued AS text[]))
"""


def _match_views(session, status: str = "pending") -> list[dict]:
    """Matched jobs with the given operator status.

    Both views read newest-first. Pending sorts by when the match was found,
    not by score: a job ad is perishable, so the freshest opening is the one
    still worth applying to, and a high score on a posting that closed weeks
    ago is not a better use of attention. Score still breaks ties, and the
    gauge on every card keeps it visible.

    Applied sorts by when the operator acted — a record.

    Clicks still in ``status_queue`` are applied on top, so a job clicked
    since the last flush already shows in its new view.
    """
    from datetime import datetime, timezone

    from sqlalchemy import text

    from src.state import text_cache

    queued = status_queue.pending()
    # Only what a card shows (#201). Whole rows were ~20 KB a match (2,693
    # pending: 53.6 MB a page load): the title comes out of selection_json in
    # SQL (the rule of selection_compat.title_alias_of), and the description,
    # read only for the printed location, through the runner-side text cache.
    rows_ = session.execute(text(_MATCH_SQL), {"status": status, "queued": list(queued)}).all()
    texts = text_cache.jd_texts(session, {r.job_id: r.jd_md5 for r in rows_})
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    rows = []
    for r in rows_:
        applied = job = SimpleNamespace(**r._mapping, jd_text=texts.get(r.job_id))
        q = queued.get(applied.job_id)
        if (q[0] if q else applied.user_status or "pending") != status:
            continue
        acted = q[1] if q else applied.user_status_at
        if status == "applied":
            key = (acted or oldest, applied.built_at or oldest)
        else:
            key = (applied.built_at or oldest, applied.final_score or 0.0)
        rows.append((key, _view(applied, job, q, title=r.title_alias or (r.role or "—"))))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [view for _key, view in rows]


def _skipped_views(session, limit: int) -> list[dict]:
    """Jobs parsed and scored but below the threshold, newest first.

    Capped: this is the biggest table and only the near-misses at the top
    carry information (a cluster just under the line means the threshold wants
    moving).
    """
    from sqlalchemy import select

    from src.reasons import LOW_SCORE
    from src.state.models import AllJobs, NotApplied

    stmt = (
        # The columns shown, not whole rows (#201: ~14 KB a row, 200 a load).
        select(NotApplied.final_score, NotApplied.reason_detail, NotApplied.not_applied_at,
               AllJobs.job_id, AllJobs.company, AllJobs.role, AllJobs.location, AllJobs.site,
               AllJobs.job_url_direct, AllJobs.job_url)
        .join(AllJobs, NotApplied.job_id == AllJobs.job_id)
        .where(NotApplied.reason_category == LOW_SCORE)
        .order_by(NotApplied.not_applied_at.desc())
        .limit(limit)
    )
    views = []
    for r in session.execute(stmt):
        na = job = r
        score = na.final_score
        if score is None and na.reason_detail:
            try:
                score = float(na.reason_detail)
            except ValueError:
                score = None
        views.append({
            "job_id": job.job_id,
            "company": job.company or "—",
            "title": job.role or "—",
            "score": score,
            "location": job.location or "",
            "source": job.site or "",
            "apply_url": job.job_url_direct or job.job_url or "",
            "skipped_at": na.not_applied_at.isoformat() if na.not_applied_at else None,
        })
    return views


def _counts(session) -> dict[str, int]:
    """Row counts per view, for the nav badges."""
    from sqlalchemy import func, select

    from src.reasons import LOW_SCORE
    from src.state.models import Applied, NotApplied

    by_status = dict(
        session.execute(
            select(Applied.user_status, func.count()).group_by(Applied.user_status)
        ).all()
    )
    # Move each queued click from its stored status to its new one.
    queued = status_queue.pending()
    if queued:
        stored = session.execute(
            select(Applied.job_id, Applied.user_status)
            .where(Applied.job_id.in_(list(queued)))
        ).all()
        for job_id, was in stored:
            was = was or "pending"
            by_status[was] = by_status.get(was, 0) - 1
            now = queued[job_id][0]
            by_status[now] = by_status.get(now, 0) + 1
    skipped = session.scalar(
        select(func.count())
        .select_from(NotApplied)
        .where(NotApplied.reason_category == LOW_SCORE)
    ) or 0

    return {
        "pending": int(by_status.get("pending", 0)),
        "applied": int(by_status.get("applied", 0)),
        "dismissed": int(by_status.get("dismissed", 0)),
        "skipped": int(skipped),
    }


def _page_context(request: Request, session) -> dict:
    return {
        "request": request,
        "threshold": settings.scoring.apply_threshold,
        "counts": _counts(session),
        "run": runner.get_state(),
    }


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@router.get("/", include_in_schema=False)
def index() -> RedirectResponse:
    return RedirectResponse(url="/dashboard")


@router.get("/dashboard")
def dashboard(request: Request):
    """Matches awaiting a decision, plus a refresh of the local CSV index.

    The export is what makes a phone-triggered run show up in the CSVs: it is
    a projection of Postgres, so regenerating it here costs one pass over the
    rows and needs no bookkeeping about which runs happened where.
    """
    from src.analytics import export_index

    with session_scope() as session:
        context = _page_context(request, session)
        context["matches"] = _match_views(session, "pending")
        # Off by default (#201): every load re-read every match and rejection
        # from the database, 150-300 MB of network transfer a visit. The CSVs
        # come from `python -m src.cli.export` instead.
        if settings.endpoint.dashboard.get("export_on_load", False):
            export_index(session)

    return templates.TemplateResponse(request, "dashboard.html", context)


@router.get("/dashboard/applied")
def applied(request: Request):
    with session_scope() as session:
        context = _page_context(request, session)
        context["matches"] = _match_views(session, "applied")

    return templates.TemplateResponse(request, "applied.html", context)


@router.get("/dashboard/skipped")
def skipped(request: Request):
    with session_scope() as session:
        context = _page_context(request, session)
        context["skipped"] = _skipped_views(
            session, int(settings.endpoint.dashboard.skipped_limit)
        )

    return templates.TemplateResponse(request, "skipped.html", context)


@router.get("/dashboard/tailor")
def tailor_page(request: Request):
    """Paste an advert and get a resume, with no filter or threshold (#20)."""
    with session_scope() as session:
        context = _page_context(request, session)

    return templates.TemplateResponse(request, "tailor.html", context)


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------

@router.get("/api/jobs")
def api_jobs(status: str = "pending") -> JSONResponse:
    """Match data as JSON so the page can refresh without a reload."""
    if status not in _STATUSES:
        raise HTTPException(status_code=400, detail=f"Unknown status: {status!r}")
    with session_scope() as session:
        return JSONResponse(
            {"status": status, "matches": _match_views(session, status)}
        )


@router.post("/api/jobs/{job_id}/status")
def api_set_status(job_id: str, payload: dict = Body(default={})) -> JSONResponse:
    """Record the operator's decision on a matched job.

    The system never applies to anything, so it only knows an application
    happened when the operator says so: here, after returning from the
    posting, or with the Telegram "Mark applied" button (#15).

    No database call: the click goes to ``status_queue`` and the next run (or
    a GitHub dispatch from here) writes it through ``set_job_status``. That
    keeps the button instant -- Neon is ~110 ms a round trip away. The page
    adjusts its own tab counts.
    """
    status = str(payload.get("status", "")).strip()
    if status not in _STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"status must be one of {_STATUSES}, got {status!r}",
        )

    status_queue.enqueue(job_id, status)
    log.info("job_status_queued", job_id=job_id, now=status)
    return JSONResponse({"ok": True, "job_id": job_id, "status": status})


@router.post("/api/run")
def api_run(payload: dict = Body(default={})) -> JSONResponse:
    """Start a pipeline run.

    ``target`` picks where: ``local`` streams logs back here but needs this
    machine awake; ``github`` dispatches the workflow, which keeps running if
    the laptop sleeps.
    """
    dry_run = bool(payload.get("dry_run", False))
    target = str(payload.get("target", "local"))

    if target == "github":
        ok, message = runner.dispatch_github_run(dry_run)
    elif target == "local":
        ok, message = runner.start_local_run(dry_run)
    else:
        raise HTTPException(status_code=400, detail=f"Unknown target: {target!r}")

    if not ok:
        status = 409 if "in progress" in message else 502
        return JSONResponse({"ok": False, "message": message}, status_code=status)

    return JSONResponse({"ok": True, "message": message, "run": runner.get_state()})


@router.get("/api/run/status")
def api_run_status() -> JSONResponse:
    return JSONResponse(runner.get_state())


@router.post("/api/tailor")
def api_tailor(payload: dict = Body(default={})):
    """Tailor a resume for pasted advert text: the CLI's ``src.tailor.tailor``.

    No hard filter or apply threshold stops the build. The response STREAMS
    newline-delimited JSON so the page can show the backend working:

        {"type": "step", "t": 1.2, "message": "Reading the advert..."}   (many)
        {"type": "done", ...breakdown, "pdf_url": ..., "docx_url": ...}  (last)
        {"type": "error", "message": ...}                                (instead)

    Input errors are a plain 400 before any streaming starts.
    """
    def _opt(name: str) -> str | None:
        value = str(payload.get(name) or "").strip()
        return value or None

    text = str(payload.get("text") or "")
    url = _opt("url")
    if not text.strip():
        # A LinkedIn link in the URL box alone is the source, as `--url` is for
        # the CLI; the job then keeps the clean URL rather than the tracking one.
        from src.scraper.jobspy_wrapper import linkedin_job_id

        if url and linkedin_job_id(url):
            text, url = url, None
        elif url:
            raise HTTPException(
                status_code=400,
                detail="Only a LinkedIn job link can be fetched. Paste the advert text"
                       " too, and the URL becomes its apply link.")
        else:
            raise HTTPException(
                status_code=400, detail="Paste the advert text or a LinkedIn job link first.")

    applicants = _opt("applicants")
    if applicants is not None:
        try:
            applicants = int(applicants)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Applicants must be a whole number."
            ) from None

    kwargs = dict(company=_opt("company"), role=_opt("role"), applicants=applicants,
                  url=url, location=_opt("location"))
    return StreamingResponse(_tailor_stream(text, kwargs), media_type="application/x-ndjson")


def _tailor_stream(text: str, kwargs: dict):
    """Run the tailor in a worker thread and yield its progress as it happens."""
    import json
    import queue
    import threading
    import time

    events: queue.Queue = queue.Queue()
    started = time.monotonic()

    def step(message: str) -> None:
        events.put({"type": "step", "t": round(time.monotonic() - started, 1),
                    "message": message})

    def work() -> None:
        from src.endpoint.cache import get_or_build
        from src.llm.client import LLMError
        from src.scraper.jobspy_wrapper import LinkedInFetchError
        from src.state import master_profile
        from src.tailor import breakdown, tailor

        try:
            with session_scope() as session:
                step("Checking the master profile is current...")
                master_profile.rebuild(session)
                result = tailor(session, text, progress=step, **kwargs)
                body = breakdown(result)
                # Render now, so the download buttons open instantly.
                step("Rendering the PDF...")
                get_or_build(body["job_id"], "pdf", session)
                step("Done")
                body.update(
                    type="done", ok=True, counts=_counts(session),
                    pdf_url=f"/resume/{body['job_id']}.pdf",
                    docx_url=f"/resume/{body['job_id']}.docx",
                )
            log.info("tailored", job_id=body["job_id"],
                     score=round(body["final_score"], 3), reused_parse=body["reused_parse"])
            events.put(body)
        except LLMError as exc:
            log.error("tailor_parse_failed", error=str(exc))
            events.put({"type": "error", "message": f"The advert could not be parsed: {exc}"})
        except LinkedInFetchError as exc:
            log.warning("tailor_linkedin_fetch_failed", error=str(exc))
            events.put({"type": "error", "message": f"LinkedIn: {exc}"})
        except Exception as exc:
            log.error("tailor_failed", error=str(exc), exc_info=True)
            events.put({"type": "error", "message": f"Tailoring failed: {exc}"})

    threading.Thread(target=work, name="tailor", daemon=True).start()
    while True:
        event = events.get()
        yield json.dumps(event) + "\n"
        if event["type"] in ("done", "error"):
            return
