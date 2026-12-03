#!/usr/bin/env bash
# Keeps the local mirror of Neon current while the laptop is on (#201).
#
#   scripts/mirror-refresh.sh --background   # from the bot's start script: detach and return
#   scripts/mirror-refresh.sh                # in the foreground (Ctrl+C stops it)
#
# Every MIRROR_REFRESH_HOURS (default 3) it runs `python -m src.cli.mirror sync`:
# push writes made on the mirror while Neon was unreachable, then pull what
# changed on Neon (hashes plus changed rows; ~1 MB of Neon transfer when little
# changed). While writes are waiting for Neon it tries every 15 minutes instead.
# Each refresh appends one line to data/logs/mirror-refresh.log. It skips quietly
# when MIRROR_DATABASE_URL is unset, the mirror isn't seeded, Neon doesn't answer
# or its transfer guard says stop. One copy only (a lock), so running this again
# is harmless.
cd "$(dirname "$0")/.." || exit 0
if [ "${1:-}" = "--background" ]; then
  setsid -f "$0" </dev/null >/dev/null 2>&1
  exit 0
fi
mkdir -p data/logs
LOG=data/logs/mirror-refresh.log
exec 9>data/mirror-refresh.lock
flock -n 9 || exit 0
HOURS=${MIRROR_REFRESH_HOURS:-3}
while true; do
  .venv/bin/python -m src.cli.mirror sync >> "$LOG" 2>&1
  if [ $? -eq 3 ]; then sleep 900; else sleep "$((HOURS * 3600))"; fi
done
