"""A label that is only a title: the question under it goes to the AI with it. And the staff's sign-in at the foot is not the application (#444)."""
from src.atsapply.forms.answers import Answers
from src.atsapply.forms.fill import Form
from tests.exam.test_seen import browser_, page  # noqa: F401

PAGE = """<!doctype html><main><form action="/a"><div><label for=f>Resume *</label><input id=f type=file required></div>
<div><label for=n>Full name *</label><input id=n required></div><div><label for=e>Email *</label><input id=e type=email required></div>
<div><label for=w>Surprise Us! *</label><div>Why should we pick you for this role?</div><input id=w required></div>
<button>Submit application</button></form></main>
<section><h2>Already working at Acme?</h2><p>Find your next colleague.</p><form action="/join"><div id=staff contenteditable=true role=textbox aria-label="Email address without domain"></div><button type=submit>Log in</button></form></section>"""


def test_the_title_goes_with_its_question_and_the_staff_box_is_left(page, tmp_path):
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    known, asked = {"Resume": str(cv), "Full name": "Asha Rao", "Email": "asha@example.com", "Email address without domain": "asha@example.com"}, []

    def rules(fields):
        return [{"ref": f["ref"], "action": "fill", "value": known[f["label"]], "source": "fact:x"} if f["label"] in known else {"ref": f["ref"], "action": "unknown"} for f in fields]

    def ai(asks):
        for a in asks:
            asked.append(a["question"])
            a["ai_answer"] = "I build things that last."

    page.set_content(PAGE)
    f = Form(page, Answers(rules, ai), upload=str(cv))
    rows = f.page()
    f.close()
    assert asked == ["Surprise Us! Why should we pick you for this role?"]
    assert page.input_value("#w") == "I build things that last." and page.inner_text("#staff") == ""
    assert not [r for r in rows if r["why"]], rows
