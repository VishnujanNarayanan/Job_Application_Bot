"""Which "How did you hear about us?" choice is taken from the lists companies really show (2026-12-25)."""
import pytest

pytest.importorskip("playwright.sync_api")

from src.autofill.facts import Facts  # noqa: E402
from src.autofill.matcher import match_form  # noqa: E402
from src.atsapply.apply import SCRIPT  # noqa: E402
from tests.e2e.test_form_zoo import browser  # noqa: E402,F401 - the shared browser fixture

TREES = [
    ([("Facebook, Twitter or other social network", "Social Networks"), ("Glassdoor", "Glassdoor"),
      ("Trade Show / Career Fair / Professional Event", "Trade Show / Career Fair / Professional Event"),
      ("LinkedIn, Monster, Indeed or other Job Board", "LinkedIn, Monster, Indeed or other Job Board")], "LinkedIn, Monster, Indeed or other Job Board"),
    ([("Connection in the company", "Employee Referral"), ("104.com", "Job Board"), ("51job.com", "Job Board"), ("LinkedIn", "Job Board")], "LinkedIn"),
    ([("Connection in the company", "Employee Referral"), ("104.com", "Job Board"), ("51job.com", "Job Board")], None),
    ([("Acme Careers", "Company Website"), ("Agency", "Other")], "Acme Careers"),
    ([("Online Career Center México SAPI Job Board", "Job Board"), ("Citi Careers Website", "Company Website")], "Citi Careers Website"),
    ([("Billboards, Posters, Banners or other outdoor ads", "Advertising"), ("University/College Website", "University"), ("Acme Careers", "Company Website")], "Acme Careers"),
    ([("LinkedIn", "Job Board"), ("Acme Careers", "Company Website")], "Acme Careers"),
    ([("Kinapse, an Acme Company", "Company Website"), ("Acme Site", "Company Website"), ("LinkedIn", "Job Board")], "Acme Site"),
    ([("Kinapse, an Acme Company", "Company Website"), ("Chiltern, an Acme Company", "Company Website"), ("LinkedIn", "Job Board")], "LinkedIn"),
    ([("Other (Conference)", "Other"), ("LinkedIn", "Job Board")], "LinkedIn"),
    ([("Online Career Center México SAPI Job Board", "Job Board"), ("Internet Job Board - CareerBuilder", "Internet"), ("Other Advertisement", "Other")], None),
    ([("Other Event", "Event"), ("Other Advertisement", "Other"), ("LinkedIn", "Job Board")], "LinkedIn"),  # Comcast
    ([("Other Event", "Event"), ("Other Source", "Other")], "Other Source"),
    ([("Referral", "Employee"), ("Not Listed", "Other")], "Not Listed"),
]


@pytest.mark.parametrize("tree,want", TREES)
def test_the_source_picked_is_a_true_one(browser, tree, want) -> None:  # noqa: F811
    s = SCRIPT.read_text(encoding="utf-8")
    code = s[s.index("  const LOOSE_SOURCE"):s.index("  async function choosePrompt(")]
    d = match_form([{"ref": "q", "label": "How Did You Hear About Us?", "type": "prompt", "options": [], "required": True}],
                   Facts(values={"how_heard": "Company website"}, answers=[]), {"company": "Acme"}, site="workday/acme", auto=True)[0]
    page = browser.new_page()
    try:
        got = page.evaluate("""([code, tree, wants]) => {
            const n = (x) => String(x).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
            const hit = new Function('n', code + '; return pickFromTree')(n)(tree, wants);
            return hit && hit.hit.label; }""", [code, [{"label": a, "path": [b]} for a, b in tree], [d["value"], *d.get("alts", [])]])
    finally:
        page.close()
    assert got == want
