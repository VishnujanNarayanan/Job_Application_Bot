"""A date in parts that are lists with a line to type in, and a line of text that only words come up beside (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401


def split(order: str, days: str, named: str) -> str:
    part = lambda k: f"<div class=p><span id=l{k}>{k}</span><input id=i{k} role=combobox aria-haspopup=listbox aria-expanded=false autocomplete=off " + (f"aria-labelledby='q l{k}'" if named == "both" else f"aria-label={k}") + f"><div id=m{k} role=listbox style='position:absolute;background:#fff;max-height:150px;overflow:auto;z-index:3'></div></div>"
    return f"""<!doctype html><main><p><label>Name <input id=n></label></p><div role=group {'' if named == 'both' else 'aria-labelledby=q'}><span id=q>Earliest Available Date</span><div style="display:flex">{''.join(part(k) for k in order.split())}</div></div></main><script>
const O = {{Month: ['January','February','March','April','May','June','July','August','September','October','November','December'], Year: [...Array(30)].map((_, i) => String(2010 + i)), Day: [...Array(31)].map((_, i) => String(i + 1))}};
for (const k of ['Month', 'Day', 'Year']) {{ const i = document.getElementById('i' + k), m = document.getElementById('m' + k);
  const show = () => {{ if (k == 'Day' && {str(days == 'after').lower()} && !iMonth.value) return; const all = O[k].includes(i.value) ? O[k] : O[k].filter(o => o.toLowerCase().startsWith(i.value.toLowerCase())); m.innerHTML = all.map(o => `<div role=option style="cursor:pointer">${{o}}</div>`).join(''); }};
  i.onclick = i.oninput = show; i.onblur = () => setTimeout(() => {{ m.innerHTML = ''; if (!O[k].includes(i.value)) i.value = ''; }}, 150); m.onmousedown = e => {{ i.value = e.target.innerText; m.innerHTML = ''; e.preventDefault(); }}; }}
</script>"""


@pytest.mark.parametrize("order", ["Month Day Year", "Day Month Year"])
@pytest.mark.parametrize("days", ["always", "after"])
@pytest.mark.parametrize("named", ["both", "part"])
def test_a_date_of_three_lists_is_one_date(page, order, days, named):
    from src.atsapply.forms.fill import Form
    page.set_content(split(order, days, named))
    asked = []
    f = Form(page, lambda q, k, o, b: asked.append(q) or ("2027-01-12" if "Date" in q else None))
    f.page()
    assert [q for q in asked if q != "Name"] == ["Earliest Available Date"]
    assert page.evaluate("[iDay.value, iMonth.value, iYear.value]") == ["12", "January", "2027"]
    f.close()


@pytest.mark.parametrize("words", ["Use the English alphabet only", "By typing your name you sign this form"])
def test_words_that_come_up_beside_a_line_make_it_no_list(page, words):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><p><label for=a>Full Name *</label><br><input id=a required onfocus=\"h.style.display='block'\" onblur=\"h.style.display='none'\"></p><ul id=h style='display:none;position:absolute;background:#fff;border:1px solid'><li>{words}</li></ul></main>")
    f = Form(page, lambda *a: "Asha Rao")
    rows = f.page()
    assert page.input_value("#a") == "Asha Rao" and rows[0]["filled"], rows[0]["why"]
    f.close()


@pytest.mark.parametrize("words", ["No results found", "No matches"])
def test_a_list_that_finds_nothing_is_still_a_list(page, words):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><p><label for=a>Current city *</label><br><input id=a required oninput=\"h.style.display='block'\" onblur=\"h.style.display='none'\"></p><ul id=h style='display:none;position:absolute;background:#fff;border:1px solid'><li>{words}</li></ul></main>")
    f = Form(page, lambda *a: "Asha Town")
    assert not f.page()[0]["filled"]
    f.close()


def test_dates_without_a_heading_belong_to_the_boxes_before_them(page):
    """PalTech: no heading above the job and the school; both start dates got the day to join."""
    from src.atsapply.forms.fill import Form
    box = lambda q, i, t="text": f"<p><label for={i}>{q} *</label><input id={i} type={t} required></p>"
    page.set_content("<!doctype html><form>" + "".join(box(*x) for x in (("Name", "n"), ("Job Title", "a"), ("Company Name", "b"), ("Start Date", "s1", "date"), ("End Date", "e1", "date"),
                                                                       ("Qualification", "q"), ("Specialization", "z"), ("Institution/University", "u"), ("Start date", "s2", "date"), ("End date", "e2", "date"), ("City", "c"), ("Start date with us", "s3", "date"))) + "</form>")
    seen, days = {}, iter(("2025-06-01", "2026-06-01", "2021-08-01", "2025-04-30", "2027-01-15"))
    def answer(q, kind, options, b):
        if b["input"] != "date":
            return "x"
        seen[b["key"]] = (q, b["section"])
        return next(days)
    f = Form(page, answer)
    f.page()
    assert list(seen.values()) == [("Start Date", "Work Experience 1"), ("End Date", "Work Experience 1"), ("Start date", "Education 1"), ("End date", "Education 1"), ("Start date with us", "")]
    f.close()


def test_a_start_date_alone_is_the_day_to_begin(page):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><form><p><label>Current company <input></label></p><p><label>Start date <input type=date></label></p><p><label>City <input></label></p></form>")
    seen = []
    f = Form(page, lambda q, k, o, b: seen.append((q, b["section"])) or ("2027-01-15" if "date" in q else "x"))
    f.page()
    assert ("Start date", "") in seen
    f.close()
