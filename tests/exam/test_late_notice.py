"""A notice that comes up over the form while it is being filled is answered, and the box under it is filled (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

NOTICE = """<div id=n role=dialog aria-modal=true style="display:none;position:fixed;inset:0;background:#0008"><div style="background:#fff;margin:200px auto;width:400px;padding:20px"><h2>Before submitting</h2>
<p>Important: make sure your resume and the form say the same. You cannot change it afterwards.</p>__BUTTONS__</div></div>"""


@pytest.mark.parametrize("buttons", ["<button type=button id=o onclick=\"off('ok')\">OK</button>", "<button type=button aria-label=Close onclick=\"off('x')\">×</button><button type=button id=o onclick=\"off('ok')\">OK</button>", "<button type=button id=o onclick=\"off('ok')\">I understand</button>", "<a href='#p'>Policy</a><button type=button id=o onclick=\"off('ok')\">Alright, go ahead</button>"], ids=["ok", "cross", "understand", "odd"])
@pytest.mark.parametrize("comes", ["after a moment", "after an answer"], ids=["moment", "answer"])
def test_a_notice_that_comes_late(page, buttons, comes):
    from src.atsapply.forms.fill import Form
    page.set_content("<!doctype html><main><p><label>City * <input id=c required></label></p><p><label>Notice period * <input id=d required></label></p><p><label>Full name * <input id=f required></label></p><button id=s type=submit>Submit</button></main>"
                     + NOTICE.replace("__BUTTONS__", buttons) + """<script>let once = 0; const on = () => { if (once++) return; n.style.display = 'block'; o.focus(); }, off = w => { window.how = w; n.style.display = 'none'; };
        document.addEventListener('focusin', e => { if (n.style.display === 'block' && !n.contains(e.target)) o.focus(); }); s.onclick = () => { window.sent = 1; };</script>""")
    page.evaluate("() => setTimeout(on, 400)" if comes == "after a moment" else "() => { c.onchange = on; }")
    f = Form(page, lambda q, *a: {"City": "Kochi", "Notice period": "15 days", "Full name": "Asha Rao"}[q])
    rows = f.page()
    assert page.evaluate("[c.value, d.value, f.value]") == ["Kochi", "15 days", "Asha Rao"], rows
    assert all(r["filled"] for r in rows) and not page.evaluate("window.sent"), rows
    f.close()


@pytest.mark.parametrize("text, name", [("Are you sure? Your answers will be lost.", "Yes"), ("Your application is ready.", "Submit application"), ("Welcome back.", "Sign in with Google"), ("Stay in touch.", "Subscribe")])
def test_a_button_that_does_more_than_go_on_is_left(page, text, name):
    from src.atsapply.forms.fill import Form
    page.set_content(f"<!doctype html><p><label>City * <input required></label></p><div role=dialog aria-modal=true style='position:fixed;inset:0;background:#fff'><p>{text}</p><button type=button onclick='window.hit = 1'>{name}</button></div>")
    f = Form(page, lambda *a: "Kochi")
    f.uncover()
    assert not page.evaluate("window.hit")
    f.close()
