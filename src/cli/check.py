"""CLI — what is still missing before the first run, and how to fix each thing.

    python -m src.cli.check

Reads your files and the database; changes nothing and calls no paid service.
Exit code 0 when a run can start.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
OK, BAD, NOTE = "✓", "✗", "–"
LLM_KEYS = ("GROQ_API_KEY", "GEMINI_FREE_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY")

Line = tuple[str, str]


def _placeholders(node, path: str = "") -> list[str]:
    """Where a value of a loaded YAML file still says REPLACE_ME."""
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in _placeholders(v, f"{path}.{k}" if path else str(k))]
    if isinstance(node, list):
        return [p for i, v in enumerate(node, 1) for p in _placeholders(v, f"{path}[{i}]")]
    return [path] if isinstance(node, str) and "REPLACE_ME" in node else []


def _some(items: list[str], most: int = 6) -> str:
    return ", ".join(items[:most]) + (f" and {len(items) - most} more" if len(items) > most else "")


def check_env() -> list[Line]:
    if not (ROOT / ".env").is_file() and not os.environ.get("DATABASE_URL"):
        return [(BAD, "no .env: cp .env.example .env")]
    out: list[Line] = []
    keys = [k for k in LLM_KEYS if os.environ.get(k, "").strip()]
    out.append((OK, f"AI key: {', '.join(keys)}") if keys else
               (BAD, "no AI key: get a free one at https://console.groq.com/keys and put it in .env as GROQ_API_KEY"))
    telegram = [bool(os.environ.get(k, "").strip()) for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")]
    if all(telegram):
        out.append((OK, "Telegram is set up"))
    elif any(telegram):
        out.append((BAD, "Telegram is half set up: .env needs both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or neither"))
    else:
        out.append((NOTE, "Telegram is off (optional): matches show on the dashboard"))
    return out


def check_config() -> list[Line]:
    from src.config import LOCAL_CONFIG_PATH, settings

    if not LOCAL_CONFIG_PATH.is_file():
        return [(BAD, "no config/config.local.yaml, which holds your name and searches: "
                      "cp config/config.local.example.yaml config/config.local.yaml")]
    left = _placeholders(yaml.safe_load(LOCAL_CONFIG_PATH.read_text(encoding="utf-8")) or {})
    out: list[Line] = [(BAD, f"config/config.local.yaml still says REPLACE_ME at: {_some(left)}") if left else
                       (OK, f"settings of {settings.operator.full_name}")]
    for block, what in (("autoapply", "LinkedIn"), ("atsapply", "career sites")):
        c = settings.get(block) or {}
        if c.get("enabled"):
            out.append((NOTE, f"apply bot, {what}: ON, " + ("dry run (stops before Submit)" if c.get("dry_run", True)
                                                             else "and it SUBMITS applications")))
    return out


def check_profile() -> list[Line]:
    from src.config import settings

    path = ROOT / "master_profile.yaml"
    if not path.is_file():
        return [(BAD, "no master_profile.yaml: cp master_profile.example.yaml master_profile.yaml")]
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return [(BAD, f"master_profile.yaml can't be read: {' '.join(str(exc).split())[:200]}")]
    if left := _placeholders(raw):
        return [(BAD, f"master_profile.yaml still says REPLACE_ME at: {_some(left)}. Fill it in, or delete the line if it is optional")]
    from pydantic import ValidationError

    from src.state.master_profile import MasterProfile

    try:
        pm = MasterProfile.model_validate(raw)
    except ValidationError as exc:
        return [(BAD, f"master_profile.yaml, {'.'.join(map(str, e['loc'])) or 'whole file'}: {e['msg']}") for e in exc.errors()[:5]]
    out: list[Line] = [(OK, f"profile: {len(pm.work_experience)} jobs, {len(pm.projects)} projects")]
    if pm.personal.name.strip().lower() != str(settings.operator.full_name).strip().lower():
        out.append((BAD, "the name in master_profile.yaml and operator.full_name in config/config.local.yaml are different"))
    if not (ROOT / "master_profile.json").is_file() or (ROOT / "master_profile.json").stat().st_mtime < path.stat().st_mtime:
        out.append((BAD, "the profile isn't loaded since you last changed it: python -m src.cli.reparse"))
    template = ROOT / str(settings.endpoint.template_path)
    out.append((OK, "resume template") if template.is_file() else
               (BAD, "no resume template: python tools/personalize_template.py"))
    return out


def check_answers() -> list[Line]:
    """The answers for application forms: optional, so never something that stops a run."""
    from src.autofill.facts import ANSWERS_PATH, load_answers_file

    if not ANSWERS_PATH.is_file():
        return [(NOTE, "no data/ats_answers.yaml (only for form filling and the apply bots): "
                       "cp config/ats_answers.example.yaml data/ats_answers.yaml")]
    try:
        data = load_answers_file(ANSWERS_PATH)
    except yaml.YAMLError as exc:
        return [(BAD, f"data/ats_answers.yaml can't be read: {' '.join(str(exc).split())[:200]}")]
    values = [*(data.get("salary") or {}).values(),
              *(v.get("answer") if isinstance(v, dict) else v for v in (data.get("answers") or {}).values())]
    left = sum(v is None for v in values)
    return [(NOTE, f"data/ats_answers.yaml: {left} of {len(values)} answers are blank (only for form filling and the apply bots)")
            if left else (OK, "answers for application forms")]


def check_database() -> list[Line]:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url or "USER:PASSWORD@HOST" in url:
        return [(BAD, "no database: run ./scripts/setup.sh with Docker running, or put a Neon address in .env as DATABASE_URL")]
    try:
        import psycopg
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
        with psycopg.connect(re.sub(r"^postgresql\+\w+:", "postgresql:", url), connect_timeout=10) as con:
            if con.execute("select to_regclass('alembic_version')").fetchone()[0] is None:
                return [(BAD, "the database has no tables: alembic upgrade head")]
            row = con.execute("select version_num from alembic_version").fetchone()
        return [(OK, "database")] if row and row[0] == head else [(BAD, "the database is from an older version: alembic upgrade head")]
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, say so; never the address, it holds the password
        return [(BAD, f"can't reach the database in .env (DATABASE_URL): {type(exc).__name__}")]


def check_programs() -> list[Line]:
    out: list[Line] = []
    if sys.version_info[:2] not in ((3, 11), (3, 12)):
        out.append((BAD, f"Python {sys.version.split()[0]}: 3.11 or 3.12 is needed"))
    out.append((OK, "LibreOffice") if shutil.which("libreoffice") or shutil.which("soffice") else
               (BAD, "no LibreOffice, which makes the PDF: sudo apt install -y libreoffice-writer (macOS: brew install --cask libreoffice)"))
    return out


def main() -> int:
    import src.config  # noqa: F401 - loads .env

    lines = [*check_programs(), *check_env(), *check_config(), *check_database(), *check_profile(), *check_answers()]
    for mark, text in lines:
        print(f"  {mark} {text}")
    bad = sum(mark == BAD for mark, _ in lines)
    print(f"\n{bad} thing{'s' if bad != 1 else ''} left to do (✗). Run this again after: python -m src.cli.check" if bad else
          "\nAll set. Try it: python -m src.main --dry-run")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
