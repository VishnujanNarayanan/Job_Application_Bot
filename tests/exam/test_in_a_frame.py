"""A form inside another page: what is pressed lies in the window first, also where only the frame itself was scrolled (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = "<!doctype html><body style='margin:0'><div style='height:5000px'></div><label for=a>Work permit *</label><button id=a type=button onclick=\"this.textContent='pressed'\">Select</button><div style='height:3000px'></div>"


@pytest.mark.parametrize("around", ["page", "part", "two frames"])
def test_what_is_pressed_is_brought_into_the_window(page, around):
    from src.atsapply.forms.page import Page
    inner = "<div style='height:2500px'>About us</div><iframe src='https://forms.test/f' style='width:900px;height:8200px;border:0'></iframe>"
    pages = {"https://jobs.test/": {"page": inner, "part": f"<div style='height:600px;overflow:auto'>{inner}</div>", "two frames": "<div style='height:1500px'></div><iframe src='https://middle.test/' style='width:1000px;height:11000px'></iframe>"}[around], "https://middle.test/": inner, "https://forms.test/f": FORM}
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=("" if "forms" in r.request.url else "<!doctype html>") + pages.get(r.request.url, "")))
    page.goto("https://jobs.test/")
    page.wait_for_timeout(700)
    f = next(x for x in page.frames if "forms.test" in x.url)
    e, p = f.query_selector("#a"), Page(page)
    assert e.bounding_box()["y"] > 5000
    p.in_sight(f, e)
    b = e.bounding_box()
    assert 0 < b["y"] < page.viewport_size["height"] - 20, b
    page.mouse.click(b["x"] + 5, b["y"] + 5)
    assert f.inner_text("#a") == "pressed"
    p.close()
