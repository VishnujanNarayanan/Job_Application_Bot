"""The second count hears of what was missed, and not of a hidden list under the page's own or of words over a button (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401
from tests.exam.test_unit_beside import fill

LIST = ('<div class=f><label id=l{n}>{q}</label><div><select {hide} tabindex=0><option>Select...</option><option>Yes</option><option>No</option></select>'
        '<div role=combobox aria-labelledby=l{n} aria-expanded=false aria-haspopup=listbox tabindex=0 id=c{n} aria-controls=o{n} onclick="const o=document.getElementById(\'o{n}\');o.hidden=!o.hidden;this.setAttribute(\'aria-expanded\',!o.hidden)">Select...</div>'
        '<ul role=listbox id=o{n} hidden>{o}</ul></div></div>')
OPT = '<li role=option onclick="c{n}.textContent=this.textContent;o{n}.hidden=true;c{n}.setAttribute(\'aria-expanded\',false)">{t}</li>'


def one(n, q, hide):
    return LIST.format(n=n, q=q, hide=hide, o="".join(OPT.format(n=n, t=t) for t in ("Yes", "No")))


@pytest.mark.parametrize("hide", ['style="display:none"', 'style="position:absolute;opacity:0;width:1px;height:1px"', 'style="position:absolute;clip:rect(0 0 0 0);width:1px;height:1px;overflow:hidden"'])
def test_a_plain_list_under_the_pages_own_is_no_second_question(page, hide):
    f, rows, heard = fill(page, one(1, "Disability", hide) + one(2, "Own a car", hide), {"Disability": "No", "Own a car": "Yes"})
    assert not [r for r in rows if r["why"] == "missed"], rows
    f.close()


def test_a_hidden_list_with_nothing_over_it_is_still_heard_of(page):
    f, rows, heard = fill(page, '<div><p>Shift</p><div><span>Pick one</span><select style="display:none" tabindex=0><option>Day</option><option>Night</option></select></div></div><p><label for=z>City</label><input id=z></p>', {"City": "Pune"})
    assert [r for r in rows if "Shift" in r["question"] or "Day" in r["question"]]
    f.close()


@pytest.mark.parametrize("words, heard_of", [("Not ready to submit the application yet?", False), ("First time here?", False), ("Are you ready to relocate for this job?", True)])
def test_words_over_a_button(page, words, heard_of):
    f, rows, heard = fill(page, f'<p><label for=z>City</label><input id=z></p><div><span>{words}</span><button type=button>Save for later</button></div>', {"City": "Pune"})
    assert bool([r for r in rows if r["why"] == "missed"]) == heard_of
    f.close()
