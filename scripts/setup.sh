#!/usr/bin/env bash
# First-time setup: installs everything, makes your three files, creates the database tables,
# then says what is left to do. Run it again once your files are filled in: it loads your profile and
# makes your resume template. Nothing you filled in is overwritten.
#
#   ./scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
LOCAL_URL="postgresql://postgres:postgres@localhost:5432/postgres"

say "1/4 Python packages (about 1.5 GB, several minutes the first time)"
if [ ! -x .venv/bin/python ]; then
  PY=""
  for v in python3.11 python3.12; do command -v "$v" >/dev/null && { PY=$v; break; }; done
  if [ -n "$PY" ]; then
    "$PY" -m venv .venv
  elif command -v uv >/dev/null; then
    uv venv --seed --python 3.11 .venv     # downloads Python 3.11 by itself
  else
    echo "Python 3.11 or 3.12 is needed (newer ones don't work yet). The easiest way to get it:"
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "Then open a new terminal and run this script again."
    exit 1
  fi
fi
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt

say "2/4 Your files"
copy() { if [ -e "$2" ]; then echo "kept    $2"; else cp "$1" "$2"; echo "created $2"; fi; }
copy .env.example .env
copy config/config.local.example.yaml config/config.local.yaml
copy master_profile.example.yaml master_profile.yaml

say "3/4 Database"
if grep -qE '^DATABASE_URL=postgresql://USER:PASSWORD@HOST' .env; then
  if ! docker info >/dev/null 2>&1; then
    echo "No database yet, and Docker isn't running. Do one of these, then run this script again:"
    echo "  - start Docker, and a local database is made for you; or"
    echo "  - make a free database at https://neon.tech and paste its address into .env as DATABASE_URL"
    exit 1
  fi
  if docker container inspect jobbot-db >/dev/null 2>&1; then
    echo "A Docker container named jobbot-db already exists. Put its address into .env as DATABASE_URL, then run this again."
    exit 1
  fi
  docker run -d --name jobbot-db --restart unless-stopped -p 127.0.0.1:5432:5432 \
    -v jobbot-db:/var/lib/postgresql/data -e POSTGRES_PASSWORD=postgres pgvector/pgvector:pg16 >/dev/null
  .venv/bin/python - "$LOCAL_URL" <<'PY'
import pathlib, re, sys
env = pathlib.Path(".env")
env.write_text(re.sub(r"(?m)^DATABASE_URL=.*$", lambda _: "DATABASE_URL=" + sys.argv[1], env.read_text(), count=1))
PY
  echo "started a local database (Docker container jobbot-db)"
  for _ in $(seq 60); do docker exec jobbot-db pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
fi
.venv/bin/alembic upgrade head 2>&1 | tail -1
echo "tables are ready"

say "4/4 Your profile"
if grep -vE '^[[:space:]]*#' master_profile.yaml | grep -q REPLACE_ME || grep -vE '^[[:space:]]*#' config/config.local.yaml | grep -q REPLACE_ME; then
  echo "not filled in yet: do what the list below says, then run this script again"
else
  .venv/bin/python -m src.cli.reparse
  template="$(.venv/bin/python -c 'from src.config import settings; print(settings.endpoint.template_path)')"
  [ -f "$template" ] || .venv/bin/python tools/personalize_template.py
fi

say "What is left"
.venv/bin/python -m src.cli.check || true
