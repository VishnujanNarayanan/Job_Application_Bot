"""S3 render-cache orchestrator (Layer 6 / §7.2 + §6.2).

Checks the ``render_cache`` Postgres table for a valid (non-expired,
matching template version) cached render. On a hit, downloads from S3 and
returns bytes. On a miss, assembles the DOCX, converts to PDF if needed,
uploads to S3, records in ``render_cache``, and returns bytes.

S3 failure is non-fatal: if the upload fails, the file is served directly
without caching (degraded-but-functional per §7.5).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.aws.s3 import cache_get_bytes, cache_put
from src.config import older_style, settings
from src.endpoint.assembler import SECTIONS_LAYOUT, BOLD_JD_KEYWORDS, assemble_docx
from src.endpoint.pdf_convert import to_pdf
from src.endpoint.relocation import enabled as relocation_enabled
from src.endpoint.relocation import header_location_for
from src.llm.schemas import StoredSelection
from src.state.selection_compat import version_of
from src.resume_download import CONTENT_TYPES
from src.resume_style import profile_json
from src.resume_style import render as render_older
from src.state.models import AllJobs, Applied, RenderCache

log = structlog.get_logger(__name__)

_CONTENT_TYPES = CONTENT_TYPES
_ROOT = Path(__file__).resolve().parents[2]
#: Bumped when the frozen header or entry lines change format, so resumes cached
#: under an older selection's template hash re-render. h141: graduation year in
#: Education (#140), short dates and the freelance line (#141).
_HEADER_REVISION = "-h141"


def _cache_ttl_days() -> int:
    """How long a cached render stays valid.

    Read per call rather than frozen at import so the operator can retune it
    without a restart.

    This MUST match the S3 lifecycle rule on the ``{ext}_cache/`` prefixes. If
    the rule expires objects sooner, ``render_cache`` goes on claiming a hit
    for an object S3 has already deleted — the endpoint degrades gracefully by
    re-rendering, but the cache silently stops earning its keep.
    """
    return int(settings.endpoint.get("render_cache_ttl_days", 90))


class StaleSelectionError(RuntimeError):
    """A pre-pivot (v1) selection was requested.

    v1 rows reference bullet ids and a ``summary_id`` from the profile as it was
    before the Headless pivot, and they describe sections — a profile Summary, a
    Skills list — that the current template does not have. Rendering one would
    either crash on a missing bullet or silently produce a resume that is not the
    one the operator was notified about. Refusing is the honest outcome; the rows
    are kept as history (docs/PIVOT_V3.md D10), not as renderable artifacts.
    """


def render_version(selection: StoredSelection, header: str | None = None) -> str:
    """The render-cache version: template version plus any render-format revision.

    A change to how the assembler renders (not just which template it renders
    into) must also miss the cache, or resumes already in S3 keep serving the old
    format. Never contains ``_``: ``_check_render_cache`` reads the version back as
    the key's last ``_``-separated part.
    """
    rv = selection.template_version + _HEADER_REVISION
    if BOLD_JD_KEYWORDS:
        rv += "-kb1"
    if SECTIONS_LAYOUT:
        # Summary / Certifications / Work Experience / Projects (#375).
        # l3: each certification line ends with its link.
        rv += "-l3"
    if header:
        # The relocation line carries a city and a date (#134): a different line
        # is a different render, so a cached resume never shows a stale one.
        rv += "-rl" + hashlib.sha1(header.encode()).hexdigest()[:8]
    return rv


def cache_key_of(job_id: str, selection: StoredSelection, header: str | None = None) -> str:
    return f"{job_id}_{render_version(selection, header)}"


def header_for(job_id: str, db_session: Session) -> str | None:
    """The header relocation line for this job, or None to keep the profile location."""
    if not relocation_enabled():
        return None
    from sqlalchemy import select

    # Two columns, not the whole row with its embedding and parse (#201): the
    # bot asks for each résumé two or three times per application.
    job = db_session.execute(
        select(AllJobs.location, AllJobs.jd_text).where(AllJobs.job_id == job_id)).first()
    if job is None:
        return None
    def text(name: str) -> str | None:
        value = getattr(job, name, None)
        return value if isinstance(value, str) else None

    return header_location_for(text("location"), text("jd_text"))


def _load_selection(selection_json, job_id: str) -> StoredSelection:
    version = version_of(selection_json)
    if version == 1:
        raise StaleSelectionError(
            f"job {job_id} has a pre-pivot (v1) selection, which cannot be "
            "rendered against the current template"
        )
    return StoredSelection.model_validate(selection_json)


def _outdated(selection: StoredSelection) -> str | None:
    """Why a stored selection no longer fits the current profile and template, or None.

    A selection names bullets by id and records the template it was built for. A
    profile rewrite (#385 replaced every bullet) or a new template (#375) leaves the
    selections of jobs matched before it pointing at bullets that are gone, or laid
    out for a page that no longer exists: rendering them failed with "bullet ... is
    in the selection but not in the profile" (2026-12-23, every job matched before
    the #390 go-live)."""
    from src.builder.llm_call import _template_version
    from src.endpoint.assembler import _index_profile
    from src.scorer import grouped_lines

    if selection.template_version != _template_version():
        return "template"
    known = _index_profile(profile_json())
    for entry in selection.entries:
        for bid in entry.bullet_ids:
            if bid not in known and not grouped_lines.is_line(bid):
                return "bullets"
    return None


def _rebuilt(applied_row: Applied, job_id: str, db_session: Session, why: str) -> StoredSelection:
    """Build the job's selection again from its stored advert against the current
    profile, save it on the ``applied`` row, and return it.

    Only the selection (and the skills it shows) is replaced: the scores and the
    apply decision stay as they were made. A job with no usable stored parse has
    nothing to rebuild from and is stale (409)."""
    from src.state.master_profile import load_profile
    from src.tailor import build_applied, parsed_from_row, score_job

    job = db_session.get(AllJobs, job_id)
    parsed = parsed_from_row(job) if job is not None else None
    if parsed is None:
        raise StaleSelectionError(
            f"job {job_id}'s selection is outdated ({why}) and its advert has no stored parse to rebuild from")
    profile = load_profile(db_session)
    result = score_job(profile, job, parsed, ignore_applicants=True)
    built = build_applied(profile, job, parsed, result)
    if built is None:
        raise StaleSelectionError(f"job {job_id}'s selection is outdated ({why}) and could not be rebuilt")
    applied_row.selection_json = built.applied.selection_json
    applied_row.template_version = built.applied.template_version
    applied_row.resume_skills = built.applied.resume_skills
    db_session.commit()
    log.info("selection_rebuilt", job_id=job_id, reason=why)
    return StoredSelection.model_validate(applied_row.selection_json)


def current_selection(applied_row: Applied, job_id: str, db_session: Session) -> StoredSelection:
    """The job's stored selection, rebuilt first if it no longer fits the profile or template."""
    selection = _load_selection(applied_row.selection_json, job_id)
    why = _outdated(selection)
    return _rebuilt(applied_row, job_id, db_session, why) if why else selection


def get_or_build(
    job_id: str,
    ext: str,
    db_session: Session,
    *,
    use_cache: bool = True,
) -> tuple[bytes, str]:
    """Return ``(file_bytes, content_type)`` for the requested resume format.

    Checks render_cache → S3 → assemble on miss; falls back to serving
    without caching if S3 operations fail (§7.5 degraded mode).
    ``use_cache=False`` assembles every time and never touches S3 or
    ``render_cache``: the Telegram delivery (#99) sends the file itself.
    """
    if ext not in _CONTENT_TYPES:
        raise ValueError(f"Unsupported format: {ext!r}")

    # Look up the stored selection
    applied_row: Applied | None = db_session.get(Applied, job_id)
    if applied_row is None or applied_row.selection_json is None:
        raise KeyError(f"No selection found for job_id={job_id!r}")

    if applied_row.selection_json.get("style") == "older" and not older_style():
        db_session.commit()  # the other process reads the row, and builds its selection anew on it
        return render_older(job_id, ext, use_cache=use_cache), _CONTENT_TYPES[ext]

    selection = current_selection(applied_row, job_id, db_session)
    header = header_for(job_id, db_session)
    cache_key = cache_key_of(job_id, selection, header)

    # Check render_cache table for a valid hit
    s3_uri = _check_render_cache(db_session, cache_key, ext) if use_cache else None
    if s3_uri:
        data = cache_get_bytes(cache_key, ext)
        if data is not None:
            return data, _CONTENT_TYPES[ext]
        # Cache table entry exists but S3 object was deleted — fall through

    if not use_cache:
        data, _ = _assemble_and_cache(selection, cache_key, ext, db_session, cache=False, header=header)
        return data, _CONTENT_TYPES[ext]
    # Cache miss. One render per resume at a time (a LibreOffice run takes ~30 s): a second
    # request for the same file -- the Easy Apply bot's upload and the Downloads copy arrive
    # together -- waits for the first and is served from the cache it filled.
    with _render_lock(cache_key, ext):
        s3_uri = _check_render_cache(db_session, cache_key, ext)
        if s3_uri:
            data = cache_get_bytes(cache_key, ext)
            if data is not None:
                return data, _CONTENT_TYPES[ext]
        data, s3_uri = _assemble_and_cache(selection, cache_key, ext, db_session, cache=True,
                                           header=header)
    return data, _CONTENT_TYPES[ext]


_RENDER_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_RENDER_LOCKS_GUARD = threading.Lock()


def _render_lock(cache_key: str, ext: str) -> threading.Lock:
    with _RENDER_LOCKS_GUARD:
        return _RENDER_LOCKS.setdefault((cache_key, ext), threading.Lock())


def delivery() -> str:
    """How a match's resume reaches the operator (``prerender.delivery``):
    ``telegram`` attaches the PDF to the message (#99), ``s3`` sends
    presigned links (needs AWS)."""
    value = str(settings.prerender.get("delivery") or "telegram").strip().lower()
    if value not in ("telegram", "s3"):
        raise ValueError(f"prerender.delivery must be telegram or s3, got {value!r}")
    return value


def for_notification(job_id: str, db_session: Session) -> dict:
    """The resume arguments for ``send_match_notification``.

    ``telegram``: ``{"resume_pdf": bytes}``, rendered here with no S3 call.
    ``s3``: ``{"resume_urls": {...}}`` from :func:`prerender`, when
    ``prerender.enabled``. Best-effort either way: a render failure returns
    ``{}`` and the message goes out with the endpoint's links instead.
    """
    if delivery() == "s3":
        if not bool(settings.prerender.enabled):
            return {}
        return {"resume_urls": prerender(
            job_id, db_session, expires_seconds=int(settings.prerender.link_expiry_days) * 86400)}
    # The Easy Apply bot's runs (JOBBOT_CACHE_RENDERS=1) keep this render: the bot uploads the
    # same PDF minutes later, and the Downloads copy wants it too -- one render, not three.
    keep = os.environ.get("JOBBOT_CACHE_RENDERS") == "1"
    try:
        data, _ = get_or_build(job_id, "pdf", db_session, use_cache=keep)
    except Exception as exc:
        log.error("resume_attach_failed", job_id=job_id, error=str(exc), exc_info=True)
        return {}
    row = db_session.get(Applied, job_id) if db_session is not None else None
    if row is not None and (row.selection_json or {}).get("style") == "older":
        db_session.refresh(row)  # built by the other process: the message names the skills on that page
        return {"resume_pdf": data, "resume_skills": row.resume_skills}
    return {"resume_pdf": data}


def prerender(
    job_id: str,
    db_session: Session,
    *,
    formats: tuple[str, ...] = ("pdf", "docx"),
    expires_seconds: int,
) -> dict[str, str]:
    """Render a matched job's resume now and return presigned S3 URLs.

    Called by the pipeline (not the endpoint) so resume links work when the
    operator's laptop — and therefore the resume endpoint — is switched off.
    The render itself goes through ``get_or_build``, so it shares the cache,
    the assembler, the diff validation, and the ``render_cache`` bookkeeping;
    the only addition is presigning the resulting S3 object.

    This is the amendment to hard rule #8 ("render on demand, never store
    PDFs at build time"): the operator opted into build-time rendering so
    phone-triggered runs produce usable links. It stays a cache rather than a
    permanent pile — the ``{ext}_cache/`` prefix carries a 1-month S3
    lifecycle rule and ``render_cache`` carries a matching TTL.

    Best-effort per format: a failure to render or presign one format logs
    and is omitted from the result rather than raising, so a render problem
    can never cost the operator the notification itself.

    Returns ``{ext: presigned_url}`` for the formats that succeeded.
    """
    from src.aws.s3 import cache_presigned_url

    urls: dict[str, str] = {}
    for ext in formats:
        try:
            applied_row: Applied | None = db_session.get(Applied, job_id)
            if applied_row is None or applied_row.selection_json is None:
                log.warning("prerender_skipped", job_id=job_id, reason="no_selection")
                return urls

            get_or_build(job_id, ext, db_session)
            if (applied_row.selection_json or {}).get("style") == "older":
                return urls  # rendered elsewhere, under its own key: the endpoint's link serves it

            selection = _load_selection(applied_row.selection_json, job_id)
            url = cache_presigned_url(
                cache_key_of(job_id, selection, header_for(job_id, db_session)), ext, expires_seconds
            )
            if url:
                urls[ext] = url
        except Exception as exc:
            log.error(
                "prerender_failed", job_id=job_id, fmt=ext, error=str(exc), exc_info=True
            )

    log.info("prerendered", job_id=job_id, formats=sorted(urls))
    return urls


def _check_render_cache(
    session: Session, cache_key: str, ext: str
) -> str | None:
    """Return S3 URI from render_cache if valid and not expired."""
    row = session.get(RenderCache, f"{cache_key}_{ext}")
    if row is None:
        return None
    if row.expires_at and row.expires_at < datetime.now(timezone.utc):
        return None
    # Also check template version match
    tmpl_ver = cache_key.split("_")[-1] if "_" in cache_key else ""
    if row.template_version and row.template_version != tmpl_ver:
        return None
    return row.s3_uri


def _assemble_and_cache(
    selection: StoredSelection,
    cache_key: str,
    ext: str,
    session: Session,
    *,
    cache: bool = True,
    header: str | None = None,
) -> tuple[bytes, str | None]:
    """Assemble the DOCX (and convert to PDF), upload to S3, record in
    render_cache. ``cache=False`` skips the upload and the record."""
    template_path = _ROOT / settings.endpoint.template_path

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        docx_path = tmp / f"{cache_key}.docx"

        assemble_docx(
            selection=selection,
            profile_json_path=profile_json(),
            template_path=template_path,
            output_path=docx_path,
            header_location=header,
        )

        if ext == "pdf":
            # Conversion failure is already logged with full detail in
            # pdf_convert.to_pdf (stage=pdf_convert); just propagate so the
            # endpoint layer (app.py) can return 500. No re-log here — that
            # would double-count the same failure in CloudWatch.
            pdf_path = to_pdf(docx_path, tmp)
            serve_path = pdf_path
        else:
            serve_path = docx_path

        data = serve_path.read_bytes()

        # Upload to S3 (non-fatal on failure)
        s3_uri: str | None = None
        if not cache:
            log.info("resume_rendered", job_id=selection.job_id, fmt=ext, cache="off")
            return data, None
        try:
            s3_uri = cache_put(serve_path, cache_key, ext)
            _record_render_cache(session, cache_key, ext, render_version(selection, header), s3_uri, selection.job_id)
            session.commit()
        except Exception as exc:
            # s3.py:cache_put already logs s3_cache_failed with the raw error.
            # This is the degraded-mode signal: we serve the file uncached.
            log.warning("s3_cache_degraded", cache_key=cache_key, error=str(exc))

        log.info(
            "resume_rendered",
            job_id=selection.job_id,
            fmt=ext,
            cache="miss",
        )
        return data, s3_uri


def _record_render_cache(
    session: Session,
    cache_key: str,
    ext: str,
    template_version: str,
    s3_uri: str,
    job_id: str,
) -> None:
    pk = f"{cache_key}_{ext}"
    expires = datetime.now(timezone.utc) + timedelta(days=_cache_ttl_days())
    row = session.get(RenderCache, pk)
    if row is None:
        session.add(
            RenderCache(
                cache_key=pk,
                job_id=job_id,
                format=ext,
                template_version=template_version,
                s3_uri=s3_uri,
                expires_at=expires,
            )
        )
    else:
        row.s3_uri = s3_uri
        row.template_version = template_version
        row.expires_at = expires
