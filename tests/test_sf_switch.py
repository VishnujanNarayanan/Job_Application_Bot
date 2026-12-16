"""HCLTech and Wipro share one SuccessFactors site: signed in to one, signing in to the other ended
on "An error occurred while processing your request" (2026-12-17). Signed out between companies."""
from src.atsapply import apply as A


class _Ctx:
    def __init__(self):
        self.jar = [{"domain": "career55.sapsf.eu"}, {"domain": ".sapsf.eu"}, {"domain": "careers.wipro.com"}]
        self.cleared = []

    def cookies(self):
        return self.jar

    def clear_cookies(self, domain=None):
        self.cleared.append(domain)
        self.jar = [c for c in self.jar if c["domain"] != domain]


class _Page:
    def __init__(self):
        self.context = _Ctx()


def test_signed_out_only_when_the_company_changes(monkeypatch):
    monkeypatch.setattr(A, "_SF_SIGNED_IN", [None])
    page = _Page()
    A._sf_switch(page, "https://careers.hcltech.com/job/a/1-en_US/")
    assert sorted(page.context.cleared) == [".sapsf.eu", "career55.sapsf.eu"]
    assert page.context.jar == [{"domain": "careers.wipro.com"}]  # the company's own site kept
    page.context.cleared.clear()
    A._sf_switch(page, "https://careers.hcltech.com/job/b/2-en_US/")
    assert page.context.cleared == []  # same company: still signed in
    page.context.jar.append({"domain": "career55.sapsf.eu"})
    A._sf_switch(page, "https://careers.wipro.com/job/c/3-en_US/")
    assert page.context.cleared == ["career55.sapsf.eu"]


def test_error_page_words():
    assert A._SF_ERROR.search("An error occurred while processing your request. Please go back")
