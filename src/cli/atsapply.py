"""ATS auto-apply bot (src/atsapply, #290): company career sites, in its own Edge.

    python -m src.cli.atsapply open                   # start the ATS bot's Edge (its own profile, minimised)
    python -m src.cli.atsapply run [--live] [--job ID] [--limit N]   # apply to the queue now
    python -m src.cli.atsapply loop                   # non-stop while the laptop is on
    python -m src.cli.atsapply queue                  # what it would apply to next
    python -m src.cli.atsapply status                 # the last outcomes

``run`` is a dry run unless --live (or atsapply.dry_run: false): it fills the
form, stops before Submit, saves a screenshot and messages Telegram.
"""

from __future__ import annotations

import argparse
import json
import sys

from src.atsapply import run as runner


def _status() -> int:
    state = runner.load_state()
    c = runner.cfg()
    print(f"enabled: {bool(c.enabled)} | dry_run: {bool(c.dry_run)} | sites: {list(c.get('sites') or [])}"
          f" | waiting for answers: {len(state.get('waiting', {}))}")
    for day, v in sorted(state.get("days", {}).items())[-3:]:
        print(f"  {day}: applied {v.get('applied', 0)}")
    rows = sorted(((v.get("last") or v.get("at", ""), k, v) for key in ("tried", "dry_tried")
                   for k, v in state.get(key, {}).items()), reverse=True)[:15]
    for at, job_id, v in rows:
        print(f"  {at[:16] or '?':16}  {v['status']:11} {v.get('company', '')[:24]:24} {v.get('role', '')[:40]}  {v.get('detail', '')[:60]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m src.cli.atsapply")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("open")
    r = sub.add_parser("run")
    r.add_argument("--live", action="store_true", help="really submit (otherwise atsapply.dry_run decides)")
    r.add_argument("--job", help="apply to this job id only")
    r.add_argument("--limit", type=int, default=0, help="stop after this many jobs")
    sub.add_parser("loop")
    sub.add_parser("queue")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "open":
        from src.autoapply import edge

        runner.use_ats_edge()
        edge.ensure_edge()
        print("The ATS bot's Edge is running (its own profile and port, minimised).")
        return 0
    if a.cmd == "run":
        result = runner.run_once(dry_run=False if a.live else None, force=True, job_id=a.job, limit=a.limit)
        print(json.dumps(result, indent=1))
        return 0
    if a.cmd == "loop":
        print(f"ATS auto-apply loop: sites {list(runner.cfg().get('sites') or [])}, non-stop; Ctrl+C to stop", flush=True)
        runner.loop()
        return 0
    if a.cmd == "queue":
        state = runner.load_state()
        for j in runner.queue(state, bool(runner.cfg().dry_run)):
            print(f"{j['job_id']:45} {j['company'][:24]:24} {j['role'][:40]:40} {j['apply_url']}")
        return 0
    return _status()


if __name__ == "__main__":
    sys.exit(main())
