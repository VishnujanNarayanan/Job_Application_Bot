"""A unit printed after its box, a page that wipes a zero, and number boxes that an arrow key would change (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

NAME = "<p><label for=n>Name *</label><input id=n required></p>"
PAY = ('<div><div><label for=a>Current pay (a year) *</label><div><section><button type=button aria-haspopup=listbox aria-expanded=false aria-label=Currency>INR</button></section>'
       '<div><input id=a type=number required></div><section><span>{}</span></section></div></div></div>')


def fill(page, body, know):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><main><form>{NAME}{body}</form></main>")
    heard = []
    f = Form(page, lambda q, k, o, b: heard.append(q) or ("Asha" if q == "Name" else next((v for w, v in know.items() if w in q), None)))
    rows = f.page()
    return f, rows, heard


@pytest.mark.parametrize("unit", ["lakh", "LPA", "per month"])
def test_the_unit_after_the_box_is_part_of_the_question(page, unit):
    f, rows, heard = fill(page, PAY.format(unit), {"Current pay": "3.6"})
    assert f"Current pay (a year) ({unit})" in heard and page.input_value("#a") == "3.6"
    f.close()


def test_each_of_two_boxes_keeps_its_own_unit(page):
    f, rows, heard = fill(page, "<fieldset><legend>Experience</legend><div><div><input id=a aria-label=Experience><span>years</span></div><div><input id=b aria-label=Experience><span>months</span></div></div></fieldset>", {})
    assert [q for q in heard if q.startswith("Experience")] == ["Experience (years)", "Experience (months)"]
    f.close()


@pytest.mark.parametrize("after", ["<label><input type=radio name=u>Monthly</label>", "<button type=button>days</button>", "<p>We pay monthly wages</p>"])
def test_words_that_are_no_unit_stay_out(page, after):
    f, rows, heard = fill(page, f"<div><label for=a>Salary</label><input id=a>{after}</div>", {})
    assert "Salary" in heard
    f.close()


@pytest.mark.parametrize("must", [False, True])
def test_a_page_that_wipes_a_zero(page, must):
    f, rows, heard = fill(page, f"<p><label for=a>Months</label><input id=a type=number {'required' if must else ''} oninput=\"if (this.value === '0') this.value = ''\"></p>", {"Months": "0"})
    row = next(r for r in rows if r["question"].startswith("Months"))
    assert not row["filled"] and (bool(row["why"]) if must else row.get("left") == "the page keeps no zero" and not row["why"])
    f.close()


def test_opening_a_number_box_changes_nothing(page):
    f, rows, heard = fill(page, "<p><label for=a>Pay</label><input id=a type=number></p>", {"Pay": "360000"})
    b = next(b for b in f.p.boxes() if b["question"] == "Pay")
    f.hand.open(b)
    assert page.input_value("#a") == "360000"
    f.close()
