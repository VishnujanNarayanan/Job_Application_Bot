"""Which emails open an account, and which never do (#450)."""
from email.message import EmailMessage

import pytest

from src.atsapply.mail_confirm import read

WD = "acme.wd5.myworkdayjobs.com"


def mail(body, sender="Acme Careers <noreply@acme.test>", subject="Verify your candidate account", kind="html"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "a@b.test", subject
    m.set_content(body, subtype=kind)
    return bytes(m)


@pytest.mark.parametrize("raw,site,want", [
    (mail(f"<a href='https://{WD}/en/activate/abc'>https://{WD}/en/activate/abc</a> <a href='https://{WD}/privacy'>Privacy</a>"), WD, ("link", f"https://{WD}/en/activate/abc")),
    (mail(f"Click this link to confirm your email address https://{WD}/x/activate/k1?redirect=%2Fjob", kind="plain"), WD, ("link", f"https://{WD}/x/activate/k1?redirect=%2Fjob")),
    (mail("<a href='https://acme.wd5.myworkdayjobs.com.evil.test/activate/abc'>Verify</a>"), WD, None),  # looks like it, leads elsewhere
    (mail("<a href='https://other.wd5.myworkdayjobs.com/activate/abc'>Verify</a>", "Other <noreply@myworkday.com>"), WD, None),  # another company
    (mail(f"<a href='http://{WD}/activate/abc'>Verify</a>"), WD, None),
    (mail(f"<a href='https://{WD}/activate/a'>Verify</a><a href='https://{WD}/activate/b'>Verify</a>"), WD, None),  # which one is a guess
    (mail("Your verification code is 483920. It lasts 10 minutes. Copyright 2026 Acme"), "jobs.acme.test", ("code", "483920")),
    (mail("Your one-time passcode: 4839 for job 1213347"), "jobs.acme.test", ("code", "4839")),
    (mail("Your verification code is 483920", "My Bank <otp@bank.test>", "Your code"), "jobs.acme.test", None),
    (mail(f"<a href='https://{WD}/passwordreset/abc'>Verify</a>"), WD, None),  # it would change the password
    (mail("<a href='https://wd5.myworkdaysite.com/recruiting/other/activate/abc'>Verify</a>", "Other <other@otp.workday.com>"), "wd5.myworkdaysite.com", None),  # one host, many companies
    (mail("Confirm your identity using the one-time pass code : 518395 Note : This code will expire in 10 minutes. Acme Careers", "Acme Human Resources <x.fa.sender@workflow.mail.us2.cloud.oracle.com>"), "x.fa.us2.oraclecloud.com", ("code", "518395")),
    (mail("Thank you for applying at Acme, reference 483920", subject="Thanks"), "jobs.acme.test", None),
])
def test_only_this_sites_own_link_or_code(raw, site, want):
    assert read(raw, site, "Acme") == want
