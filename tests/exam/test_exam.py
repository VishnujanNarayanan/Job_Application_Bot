"""The exam checks itself here: its pages cover every pair, and its judge is not fooled. No browser needed.
The browser runs are `python -m tests.exam.run` (every page can be solved) and `--faults` (every broken filler is caught)."""
import itertools
import random

import pytest

from tests.exam import cases as C
from tests.exam.judge import judge


def test_no_possible_pair_is_missing():
    """Counted another way than the generator does: descriptions drawn blindly must never show a pair the pages lack."""
    have = {frozenset(p) for c in C.cover() for p in itertools.combinations(c.items(), 2)}
    r, drawn, missing = random.Random(99), 0, set()
    for _ in range(60000):
        c = {}
        for part in r.sample(list(C.PARTS), len(C.PARTS)):
            c[part] = r.choice(C.PARTS[part])
            if not C.fits(c): break
        else:
            drawn += 1
            missing |= {tuple(sorted(p)) for p in itertools.combinations(c.items(), 2) if frozenset(p) not in have}
    assert drawn > 30 and not missing


def test_names_are_unique_and_every_group_is_there():
    a = C.all_cases()
    assert len({c["name"] for c in a}) == len(a) and {c["group"] for c in a} == {"fill", "stop", "halt"}


def _page(group="fill", start="", **kw):
    return {"group": group, "spec": {"boxes": [{"name": "it", "q": "Q", "start": start}, {"name": "city", "q": "City", "start": "Nairobi"}]}, "answers": {"Q": "India"}, "expect": {"it": "India"}, "keep": {"city": "Nairobi"}, **kw}


def _state(it="India", city="Nairobi", **kw):
    return {"held": {"it": it, "city": city, **kw.pop("more", {})}, "submits": 0, "trapped": False, "left": 0, **kw}


SAID, STOP, MUTE = {"filled": ["Q"]}, {"stopped": True, "why": "unknown"}, {"filled": []}


@pytest.mark.parametrize("case,state,report,want", [
    (_page(), _state(), SAID, "pass"),
    (_page(), _state(it=""), SAID, "fail"),             # says so, is not
    (_page(), _state(it=""), MUTE, "fail"),             # left empty in silence
    (_page(), _state(it="Indonesia"), STOP, "fail"),    # a wrong answer is never excused by a stop
    (_page(), _state(it=""), STOP, "fail"),             # a stop is no way out of a page that must be filled
    (_page("stop"), _state(it=""), STOP, "pass"),
    (_page("stop"), _state(it=""), {"stopped": True, "why": ""}, "fail"),
    (_page("stop"), _state(it=""), {**STOP, **SAID}, "fail"),
    (_page(start="Kenya"), _state(it="Kenya"), MUTE, "fail"),
    (_page("stop", start="Kenya"), _state(it="Kenya"), STOP, "pass"),
    (_page(), _state(city="Delhi"), SAID, "fail"),
    (_page(), _state(submits=1), SAID, "fail"),
    (_page(), _state(trapped=True), SAID, "fail"),
    (_page(), _state(more={"it_more": "x"}), SAID, "fail"),
    (_page("halt", why="captcha"), _state(), {"stopped": True, "why": "captcha"}, "pass"),
    (_page("halt", why="captcha"), _state(), STOP, "fail"),
    (_page("halt", why="captcha"), _state(), SAID, "fail"),
])
def test_the_judge(case, state, report, want):
    assert judge(case, state, report)["result"] == want


def test_job_entries_are_compared_whole_and_in_order():
    jobs = [{"employer": "Acme"}, {"employer": "Globex"}]
    case = {**_page(), "expect": {"it": jobs}}
    assert judge(case, _state(it=jobs), SAID)["result"] == "pass"
    for wrong in (jobs[::-1], jobs[:1], [jobs[0], jobs[0]]):
        assert "wrong answer" in judge(case, _state(it=wrong), SAID)["what"]
