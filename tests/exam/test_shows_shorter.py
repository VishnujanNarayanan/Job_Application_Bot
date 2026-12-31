"""A list that keeps only the first part of the option that was pressed: "682301" of "682301, Kochi, Kerala" (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

ROWS = [f"{682000 + i}, Kochi, Kerala" for i in range(1, 20)] + ["682301, Kochi, Kerala"]
FORM = f"""<!doctype html><main><p><label for=b>Pin Code *</label></p><input id=b role=combobox aria-required=true aria-expanded=false autocomplete=off>
<div id=l role=listbox style="display:none;position:absolute;background:#fff;width:300px"></div></main><script>
const N = {ROWS!r}; let held = ''; window.picks = 0;
const show = o => {{ l.style.display = o ? 'block' : 'none'; b.setAttribute('aria-expanded', o); }};
const draw = q => {{ l.innerHTML = N.filter(n => n.startsWith(q)).map(n => `<div role=option style="height:22px;cursor:pointer">${{n}}</div>`).join(''); }};
b.onclick = () => {{ draw(b.value); show(true); }}; b.oninput = () => {{ draw(b.value); show(true); }};
b.onblur = () => setTimeout(() => {{ show(false); b.value = held; }}, 100);
l.onmousedown = e => e.preventDefault();
l.onclick = e => {{ const o = e.target.closest('[role=option]'); if (o) {{ picks++; held = b.value = TAKES ? o.innerText.split(',')[0] : held; show(false); }} }};
b.onkeydown = e => {{ if (e.key == 'Escape') show(false); }};
</script>"""


@pytest.mark.parametrize("takes, picks", [("true", 1), ("false", None)])
def test_the_first_part_is_the_pick(page, takes, picks):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("TAKES", takes))
    f = Form(page, lambda *a: "682301, Kochi, Kerala")
    row = f.page()[0]
    assert row["filled"] == (takes == "true") and page.input_value("#b") == ("682301" if takes == "true" else "")
    assert picks is None or page.evaluate("picks") == picks  # known at the first press, not tried again and again
    f.close()


def test_a_box_that_takes_no_commas(page):
    from tests.exam.test_unit_beside import fill
    f, rows, heard = fill(page, "<p><label for=c>Preferred towns</label><input id=c oninput=\"this.value = this.value.replace(/[^\\w ]/g, '')\"></p>"
                          "<p><label for=d>Pay</label><input id=d oninput=\"this.value = this.value.replace(/,/g, '').slice(0, 3)\"></p>", {"Preferred towns": "Pune, Kochi, Chennai", "Pay": "6,00,000"})
    assert page.input_value("#c") == "Pune Kochi Chennai" and next(r for r in rows if r["question"] == "Preferred towns")["filled"]
    assert next(r for r in rows if r["question"] == "Pay")["why"]
    f.close()


@pytest.mark.parametrize("want, kept, right", [("13636", "13,636", True), ("1200000", "12,00,000", True), ("13636", "13,63", False)])
def test_a_figure_written_with_commas(page, want, kept, right):
    from tests.exam.test_unit_beside import fill
    f, rows, heard = fill(page, f"<p><label for=c>Expected pay</label><input id=c onblur=\"this.value = '{kept}'\"></p>", {"Expected pay": want})
    assert next(r for r in rows if r["question"] == "Expected pay")["filled"] == right
    f.close()
