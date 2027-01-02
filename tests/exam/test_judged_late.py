"""A box that is marked wrong until the site has checked what was typed (#444)."""
import pytest

from tests.exam.test_seen import browser_, page  # noqa: F401

FORM = """<!doctype html><main><p><label for=t>Phone Number *</label><input id=t type=tel required></p><p><label for=n>First Name *</label><input id=n required></p>
<p><button type=button>Next</button></p></main><script>t.onchange = () => { t.setAttribute('aria-invalid', true); setTimeout(() => { if (OK) t.removeAttribute('aria-invalid'); }, MS); };</script>"""


@pytest.mark.parametrize("ok, ms, why", [("true", 900, ""), ("true", 4200, ""), ("false", 0, "refused")])
def test_the_mark_is_given_time_to_go(page, ok, ms, why):
    from src.atsapply.forms.fill import Form
    page.set_content(FORM.replace("OK", ok).replace("MS", str(ms)))
    f = Form(page, lambda q, k, o, b: "9876543210" if "Phone" in q else "Asha")
    row = next(r for r in f.page() if "Phone" in r["question"])
    assert (row["why"], row["filled"]) == (why, not why) and page.input_value("#t") == "9876543210"
    f.close()
