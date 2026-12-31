"""No box is left without a word: other ways to mark one as needed, forms that mark none, and what the reader itself drops (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

Q = "Government body you work for"
MARKS = {
    "data attribute": f'<label for=a>{Q}</label><input id=a data-required="Y">',
    "class of the box": f'<label for=a>{Q}</label><input id=a class="form-control required">',
    "class of the label": f'<label for=a class="lbl is-required">{Q}</label><input id=a>',
    "class of its part": f'<div class="form-group required"><label for=a>{Q}</label><div><input id=a></div></div>',
    "words tied to it": f'<label for=a>{Q}</label><input id=a aria-describedby=d><span id=d style="font-size:1px">Required</span>',
    "a list": f'<div class="field mandatory"><label for=a>{Q}</label><select id=a><option value="">Select</option><option>A</option><option>B</option></select></div>',
    "round buttons": f'<fieldset class="required"><legend>{Q}</legend><label><input type=radio name=r>Yes</label><label><input type=radio name=r>No</label></fieldset>',
}
FORM = "<!doctype html><main><form><p><label for=n>First Name NEED</label><input id=n REQ></p><div>{}</div>{}<button type=button id=next onclick=\"window.sent = window.a && a.value; document.title='went on'; document.querySelector('main').innerHTML = '<h2>Review</h2><button type=submit>Submit</button>'\">Next</button></form></main>"


def run(page, body, more="", need="*", req="required", know=None):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.format(body, more).replace("NEED", need).replace("REQ", req))
    f = Form(page, lambda q, k, o, b: (know or {}).get(q) or ("Asha" if q == "First Name" else None))
    got = f.run()
    f.close()
    return got


@pytest.mark.parametrize("how", MARKS)
def test_a_needed_box_without_an_answer_stops_the_form(page, how):
    got = run(page, MARKS[how])
    assert got["why"] == "no-answer" and page.title() != "went on"
    assert [r["question"] for r in got["rows"] if r["why"]] == [Q]


@pytest.mark.parametrize("cls", ["", "optional", "not-required", "required-error"])
def test_one_that_is_not_marked_is_left_with_its_reason(page, cls):
    got = run(page, f'<div class="{cls}"><label for=a>{Q}</label><input id=a></div>')
    row = next(r for r in got["rows"] if r["question"] == Q)
    assert not row["why"] and row["left"] and page.title() == "went on"


def test_of_a_form_that_marks_nothing_every_box_counts(page):
    got = run(page, f"<label for=a>{Q}</label><input id=a>", "<p><label for=m>Middle Name</label><input id=m></p>", need="", req="")
    assert got["why"] == "no-answer" and [r["question"] for r in got["rows"] if r["why"]] == [Q]


def test_a_question_that_says_do_not_enter_zero_is_no_trap(page):
    ask = "What base salary are you looking for? (please do not enter zero)"
    got = run(page, f"<label for=a>{ask} *</label><input id=a>", know={ask: "600000"})
    assert not got["stopped"] and page.evaluate("window.sent ?? a.value") == "600000"


@pytest.mark.parametrize("trap", ['<label for=a>Do not fill this in</label><input id=a>', '<label for=a>Leave this field blank</label><input id=a tabindex=-1>'])
def test_a_trap_stays_empty_and_is_no_miss(page, trap):
    got = run(page, trap, know={"Do not fill this in": "x", "Leave this field blank": "x"})
    assert not got["stopped"] and page.evaluate("window.sent ?? a.value") == ""


@pytest.mark.parametrize("what", [
    "<div aria-hidden=true><label for=a>Notice period *</label><input id=a></div>",  # in sight, but hidden from who reads aloud
    "<p>Do you have a passport?</p><div><span tabindex=0>Certainly</span> <span tabindex=0>Not yet</span></div>",  # answered by things that are no known box
])
def test_what_the_reader_drops_is_heard_of(page, what):
    got = run(page, what)
    assert got["why"] == "missed" and page.title() != "went on"


def test_a_page_that_sums_up_asks_nothing(page):
    got = run(page, "<p>How did you hear about us?</p><p>Company website</p>")
    assert not got["stopped"]
