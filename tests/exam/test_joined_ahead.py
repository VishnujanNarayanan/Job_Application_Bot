"""A form for a new account asks for its answers in one request, like any page (#444)."""
from tests.exam.test_seen import browser_, page  # noqa: F401


def test_a_new_account_is_told_ahead(page):
    from src.atsapply.forms.fill import Form
    page.set_content("""<!doctype html><h2>Create an account</h2><form><label for=e>Email</label><input id=e type=email required><label for=p>Password</label><input id=p type=password required>
<label for=q>Retype password</label><input id=q type=password required><label for=f>First name</label><input id=f required><label for=l>Last name</label><input id=l required>
<label for=c>Country</label><select id=c><option><option>India<option>Nepal</select><button type=button onclick="document.body.innerHTML='<h1>Welcome Asha</h1>'">Create account</button></form>""")
    told = []
    f = Form(page, lambda q, *a: {"First name": "Asha", "Last name": "Rao", "Country": "India"}.get(q))
    f.ahead = lambda asks: told.append([a[0] for a in asks])
    f.register("asha@example.com", "Made-Up-1")
    f.close()
    assert told[0] == ["First name", "Last name", "Country"]
