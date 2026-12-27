"""Two résumé styles (#435; operator, 2026-12-27): the new one for target jobs, the older one for the others.

The older style is the page and the bullets from before the 2026-12-22 redesign: another template, another
profile and a few other settings (``older_style`` in config/config.yaml). Those are read once per process, all
over the scorer and the assembler, so an older-style résumé is built in a process of its own
(``python -m src.resume_style``) and the two can never mix.

The style is chosen once, when the job is matched, and kept in its stored selection: every later copy of that
job's résumé is the same one.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import structlog

from src.config import older_style, settings

log = structlog.get_logger(__name__)

ROOT = Path(__file__).resolve().parents[1]
OLDER_PROFILE = ROOT / "master_profile_older.json"


def profile_json() -> Path:
    """The profile this process builds from."""
    return OLDER_PROFILE if older_style() else ROOT / "master_profile.json"


def available() -> bool:
    """The older style's files are here (they are personal, so not in the repository)."""
    older = settings.get("older_style")
    template = older and older.config.endpoint.template_path
    return bool(template) and OLDER_PROFILE.is_file() and (ROOT / str(template)).is_file()


def style_for(role: str | None, advert: str | None) -> str:
    """"new" for a target job, "older" for any other one that is still applied to."""
    if older_style():
        return "older"
    older = settings.get("older_style")
    if not older or not bool(older.get("enabled", False)):
        return "new"
    from src.target_jobs import kind

    if kind(role, advert, settings.target_jobs):
        return "new"
    if not available():
        log.warning("older_style_missing")
        return "new"
    return "older"


def render(job_id: str, ext: str, *, use_cache: bool = True, timeout: float = 240) -> bytes:
    """The older-style résumé, from its own process. Raises when it could not be built."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"resume.{ext}"
        done = subprocess.run(
            [sys.executable, "-m", "src.resume_style", job_id, ext, str(out), "cache" if use_cache else "no-cache"],
            cwd=ROOT, env={**os.environ, "JOBBOT_RESUME_STYLE": "older"}, capture_output=True, text=True, timeout=timeout)
        if done.returncode or not out.is_file():
            raise RuntimeError(f"older-style resume of {job_id} failed: {done.stderr.strip()[-400:]}")
        return out.read_bytes()


def main(argv: list[str]) -> int:
    from src.endpoint.cache import get_or_build
    from src.state.db import session_scope

    job_id, ext, out, cache = argv
    with session_scope() as session:
        data, _ = get_or_build(job_id, ext, session, use_cache=cache == "cache")
    Path(out).write_bytes(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
