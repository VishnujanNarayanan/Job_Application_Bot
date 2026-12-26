"""The Easy Apply bot's daily rhythm (#252): no two days alike.

A fixed pattern repeated every day (a run on every half hour from 09:00 to 18:00,
applications back to back, the same volume) is one of the plainest signs of
automation. Each morning a plan is drawn for the day and kept in the bot's state
(a restart keeps it):

- a start between ~09:00 and ~10:30 and an end between ~16:30 and ~18:00;
- a lunch-length break and one or two short ones;
- the day's cap, drawn from a range (never above ``max_per_day``); now and then a
  light day (a smaller cap) or, if configured, a day off.

Within the day, runs come at random gaps (no half-hour grid); the fresh search runs
roughly hourly and always looks back to the previous fresh search (plus a margin), so a
break or a long gap misses no posting. Applications in a run are spaced by a random
pause, and matches with close scores are taken in random order.

Settings: ``autoapply.rhythm`` in config.yaml.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from typing import Any

#: plans kept in the state file, newest days
KEEP_DAYS = 14


def _get(c: Any, key: str, default: Any) -> Any:
    r = c.get("rhythm") or {}
    v = r.get(key) if hasattr(r, "get") else None
    return default if v is None else v


def enabled(c: Any) -> bool:
    return bool(_get(c, "enabled", False))


def _hm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def _fmt(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60:02d}:{m % 60:02d}"


def _between(rng: random.Random, span: list) -> float:
    lo, hi = (float(x) for x in span)
    return rng.uniform(lo, hi)


def make_plan(day: date, c: Any, rng: random.Random | None = None) -> dict:
    """The day's plan: start, end, breaks, cap and kind ("normal", "light" or "off")."""
    rng = rng or random.Random()
    max_cap = int(c.get("max_per_day") or 0)
    if rng.random() < float(_get(c, "day_off_chance", 0.0)):
        return {"day": day.isoformat(), "kind": "off", "start": None, "end": None, "breaks": [], "cap": 0}
    start = _between(rng, [_hm(x) for x in _get(c, "start", ["09:00", "10:30"])])
    end = _between(rng, [_hm(x) for x in _get(c, "end", ["16:30", "18:00"])])
    breaks: list[list[float]] = []
    lunch_at = _between(rng, [_hm(x) for x in _get(c, "lunch", ["12:30", "14:00"])])
    breaks.append([lunch_at, lunch_at + _between(rng, _get(c, "lunch_minutes", [40, 75]))])
    lo_n, hi_n = (int(x) for x in _get(c, "extra_breaks", [1, 2]))
    for _ in range(rng.randint(lo_n, hi_n)):
        length = _between(rng, _get(c, "extra_break_minutes", [25, 45]))
        for _try in range(20):  # somewhere in the working day, clear of the other breaks
            at = rng.uniform(start + 60, max(start + 61, end - 60 - length))
            if all(at + length + 20 < b0 or at > b1 + 20 for b0, b1 in breaks):
                breaks.append([at, at + length])
                break
    breaks.sort()
    lo_c, hi_c = (int(x) for x in _get(c, "daily_cap", [max_cap or 30, max_cap or 30]))
    cap = rng.randint(lo_c, hi_c)
    kind = "normal"
    if rng.random() < float(_get(c, "light_day_chance", 0.0)):
        cap, kind = max(1, round(cap * rng.uniform(0.4, 0.6))), "light"
    if max_cap:
        cap = min(cap, max_cap)
    return {"day": day.isoformat(), "kind": kind, "start": _fmt(start), "end": _fmt(end),
            "breaks": [[_fmt(a), _fmt(b)] for a, b in breaks], "cap": cap}


def todays_plan(state: dict, now: datetime, c: Any) -> dict:
    """Today's plan from the state, drawn (and stored) on the day's first look."""
    plans = state.setdefault("plans", {})
    day = now.date().isoformat()
    if day not in plans:
        plans[day] = make_plan(now.date(), c)
        for old in sorted(plans)[:-KEEP_DAYS]:
            plans.pop(old, None)
    return plans[day]


def allowed(plan: dict, now: datetime) -> tuple[bool, str]:
    """(may run now, why not)."""
    if plan.get("kind") == "off":
        return False, "a day off (today's plan)"
    m = now.hour * 60 + now.minute
    if m < _hm(plan["start"]):
        return False, f"before today's start ({plan['start']})"
    if m >= _hm(plan["end"]):
        return False, f"after today's end ({plan['end']})"
    for a, b in plan.get("breaks", []):
        if _hm(a) <= m < _hm(b):
            return False, f"on a break until {b}"
    return True, ""


