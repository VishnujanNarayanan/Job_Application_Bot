"""What else a page of a job holds: a form for news, a chat, a notice on cookies, and words that lead to the form (#444)."""
import pytest

from src.atsapply.forms.fill import Form
from src.atsapply.forms.page import Page
from src.atsapply.forms.reach import ways
from tests.exam.test_seen import browser_, page  # noqa: F401

APPLY = "<h2>Apply Now</h2><form><p><label for=n>Name</label><input id=n></p><p><label for=e>Email</label><input id=e type=email></p><button>Apply</button></form>"


@pytest.mark.parametrize("other", [
    "<h3>Sign Up for Job Alerts</h3><form><p><label for=y>Name</label><input id=y></p><p><label for=z>City</label><input id=z></p><p><label for=x>Email</label><input id=x type=email></p><button>Send</button></form>",
    "<div><form><h4>Join our talent community</h4><p><label for=y>Name</label><input id=y></p><p><label for=z>City</label><input id=z></p><p><label for=x>Email</label><input id=x type=email></p><button>Send</button></form></div>",
    "<form><p><label for=y>Name</label><input id=y></p><p><label for=z>City</label><input id=z></p><p><label for=x>Email</label><input id=x type=email></p><button>Subscribe</button></form>",
])
def test_a_form_for_news_stays_empty(page, other):
    for body in (f"<main>{APPLY}{other}</main>", f"<main>{other}{APPLY}</main>", f"<main><div>{APPLY}</div><div>{other}</div></main>"):
        page.set_content(body)
        f = Form(page, lambda q, k, o, b: "asha@example.com" if q == "Email" else "Asha")
        f.page()
        assert page.input_value("#e") == "asha@example.com" and page.input_value("#n") == "Asha" and page.input_value("#x") == page.input_value("#y") == "", body
        f.close()


def test_an_application_that_offers_alerts_too_is_still_one(page):
    page.set_content("<main><form><h2>Apply</h2><p><label for=n>Name</label><input id=n></p><h3>Job alerts</h3><p><label for=e>Email</label><input id=e></p><button>Send</button></form></main>")
    assert [b["question"] for b in Page(page).boxes()] == ["Name", "Email"]


def test_the_chat_is_no_box(page):
    page.set_content(f"<main>{APPLY}</main><button aria-haspopup=listbox aria-label='Open chatbot' style='width:80px;height:40px'>Ask our chatbot</button>")
    assert [b["question"] for b in Page(page).boxes()] == ["Name", "Email"]


@pytest.mark.parametrize("buttons", ["<button aria-label='Close Cookie Compliance' onclick='c.remove()'>x</button><button>Customize</button>",
                                     "<button>Customize</button><button onclick='c.remove()'>Save my preferences</button>"])
def test_a_notice_on_cookies_is_closed(page, buttons):
    page.set_content(f"<main>{APPLY}</main><div id=c role=alertdialog style='position:fixed;bottom:0;height:300px;width:100%;background:#fff'>We use cookies. {buttons}</div>")
    f = Form(page, lambda *a: None)
    f.uncover()
    assert page.query_selector("#c") is None
    f.close()


def test_words_that_lead_to_the_form(page):
    page.set_content("<button>Upload Resume</button><p>or</p><span style='cursor:pointer'>Enter Details Manually</span>")
    assert [b["text"] for b in ways(Page(page).gather("buttons"))] == ["Enter Details Manually"]
    page.set_content("<button>Upload Resume</button><p>You can apply manually</p><p>Apply</p>")
    assert [b["text"] for b in ways(Page(page).gather("buttons"))] == ["Upload Resume"]


def test_a_closed_cookie_notice_is_not_opened_again(page):
    """Talliant: closed, it leaves a button "Update consent", which brought the notice back over "Create an account"."""
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><h2>Welcome back</h2><button id=n style="position:fixed;bottom:60px;left:60px" onclick="made=1">Create an account</button>
        <div id=c role=dialog aria-label="Cookie Notice" style="position:fixed;bottom:0;left:0;width:900px;height:200px;background:#eee"><p>We use cookies or similar technologies.</p><button aria-label="Close Cookie Compliance" onclick="c.style.display='none';u.style.display='block'">x</button><button>Save my preferences</button></div>
        <div id=u role=dialog style="display:none;position:fixed;bottom:0;left:0;width:300px;height:150px;background:#eee"><button aria-label="Update consent" onclick="u.style.display='none';c.style.display='block';again=1"><svg width=20 height=20></svg></button></div><script>window.made = window.again = 0;</script>""")
    f = Form(page, lambda *a: None)
    for _ in range(3):
        f.uncover(door=True)
    assert page.evaluate("[again, c.style.display]") == [0, "none"]
    f.close()
