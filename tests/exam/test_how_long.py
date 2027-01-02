"""Two lists that ask how long, in years and months: no date (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

o = lambda first, ns: f"<option value=''>{first}</option>" + "".join(f"<option>{n}</option>" for n in ns)
FORM = """<!doctype html><main><div><label for=x>Total experience :</label><div><select id=y aria-label="Total experience">{}</select><select id=m aria-label="Total experience">{}</select></div></div>
<div><label>Date of birth</label><div><select id=bd aria-label=Day>{}</select><select id=bm aria-label=Month>{}</select><select id=by aria-label=Year>{}</select></div></div><button type=button>Next</button></main>"""


@pytest.mark.parametrize("first, start", [(("Select Year", "Select Month"), 0), (("Years", "Months"), 0), (("Years", "Months"), 1)])
def test_years_and_months_are_two_boxes(page, first, start):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.format(o(first[0], range(start, 31)), o(first[1], range(0, 12)), o("Day", range(1, 32)), o("Month", range(1, 13)), o("Year", range(2010, 1960, -1))))
    f = Form(page, lambda q, k, op, b: {"Total experience (Years)": "2", "Total experience (Months)": "0", "Date of birth": "2001-04-07"}.get(q))
    rows = f.page()
    assert [r["question"] for r in rows if "exper" in r["question"]] == ["Total experience (Years)", "Total experience (Months)"], rows
    assert all(r["filled"] for r in rows)
    assert page.evaluate("[y, m, bd, bm, by].map(e => e.value)") == ["2", "0", "7", "4", "2001"]
    f.close()
