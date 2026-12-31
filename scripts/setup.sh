#!/usr/bin/env bash
# First-time setup: installs everything, makes your three files, creates the database tables,
# then says what is left to do. Run it again once your files are filled in: it loads your profile and
# makes your resume template. Nothing you filled in is overwritten.
#
#   ./scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
# yes? asks before anything outside this folder is installed. With no terminal, the answer is no.
yes() { [ -t 0 ] || [ "${JOBBOT_YES:-}" = 1 ] || return 1; [ "${JOBBOT_YES:-}" = 1 ] && return 0; read -rp "$1 [y/N] " a; [[ "$a" == [yY]* ]]; }
export PATH="$PATH:$HOME/.local/bin"
# Another name or port for the local database, if these are taken: JOBBOT_DB_PORT=5433 ./scripts/setup.sh
DB="${JOBBOT_DB_NAME:-jobbot-db}"; PORT="${JOBBOT_DB_PORT:-5432}"
LOCAL_URL="postgresql://postgres:postgres@localhost:$PORT/postgres"

if ! command -v libreoffice >/dev/null && ! command -v soffice >/dev/null; then
  say "LibreOffice (makes the PDF of your resume)"
  if command -v apt-get >/dev/null && yes "Install it now? It asks for your computer's password."; then
    SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo
    $SUDO apt-get update -qq && $SUDO apt-get install -y -qq --no-install-recommends libreoffice-writer >/dev/null
  elif command -v brew >/dev/null && yes "Install it now?"; then
    brew install --cask libreoffice
  else
    echo "not installed; the list at the end says how"
  fi
fi

say "1/4 Python packages (about 1.5 GB, several minutes the first time)"
if [ ! -x .venv/bin/python ]; then
  PY=""
  for v in python3.11 python3.12; do "$v" -c 'import ensurepip, venv' 2>/dev/null && { PY=$v; break; }; done
  if [ -z "$PY" ] && ! command -v uv >/dev/null && yes "Python 3.11 is needed. Install uv (astral.sh), which brings it?"; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
  fi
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
.venv/bin/python -m pip --version >/dev/null 2>&1 || .venv/bin/python -m ensurepip >/dev/null
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt

say "2/4 Your files"
copy() { if [ -e "$2" ]; then echo "kept    $2"; else cp "$1" "$2"; echo "created $2"; fi; }
copy .env.example .env
copy config/config.local.example.yaml config/config.local.yaml
copy master_profile.example.yaml master_profile.yaml
mkdir -p data
copy config/ats_answers.example.yaml data/ats_answers.yaml

say "3/4 Database"
if grep -qE '^DATABASE_URL=postgresql://USER:PASSWORD@HOST' .env; then
  if ! docker info >/dev/null 2>&1; then
    echo "No database yet, and Docker isn't running. Do one of these, then run this script again:"
    echo "  - start Docker, and a local database is made for you; or"
    echo "  - make a free database at https://neon.tech and paste its address into .env as DATABASE_URL"
    exit 1
  fi
  if docker container inspect "$DB" >/dev/null 2>&1; then
    echo "A Docker container named $DB already exists. Put its address into .env as DATABASE_URL, then run this again."
    exit 1
  fi
  if ! docker run -d --name "$DB" --restart unless-stopped -p "127.0.0.1:$PORT:5432" \
    -v "$DB:/var/lib/postgresql/data" -e POSTGRES_PASSWORD=postgres pgvector/pgvector:pg16 >/dev/null; then
    docker rm "$DB" >/dev/null 2>&1 || true
    echo "The database didn't start (the reason is above). If port $PORT is taken: JOBBOT_DB_PORT=5433 ./scripts/setup.sh"
    exit 1
  fi
  .venv/bin/python - "$LOCAL_URL" <<'PY'
import pathlib, re, sys
env = pathlib.Path(".env")
env.write_text(re.sub(r"(?m)^DATABASE_URL=.*$", lambda _: "DATABASE_URL=" + sys.argv[1], env.read_text(), count=1))
PY
  echo "started a local database (Docker container $DB)"
  for _ in $(seq 60); do docker exec "$DB" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
fi
if ! out="$(.venv/bin/alembic upgrade head 2>&1)"; then
  printf '%s\n' "$out" | grep -vE '://' | tail -2
  echo "Can't set up the database. With Docker: start Docker, then: docker start $DB. With Neon: check DATABASE_URL in .env."
  exit 1
fi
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
