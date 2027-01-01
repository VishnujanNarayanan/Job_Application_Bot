"""Lists of thousands, of which the site sends a part at a time and never more than 500: towns, pin codes, colleges (#444)."""
import time

import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

TOWNS = [f"{a}{b}am {c}, State {(i + c) % 30}" for i, (a, b) in enumerate((a, b) for a in "ABCDEFGHIJ" for b in "aeiou") for c in range(60)]
TOWNS += ["Kochi, Kerala", "Kochi, Bihar", "Kochipet, Tamil Nadu"]
PINS = [f"{110001 + i}, Town {i}, Delhi" for i in range(3000)] + ["682301, Thiruvankulam, Kerala"]

SCHOOLS = ["No Selection"] + [f"Academy {i} of Learning" for i in range(700)] + ["University Of Example And Sample Studies Newtown", "University of Examples"]  # the list adds the town


def part_list(rows: list[str], rest: bool) -> str:
    """rest: what does not fit what is typed follows after what does, as some sites have it."""
    return f"""<!doctype html><main><p><label for=b>Place *</label></p><input id=b role=combobox aria-required=true aria-expanded=false autocomplete=off style="width:300px">
<div id=l role=listbox style="display:none;position:absolute;background:#fff;width:300px;height:260px;overflow:auto;z-index:5"></div></main><script>
const N = {rows!r}, STEP = 28, MOST = 500; let have = STEP, held = '', late = 0; window.typed = [];
const found = () => {{ const q = b.value === held ? '' : b.value.toLowerCase(); if (!q) return N; const m = N.filter(n => n.toLowerCase().startsWith(q)); return {'m.length ? m.concat(N.filter(n => !m.includes(n))) : []' if rest else 'm'}; }};
const draw = () => {{ l.innerHTML = found().slice(0, have).map(n => `<div role=option style="height:30px;cursor:pointer">${{n}}</div>`).join(''); }};
const open_ = o => {{ l.style.display = o ? 'block' : 'none'; b.setAttribute('aria-expanded', o); }};
b.onclick = () => {{ have = STEP; draw(); open_(true); }};
b.oninput = () => {{ typed.push(b.value); clearTimeout(late); late = setTimeout(() => {{ have = {'MOST' if rest else 'STEP'}; l.scrollTop = 0; draw(); open_(true); }}, 200); }};
b.onblur = () => setTimeout(() => {{ open_(false); b.value = held; }}, 150);
l.onmousedown = e => e.preventDefault();
l.onscroll = () => {{ if (have < MOST && l.scrollTop + l.clientHeight > l.scrollHeight - 5) setTimeout(() => {{ have = Math.min(MOST, have + STEP); draw(); }}, 200); }};
l.onclick = e => {{ const o = e.target.closest('[role=option]'); if (o) {{ held = b.value = o.innerText; open_(false); }} }};
b.onkeydown = e => {{ if (e.key == 'Escape') open_(false); }};
</script>"""


@pytest.mark.parametrize("rest", [False, True])
@pytest.mark.parametrize("rows, saved, right, few", [(SCHOOLS, "University of Example and Sample Studies", "University Of Example And Sample Studies Newtown", 1), (TOWNS, "Kochi", "Kochi, Kerala", 3), (PINS, "682301", "682301, Thiruvankulam, Kerala", 1)])
def test_the_answer_is_found_where_only_a_part_is_sent(page, rest, rows, saved, right, few):
    from src.atsapply.forms.fill import Form
    page.set_content(part_list(rows, rest))
    seen, t = [], time.time()
    f = Form(page, lambda q, k, o, b: seen.append(o) or next((x for x in o if x == right), None))
    f.saved = lambda q, b: saved
    got = f.page()
    assert page.input_value("#b") == right, got
    assert right in seen[0] and len(seen[0]) <= few  # those of that name, not the first 500 of all
    assert time.time() - t < 25
    f.close()


def test_a_short_list_that_is_all_there_is_not_typed_into(page):
    from src.atsapply.forms.fill import Form
    page.set_content(part_list(TOWNS[:12], False))
    seen, asked = [], []
    f = Form(page, lambda q, k, o, b: seen.append(o) or TOWNS[5])
    f.saved = lambda q, b: asked.append(q) or TOWNS[5]
    f.page()
    assert seen[0] == TOWNS[:12] and not asked and page.input_value("#b") == TOWNS[5]
    f.close()
