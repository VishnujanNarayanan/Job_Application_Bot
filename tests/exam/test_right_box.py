"""An answer goes into its own box or nowhere: a phone number was typed into the cover letter (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401
from tests.exam.test_unit_beside import fill

LETTER = "<p><label for=c>Cover Letter</label><textarea id=c></textarea></p>"
KNOW = {"Phone": "+91-1234-567-890"}


def test_a_box_folded_away_is_no_box(page):
    body = f'<div><label for=p>Phone</label><div><div style="height:0;overflow:hidden"><input id=s placeholder="Search Country"></div><input id=p type=tel></div></div>{LETTER}'
    f, rows, heard = fill(page, body, KNOW)
    assert page.input_value("#c") == "" and page.input_value("#s") == "" and page.input_value("#p").replace("-", "").endswith("1234567890")
    assert not [r for r in rows if r["why"]] and "Search Country" not in heard
    f.close()


def test_a_box_that_takes_no_keys_leaves_the_others_alone(page):
    """Whoever enters it is sent on to the next one."""
    f, rows, heard = fill(page, f'<p><label for=p>Phone</label><input id=p onfocus="c.focus()"></p>{LETTER}', KNOW)
    row = next(r for r in rows if r["question"] == "Phone")
    assert page.input_value("#c") == "" and not row["filled"] and row["why"]
    f.close()


def test_what_landed_in_another_box_is_taken_out(page):
    """The page itself hands the keys on, one by one."""
    f, rows, heard = fill(page, f'<p><label for=p>Phone</label><input id=p oninput="c.value += this.value; this.value = \'\'"></p>{LETTER}', {"Phone": "7"*10})
    row = next(r for r in rows if r["question"] == "Phone")
    letter = next(r for r in rows if r["question"] == "Cover Letter")
    assert row["why"] and (page.input_value("#c") == "" or letter["why"])
    f.close()


def test_a_box_the_page_fills_from_another_is_left(page):
    f, rows, heard = fill(page, '<p><label for=a>Current Location</label><input id=a oninput="b.value = this.value"></p><p><label for=b>Town</label><input id=b></p>', {"Current Location": "Pune"})
    assert page.input_value("#b") == "Pune" and not [r for r in rows if r["why"]]
    f.close()


def test_what_nobody_meant_for_a_box_does_not_stay_in_it(page):
    """The number is in its own box and, by the page's doing, in the letter too; the town it works out is right to stay."""
    body = f'<p><label for=p>Phone</label><input id=p oninput="c.value = this.value"></p><p><label for=z>Postcode</label><input id=z oninput="t.value = \'Pune\'"></p>{LETTER}<p><label for=t>Town</label><input id=t></p>'
    f, rows, heard = fill(page, body, {**KNOW, "Postcode": "411001"})
    by = {r["question"]: r for r in rows}
    assert page.input_value("#c") == "" and page.input_value("#t") == "Pune" and by["Phone"]["filled"]
    assert by["Town"]["left"] == "the page filled it itself" and not [r for r in rows if r["why"]]
    f.close()


def test_what_nobody_meant_and_will_not_go_stops_the_form(page):
    f, rows, heard = fill(page, f'<p><label for=p>Phone</label><input id=p oninput="setInterval(() => {{ c.value = this.value }}, 40)"></p>{LETTER}', KNOW)
    letter = next(r for r in rows if r["question"] == "Cover Letter")
    assert letter["why"] and letter["changed"]
    f.close()


def test_a_phone_box_that_has_the_code_in_front(page):
    """Whatever is typed goes behind a "+91 " that cannot be taken away: with the code it stood there twice."""
    f, rows, heard = fill(page, """<p><label for=p>Phone Number</label><input id=p value="+91 "></p><script>p.oninput = () => { const v = p.value, n = v.replace(/[^0-9]/g, '');
        const r = ('+91'.startsWith(v) ? '' : v.startsWith('+91') ? n.slice(2) : n).slice(0, 10); p.value = '+91 ' + r.slice(0, 5) + (r.length > 5 ? '-' + r.slice(5) : ''); }</script>""", {"Phone Number": "+91-1234-567-890"})
    assert page.input_value("#p") == "+91 12345-67890" and next(r for r in rows if r["question"] == "Phone Number")["filled"]
    f.close()
