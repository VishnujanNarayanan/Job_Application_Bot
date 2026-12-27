"""Oracle's emailed code is read only when it is new, Oracle's, and for the company applied to (#408)."""
from datetime import datetime, timedelta, timezone

import pytest

from src.atsapply import mail_code as mc

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
ORACLE = "abcd.fa.sender@workflow.mail.us2.cloud.oracle.com"


def mail(code="123456", name="Acme Bank & Co. Human Resources", sender=ORACLE, html=True, extra="") -> bytes:
    body = f"Please use this code to confirm your identity on our careers site: {'<b>' if html else ''}{code}{'</b>' if html else ''} {extra}"
    kind = "html" if html else "plain"
    return (f'From: "{name}" <{sender}>\r\nSubject: Take action to confirm your identity\r\n'
            f"Content-Type: text/{kind}; charset=utf-8\r\n\r\n<style>.a{{color:#111111}}</style>{body}").encode() if html else (
            f'From: "{name}" <{sender}>\r\nSubject: Take action\r\nContent-Type: text/{kind}\r\n\r\n{body}').encode()


class Box:
    """Gmail's side: (arrival, email) in order; what is asked of it is kept."""

    def __init__(self, mails):
        self.mails, self.calls = mails, []

    def login(self, *a): self.calls.append("login")
    def logout(self): self.calls.append("logout")
    def select(self, name, readonly=False): self.calls.append(("select", readonly))

    def search(self, _charset, *how):
        self.calls.append(("search", how))
        return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.mails)))]

    def fetch(self, uid, what):
        self.calls.append(("fetch", what))
        at, raw = self.mails[int(uid) - 1]
        return "OK", [(f'{uid} (INTERNALDATE "{at.strftime("%d-%b-%Y %H:%M:%S +0000")}" BODY[] {{9}}'.encode(), raw), b")"]


@pytest.fixture
def box(monkeypatch):
    monkeypatch.setenv("ORACLE_MAIL_USER", "codes@example.com")
    monkeypatch.setenv("ORACLE_MAIL_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setattr(mc, "_USED", set())
    monkeypatch.setattr(mc.time, "sleep", lambda s: None)

    def put(*mails):
        b = Box(list(mails))
        monkeypatch.setattr(mc.imaplib, "IMAP4_SSL", lambda *a, **k: b)
        return b
    return put


def get(company="Acme Bank"):
    return mc.wait_for_code(company, NOW, limit_s=0)


@pytest.mark.parametrize("html", [True, False])
def test_the_new_code_is_read_once(box, html):
    b = box((NOW - timedelta(minutes=5), mail("111222")), (NOW + timedelta(seconds=9), mail("333444", html=html)))
    assert get() == "333444"
    assert get() is None  # used once; the old one is never taken
    assert ("select", True) in b.calls and all("PEEK" in c[1] for c in b.calls if c[0] == "fetch")
    assert all("FROM" in c[1] and "TEXT" in c[1] for c in b.calls if c[0] == "search")


def test_a_code_from_the_company_s_own_address(box):
    own = mail("333444", name="Amex Careers", sender="careers@recruitment.americanexpress.example", extra="Thank you for your interest in American Express")
    box((NOW + timedelta(seconds=9), own))
    assert get("Acme Bank") is None
    assert get("American Express") == "333444"


def test_oracle_s_plain_address_and_a_passcode(box):
    """Goldman Sachs (#432): from oracle.com itself, another subject, "one-time passcode"."""
    raw = (b'From: "Acme Bank Recruiting" <AcmeRecruiting@oracle.com>\r\nSubject: Your verification code\r\n'
           b"Content-Type: text/plain\r\n\r\nPlease confirm your identity using the one-time passcode: 333444\r\n"
           b"This code will expire in 10 minutes.")
    box((NOW + timedelta(seconds=9), raw))
    assert get() == "333444"
    assert mc.code_in(raw.replace(b"This code will", b"It will"), "Acme Bank") == "333444"


@pytest.mark.parametrize("address, company, ours", [
    ("x@workflow.mail.em3.oraclecloud.com", "Pearson", True), ("x@oraclecloud.com.other.example", "Pearson", False),
    ("x@myoraclecloud.com", "Pearson", False), ("x@oraclecloud.example", "Pearson", False),
    ("careers@exlservice.com", "EXL", True), ("careers@mail.exlservice.co.in", "EXL", True),
    ("careers@exl.other.example", "EXL", False), ("careers@textlab.example", "EXL", False), ("x@co.in", "EXL", False),
])
def test_a_short_name_is_the_start_of_the_company_s_domain(address, company, ours):
    """EXL's three codes lay unread: its name is three letters (#432)."""
    assert mc._trusted(address, company) is ours


@pytest.mark.parametrize("raw", [
    mail(name="Other Corp"), mail(sender="no-reply@somewhere.example"),
    mail(sender="x@cloud.oracle.com.evil.example"), mail(sender="x@evilcloud.oracle.com.co"), mail(sender="x@notoracle.com"),
    mail(extra="or 654321"),  # two codes: not guessed
])
def test_another_email_is_never_the_code(box, raw):
    box((NOW + timedelta(seconds=9), raw))
    assert get() is None


@pytest.mark.parametrize("company, said, same", [
    ("JPMorganChase", "JPMorgan Chase & Co. Human Resources", True), ("KPMG India", "KPMG Careers", True),
    ("Oracle", "Oracle Recruiting", True), ("American Express", "Zensar Technologies", False), ("EXL", "EXL Talent Team", True),
    ("Tech Mahindra Limited", "Kotak Mahindra Bank", True),  # one shared word is enough: the time limits it too
])
def test_the_company_is_known_by_its_name(company, said, same):
    assert mc.names_company(company, said) is same


def test_no_mailbox_no_code(monkeypatch):
    monkeypatch.delenv("ORACLE_MAIL_USER", raising=False)
    assert get() is None


def test_the_pin_code_s_area_is_the_home_city_or_one_the_address_names():
    from src.atsapply.oracle import _area

    kotak = ["682011, Kanayannur, Kerala", "682011, Kochi, Kerala"]
    goldman = ["682011, Maradu, Kerala", "682011, Ernakulam, Kerala"]
    home = ["Kochi", "12, Example Road", "Example Nagar, Ernakulam"]
    assert (_area(kotak, "682011", home), _area(goldman, "682011", home)) == (1, 1)
    assert _area(goldman, "682011", None) == 0 and _area(goldman, "400001", home) is None
