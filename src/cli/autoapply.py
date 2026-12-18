"""LinkedIn Easy Apply bot (src/autoapply).

    python -m src.cli.autoapply login            # open the Job Bot Edge on LinkedIn's login page (once)
    python -m src.cli.autoapply run [--live] [--force] [--no-pipeline]   # one run now
    python -m src.cli.autoapply loop             # on a daily rhythm in working hours (#252), while the laptop is on
    python -m src.cli.autoapply status           # today's count and the last outcomes
    python -m src.cli.autoapply suggest          # suggested answers for questions already waiting (#330)

``run`` is a dry run unless --live (or autoapply.dry_run: false): it fills the
Easy Apply form, stops before Submit, saves a screenshot and messages Telegram.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time

from src.autoapply import edge, rhythm, run as runner


def _login() -> int:
    edge.ensure_edge("https://www.linkedin.com/login")
    print("The Job Bot Edge is open on LinkedIn's login page. Log in there (with any verification),\n"
          "tick 'Remember me' if offered, then close nothing: the bot reuses this window.")
    return 0


def _status() -> int:
    state = runner.load_state()
    day = runner.now_local().strftime("%Y-%m-%d")
    if rhythm.enabled(runner.cfg()):
        print(rhythm.describe(rhythm.todays_plan(state, runner.now_local(), runner.cfg())))
    print(f"applied today: {runner.applied_today(state, day)}"
          f" | in window now: {runner.in_window()} | enabled: {bool(runner.cfg().enabled)}"
          f" | dry_run: {bool(runner.cfg().dry_run)} | Edge up: {edge.is_running()}")
    rows = sorted(((v.get("at", ""), k, v) for key in ("tried", "dry_tried") for k, v in state.get(key, {}).items()),
                  reverse=True)[:10]
    for at, job_id, v in rows:
        print(f"  {at[:16] or '?':16}  {v['status']:15} {v.get('company', '')[:24]:24} {v.get('role', '')[:40]}  {v.get('detail', '')[:60]}")
    return 0


def _wait_seconds(now=None, rng=random) -> float:
    """The rhythm loop's sleep: a random gap, cut short to just after a break or the
    day's start when that comes sooner."""
    c = runner.cfg()
    wait = rhythm.next_gap_seconds(c, rng)
    now = now or runner.now_local()
    until = rhythm.seconds_until_allowed(rhythm.todays_plan(runner.load_state(), now, c), now)
    if until is not None:
        wait = min(wait, until + rng.uniform(60, 300))
    return wait


def _loop() -> int:
    every = int(runner.cfg().every_minutes) * 60
    if rhythm.enabled(runner.cfg()):
        gap = rhythm._get(runner.cfg(), "gap_minutes", [20, 45])
        print(f"auto-apply loop: a daily rhythm (#252), runs {gap[0]}-{gap[1]} min apart, within "
              f"{runner.cfg().days} {runner.cfg().hours} {runner.cfg().timezone}; Ctrl+C to stop")
    else:
        print(f"auto-apply loop: every {every // 60} min, runs {runner.cfg().get('schedule') or ['fresh']} in turn, "
              f"{runner.cfg().days} {runner.cfg().hours} {runner.cfg().timezone}; Ctrl+C to stop")
    while True:
        try:
            result = runner.run_once()
            print(time.strftime("%H:%M"), json.dumps(result)[:300], flush=True)
            # A queued fresh run that stopped for the next search: that search at once, no gap,
            # its newer postings put ahead of the rest of the queue (2026-12-18).
            while result.get("yielded"):
                result = runner.run_once()
                print(time.strftime("%H:%M"), "(next fresh search)", json.dumps(result)[:300], flush=True)
            # The hourly run is done: the backlog it interrupted carries on at once.
            if result.get("mode") == "fresh" and runner.load_state().get("backlog_queue"):
                result = runner.run_once(mode="resume")
                print(time.strftime("%H:%M"), "(backlog resumed)", json.dumps(result)[:300], flush=True)
        except Exception as exc:  # noqa: BLE001 - the loop outlives one bad run
            print(time.strftime("%H:%M"), "run failed:", exc, flush=True)
        if rhythm.enabled(runner.cfg()):
            # A random gap (#252): no half-hour grid, different every time. A break or the
            # day's start ending sooner wakes it then, plus a few random minutes, so a
            # check made during a break does not sleep up to 45 min past its end.
            time.sleep(_wait_seconds())
        else:
            # Next slot on the half hour, plus up to 3 min of jitter so it isn't clockwork.
            time.sleep(every - (time.time() % every) + random.uniform(0, 180))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="src.cli.autoapply", description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("login", "run", "loop", "status", "suggest"))
    ap.add_argument("--live", action="store_true", help="really submit (default: dry run, per config)")
    ap.add_argument("--force", action="store_true", help="ignore working hours and the enabled switch")
    ap.add_argument("--no-pipeline", action="store_true", help="skip the search; use matches already built")
    args = ap.parse_args(argv)
    if args.command == "login":
        return _login()
    if args.command == "status":
        return _status()
    if args.command == "loop":
        return _loop()
    if args.command == "suggest":
        from src.autoapply import questions

        print(f"{questions.suggest_open()} waiting questions got a suggestion")
        return 0
    result = runner.run_once(dry_run=False if args.live else None, force=args.force,
                             pipeline=False if args.no_pipeline else None)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
