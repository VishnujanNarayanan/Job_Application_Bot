"""A menu for small screens made of hidden tick boxes (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401
from tests.exam.test_unit_beside import fill

MENU = """<div><div><p>We build software for the whole world.</p>
<div><a href="#a">Home</a> <a href="#b">History</a> <a href="#c">Careers</a></div></div>
<div style="display:none"><div><input type=checkbox style="opacity:0"><div>Company</div><a href="#a">Home</a></div></div>
<div style="display:none"><div><input type=checkbox style="opacity:0"><div>Products</div><a href="#b">Mesh</a></div></div></div>"""


def test_the_switch_of_a_hidden_menu_is_no_box(page):
    f, rows, heard = fill(page, f"<p><label for=c>City</label><input id=c></p>{MENU}", {"City": "Pune"})
    assert [r["question"] for r in rows] == ["Name", "City"] and page.input_value("#c") == "Pune" and "#" not in page.url
    f.close()


def test_a_tick_drawn_by_its_neighbour_is_still_one(page):
    f, rows, heard = fill(page, """<div id=w onclick="t.checked = !t.checked"><span style="display:none"><input id=t type=checkbox></span>
        <span style="display:inline-block;width:18px;height:18px;border:1px solid"></span> I agree to the <a href="#p">policy</a></div>""", {"I agree to the": True})
    assert page.evaluate("t.checked") and not [r for r in rows if r["why"]]
    f.close()
