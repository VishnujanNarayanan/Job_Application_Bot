"""What goes away while it is looked at, and a town that is listed by its other name (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

TOWN = """<!doctype html><main><p><label for=c>Current location *</label> <input id=c role=combobox aria-autocomplete=list aria-controls=l aria-expanded=false required autocomplete=off></p>
<ul id=l role=listbox hidden style="position:absolute;background:#fff;border:1px solid"></ul></main><script>
const ALL = __ALL__; c.oninput = () => { l.innerHTML = ''; for (const t of ALL.filter(t => t.toLowerCase().startsWith(c.value.toLowerCase()) && c.value.length > 2)) { const o = document.createElement('li'); o.role = 'option'; o.textContent = t; o.onmousedown = e => { e.preventDefault(); c.value = t; c.dataset.took = t; l.hidden = true; }; l.append(o); } l.hidden = !l.children.length; c.ariaExpanded = String(!l.hidden); };
c.onblur = () => { l.hidden = true; if (c.dataset.took !== c.value) c.value = ''; };</script>"""


@pytest.mark.parametrize("listed, held", [
    (["Kochi, Kochi-Ken, Japan", "Cochin, Kerala, India", "Cochin, Oregon, USA"], "Cochin, Kerala, India"),
    (["Kochi, Kochi-Ken, Japan", "Cochin, Oregon, USA"], ""),
    (["Kochi, Kochi-Ken, Japan", "Kochi, Kerala, India", "Cochin, Kerala, India"], "Kochi, Kerala, India"),
])
def test_a_town_by_its_other_name(page, listed, held):
    import json

    from src.atsapply.forms.fill import Form
    page.set_content(TOWN.replace("__ALL__", json.dumps(listed)))
    f = Form(page, lambda *a: "Kochi", home=("Ernakulam", "Kerala", "India"))
    r = f.one(f.p.boxes()[0])
    assert page.input_value("#c") == held, r
    assert r["filled"] == bool(held), r
    f.close()


def test_a_part_that_goes_away_while_it_is_asked(page):
    from src.atsapply.forms.fill import Form
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<!doctype html><p>Help</p>" if "help" in r.request.url else "<!doctype html><p><label>Name <input></label></p><iframe id=h src='https://help.test/help' width=300 height=200></iframe>"))
    page.goto("https://jobs.test/")
    page.wait_for_timeout(400)
    f = Form(page, lambda *a: "Asha")
    js = f.p.js

    def gone(frame, code, *a):
        if frame != page.main_frame:
            page.evaluate("document.querySelector('#h') && document.querySelector('#h').remove()")
            page.wait_for_timeout(50)
        return js(frame, code, *a)
    f.p.js = gone
    f.uncover(door=True)
    assert [b["question"] for b in f.p.boxes()] == ["Name"]
    f.close()


@pytest.mark.parametrize("listed, held", [
    (["Kochi, Kochi-Ken, Japan", "Kochi, Kerala, India"], "Kochi, Kerala, India"),
    (["Kochi, Kochi-Ken, Japan", "Koch Bihar, West Bengal, India"], ""),
])
@pytest.mark.parametrize("native", [True, False])
def test_the_town_of_that_name_in_the_own_country(page, listed, held, native):
    """The answer names the one abroad: the one at home is taken when it is there, else none."""
    import json

    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><p><label>Current location * <select id=c required><option value=''></option>" + "".join(f"<option>{x}</option>" for x in listed) + "</select></label></p>" if native
                     else TOWN.replace("__ALL__", json.dumps(listed)).replace("c.value.length > 2", "true").replace("c.onblur", "c.onclick = () => c.oninput(); c.onblur"))
    f = Form(page, lambda *a: "Kochi, Kochi-Ken, Japan", home=("Ernakulam", "Kerala", "India"))
    r = f.one(f.p.boxes()[0])
    assert page.input_value("#c") == held, r
    assert r["filled"] == bool(held), r
    f.close()
