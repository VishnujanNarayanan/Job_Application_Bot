"""What a box holds once the filler has gone on is held against what was meant: put right, or marked with what became of it (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401
from tests.exam.test_unit_beside import fill

ADDS = '<p><label for=a>{q} *</label><input id=a required onblur="setTimeout(() => {{ const n = this.value.replace(/[^0-9.]/g, \'\'); this.value = n ? n + \' {u}\' : \'\' }}, {late})"></p><p><label for=z>City *</label><input id=z required></p>'


@pytest.mark.parametrize("late", [0, 60, 400])
def test_a_unit_the_page_adds_is_asked_about(page, late):
    f, rows, heard = fill(page, ADDS.format(q="Current CTC", u="LPA", late=late), {"LPA": "3.6", "Current CTC": "360000", "City": "Pune"})
    assert page.input_value("#a") == "3.6 LPA" and "Current CTC (LPA)" in heard
    assert all(r["filled"] for r in rows)
    f.close()


def test_a_unit_that_changes_nothing_is_fine(page):
    f, rows, heard = fill(page, ADDS.format(q="Experience", u="years", late=0), {"Experience": "2", "City": "Pune"})
    assert page.input_value("#a") == "2 years" and all(r["filled"] for r in rows)
    f.close()


@pytest.mark.parametrize("late", [0, 400])
def test_a_unit_nobody_can_answer_for_is_marked_and_the_box_emptied(page, late):
    f, rows, heard = fill(page, ADDS.format(q="Current CTC", u="LPA", late=late), {"Current CTC": "360000", "City": "Pune"})
    row = next(r for r in rows if r["question"] == "Current CTC")
    assert not row["filled"] and row["why"] and row["changed"] == "360000 LPA" and page.input_value("#a") == ""
    f.close()


def test_a_box_the_next_one_changes_is_put_right(page):
    body = '<p><label for=a>Street *</label><input id=a required></p><p><label for=z>City *</label><input id=z required onchange="if (!window.once) { window.once = 1; setTimeout(() => { a.value = \'Main Road, \' + this.value }, 50) }"></p>'
    f, rows, heard = fill(page, body, {"Street": "12 Hill Road", "City": "Pune"})
    assert page.input_value("#a") == "12 Hill Road" and all(r["filled"] for r in rows)
    f.close()


def test_a_box_the_page_keeps_changing_is_marked(page):
    body = '<p><label for=a>Street *</label><input id=a required onchange="setTimeout(() => { this.value = \'Main Road\' }, 250)"></p><p><label for=z>City *</label><input id=z required></p>'
    f, rows, heard = fill(page, body, {"Street": "12 Hill Road", "City": "Pune"})
    row = next(r for r in rows if r["question"] == "Street")
    assert not row["filled"] and row["changed"] == "Main Road"
    f.close()