def seconds_until_allowed(plan: dict, now: datetime) -> float | None:
    """Seconds until a break or today's start ends, when the loop is waiting for one;
    None when it may run now, or nothing opens again today (after the end, a day off)."""
    if plan.get("kind") == "off":
        return None
    m = now.hour * 60 + now.minute + now.second / 60
    opens = None
    if m < _hm(plan["start"]):
        opens = _hm(plan["start"])
    else:
        opens = next((_hm(b) for a, b in plan.get("breaks", []) if _hm(a) <= m < _hm(b)), None)
    if opens is None or opens >= _hm(plan["end"]):
        return None
    return (opens - m) * 60


def next_gap_seconds(c: Any, rng: random.Random | None = None) -> float:
    """How long the loop waits before its next look: a random gap, never a grid."""
    return (rng or random).uniform(*(float(x) * 60 for x in _get(c, "gap_minutes", [20, 45])))


def fresh_due(state: dict, now: datetime, c: Any) -> bool:
    """A fresh (newest postings) search is due: none yet today, or the last one is old enough.
    The interval is drawn once per fresh search, so it varies too."""
    last = state.get("last_fresh")
    if not last:
        return True
    return now >= datetime.fromisoformat(last) + timedelta(minutes=float(state.get("fresh_every") or 60))


def next_fresh_at(state: dict, c: Any) -> float | None:
    """When the next fresh search is due, as a timestamp (a backlog run yields to it)."""
    last = state.get("last_fresh")
    if not last:
        return None
    return (datetime.fromisoformat(last) + timedelta(minutes=float(state.get("fresh_every") or 60))).timestamp()


def fresh_window_seconds(state: dict, now: datetime, c: Any) -> int:
    """How far back a fresh search looks: back to the previous fresh search plus a margin,
    never under the configured minimum, so breaks and long gaps miss no posting."""
    base = int(c.get("posted_within_minutes", 60)) * 60
    last = state.get("last_fresh")
    if not last:
        # The day's first: back to the end of yesterday's runs, as far as LinkedIn's filter is sensible.
        return max(base, int(_get(c, "first_fresh_window_minutes", 240)) * 60)
    since = (now - datetime.fromisoformat(last)).total_seconds() + float(_get(c, "fresh_margin_minutes", 10)) * 60
    return int(min(max(base, since), float(_get(c, "max_fresh_window_minutes", 240)) * 60))


def fresh_started(state: dict, now: datetime, c: Any, rng: random.Random | None = None) -> None:
    """Note a fresh search starting now, and draw when the next one is due."""
    state["last_fresh"] = now.isoformat()
    state["fresh_every"] = round(_between(rng or random.Random(), _get(c, "fresh_every_minutes", [50, 70])), 1)


def next_term(state: dict, now: datetime, c: Any) -> tuple[str, int] | None:
    """The other target role this fresh run searches too (``autoapply.fresh_terms``), and how far back:
    the one searched longest ago, back to its own last search, so its turn misses no posting. "data
    engineer" alone does not hold a day's worth of relevant jobs (#434)."""
    terms = [str(t) for t in (c.get("fresh_terms") or [])]
    if not terms:
        return None
    last = state.get("term_searches") or {}
    term = min(terms, key=lambda t: last.get(t) or "")
    most = float(_get(c, "fresh_terms_max_window_minutes", 960)) * 60
    if not last.get(term):
        return term, int(min(most, float(_get(c, "first_fresh_window_minutes", 240)) * 60))
    since = (now - datetime.fromisoformat(last[term])).total_seconds() + float(_get(c, "fresh_margin_minutes", 10)) * 60
    return term, int(min(max(int(c.get("posted_within_minutes", 60)) * 60, since), most))


def term_searched(state: dict, term: str, now: datetime) -> None:
    state.setdefault("term_searches", {})[term] = now.isoformat()


def shuffle_close_scores(jobs: list[dict], c: Any, rng: random.Random | None = None) -> list[dict]:
    """Best first, but matches whose scores are close (within ``score_band``) in random order."""
    rng = rng or random.Random()
    band = float(_get(c, "score_band", 0.05)) or 0.05
    keyed = [(-int(float(j.get("score") or 0) / band), rng.random(), j) for j in jobs]
    return [j for *_k, j in sorted(keyed, key=lambda t: (t[0], t[1]))]


def pause_between_seconds(c: Any, rng: random.Random | None = None) -> float:
    """A random pause between two applications in one run."""
    return (rng or random).uniform(*(float(x) for x in _get(c, "pause_between_seconds", [60, 300])))


def describe(plan: dict) -> str:
    if plan.get("kind") == "off":
        return "today: a day off"
    breaks = ", ".join(f"{a}-{b}" for a, b in plan.get("breaks", [])) or "none"
    light = " (a light day)" if plan.get("kind") == "light" else ""
    return f"today{light}: {plan['start']}-{plan['end']}, breaks {breaks}, up to {plan['cap']} applications"


__all__ = ["make_plan", "todays_plan", "allowed", "seconds_until_allowed", "next_gap_seconds", "fresh_due", "next_fresh_at",
           "fresh_window_seconds", "fresh_started", "next_term", "term_searched", "shuffle_close_scores", "pause_between_seconds",
           "describe", "enabled"]
