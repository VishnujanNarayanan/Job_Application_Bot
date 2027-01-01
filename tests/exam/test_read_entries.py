"""Entries a page made from the resume, other than jobs and degrees: what it read stays, and what it lacks is about that entry (#444)."""
from src.autofill.certificates import told
from tests.exam.test_seen import browser_, page  # noqa: F401

LINES = [{"issuer": "Acme Academy:", "text": "Data Basics, 91%, Elite + Gold (Sep 2026)", "link": "https://example.com/a"},
         {"issuer": "Acme Cloud:", "text": "Cloud Basics (Jan 2026)", "link": "https://example.com/b"}]
ONE = """<div><p><label>Organization * <input class=o required></label></p><p><label>Name * <input class=n required value="%s"></label></p>
<p><label>Date Received * <input class=d required placeholder="MM/DD/YYYY" onblur="if(!/^\\d\\d\\/\\d\\d\\/\\d{4}$/.test(this.value))this.value=''"></label></p></div>"""
FORM = """<!doctype html><form><p><label>First Name * <input id=f required></label></p><p><label>Last Name * <input id=l required></label></p>
<p><label>Date you are available to start <input id=s onblur="if(!/^\\d{4}-\\d\\d-\\d\\d$|^\\d\\d\\/\\d\\d\\/\\d{4}$/.test(this.value))this.value=''" placeholder="MM/DD/YYYY"></label></p>
<h3>Certifications</h3>%s<button type=button>Submit</button></form>"""


def _fill(page, *names):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM % "".join(ONE % n for n in names))
    asked = []

    def answer(q, *a):
        asked.append(q)
        return {"First Name": "Asha", "Last Name": "Rao", "Name": "Asha Rao", "Organization": "Acme Corp", "Date you are available to start": "15 days"}.get(q)
    f = Form(page, answer)
    f.records = lambda about, q: told(about, q, LINES)
    f.page()
    got = lambda c: page.eval_on_selector_all("." + c, "e => e.map(x => x.value)")
    out = got("n"), got("o"), got("d"), page.input_value("#s"), page.input_value("#f"), asked
    f.close()
    return out


def test_certificates_keep_their_names_and_get_their_own_facts(page):
    n, o, d, start, first, _ = _fill(page, "Elite + Gold", "Cloud Basics")
    assert n == ["Elite + Gold", "Cloud Basics"] and first == "Asha"
    assert o == ["Acme Academy", "Acme Cloud"]
    assert d == ["09/01/2026", "01/01/2026"]
    assert start and "day" not in start  # a box for a day takes the day, not how long it is until then


def test_one_certificate_alone_keeps_its_name(page):
    assert _fill(page, "Cloud Basics")[0] == ["Cloud Basics"]


def test_one_certificate_alone_gets_its_own_facts(page):
    _, o, d, *_ = _fill(page, "Cloud Basics")
    assert o == ["Acme Cloud"] and d == ["01/01/2026"]


def test_what_the_facts_lack_is_asked_about_that_entry(page):
    asked = _fill(page, "Elite + Gold", "Juggling")[-1]
    assert "Date Received (Juggling)" in asked and "Date Received" not in asked


def test_told():
    assert told("Basics", "Date", LINES) is None  # two of them
    assert told("Cloud Basics", "Expiration date", LINES) is None
    assert told("Cloud Basics", "Credential URL", LINES) == "https://example.com/b"
    assert told("Cloud Basics", "Issued by", LINES) == "Acme Cloud"
