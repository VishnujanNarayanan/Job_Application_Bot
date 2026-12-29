"""A form inside another page: what is pressed lies in the window first, also where only the frame itself was scrolled (#444)."""
from pathlib import Path

import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

PATH = [str(x) for x in sorted(Path("~/.cache/ms-playwright").expanduser().glob("chromium_headless_shell-*/*/chrome-headless-shell"))][-1:]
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


@pytest.mark.parametrize("style", ["", "transform:scale(.8);transform-origin:0 0", "border:7px solid;padding:12px"])
def test_the_place_is_where_it_is_drawn(page, style):
    from src.atsapply.forms.page import Page
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=FORM if "forms" in r.request.url else f"<!doctype html><div style='height:300px'></div><iframe src='https://forms.test/f' style='width:900px;height:8200px;{style}'></iframe>"))
    page.goto("https://jobs.test/")
    page.wait_for_timeout(700)
    f, p = page.frames[1], Page(page)
    e = f.query_selector("#a")
    p.in_sight(f, e)
    b = p.place(f, e)
    page.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    assert f.inner_text("#a") == "pressed"
    p.close()


@pytest.mark.parametrize("inner", [False, True])
def test_a_press_that_does_not_get_through_the_page_around_it(browser_, inner):
    """Seen on a form from another site at a screen of 125 %: the page around it took every press, the form none."""
    from src.atsapply.forms.page import Page
    apart = browser_.browser_type.launch(headless=True, args=["--site-per-process"], executable_path=PATH[0] if PATH else None)
    page = apart.new_page(viewport={"width": 1280, "height": 900})
    lst = FORM.replace("<div style='height:3000px'></div>", "<div id=l style='height:100px;overflow:auto'><button type=button>More</button><p style='height:900px'>all</p></div><div style='height:3000px'></div>")
    held = lst if not inner else f"<!doctype html><body style='margin:0'><iframe srcdoc=\"{lst.replace(chr(34), '&quot;')}\" style='width:800px;height:8100px;border:3px solid'></iframe>"
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=held if "forms" in r.request.url else "<!doctype html><div style='height:300px'></div><iframe src='https://forms.test/f' style='width:900px;height:8200px'></iframe>"))
    page.goto("https://jobs.test/")
    page.wait_for_timeout(700)
    try:
        page.context.new_cdp_session(page.frames[1]).detach()
    except Exception:  # noqa: BLE001 - this browser keeps all frames together
        pytest.skip("no frame runs apart here")
    f, p = page.frames[-1], Page(page)
    page.mouse.click = page.mouse.wheel = lambda *a, **k: None  # what is given to the page stays there
    i, more = [x["id"] for x in p.gather("buttons") if x["frame"] == f][:2]
    assert p.click(f, i)
    assert f.inner_text("#a") == "pressed"
    p.wheel(f, more, 300)
    f.wait_for_function("document.querySelector('#l').scrollTop > 0", timeout=5000)  # a loaded machine draws it late
    p.close()
    apart.close()
