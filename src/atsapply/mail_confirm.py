"""The link or the code a career site emails before it lets a new account in (#450).

Job sign-up emails are forwarded to a second mailbox (ORACLE_MAIL_USER, ORACLE_MAIL_PASSWORD in .env), opened
read-only here. An email counts only when it arrived after it was asked for and is this site's: its link leads
to the very site that asked, or its code comes from that company. Two different links or codes in one email:
neither is used. Nothing of an email is ever logged."""
from __future__ import annotations

import email
import email.policy
import html
import imaplib
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlparse

import structlog

from .mail_code import CLOCK_SLACK, HOST, _text, names_company

log = structlog.get_logger(__name__)

#: One domain, many companies: there the whole host has to be the same, or the email has to name the company.
SHARED = ("myworkdayjobs.com", "myworkdaysite.com", "successfactors.com", "successfactors.eu", "sapsf.com", "sapsf.eu", "icims.com",
          "taleo.net", "avature.net", "oraclecloud.com", "darwinbox.in", "darwinbox.com", "brassring.com", "ultipro.com", "workable.com",
          "oracle.com", "workday.com", "myworkday.com", "greenhouse-mail.io")
CONFIRMS = re.compile(r"verif|confirm|activat|validat|token|magic|complete.?(registration|setup)|register", re.I)
#: A way in that is emailed instead of a password: only with a key of its own in the address, never a plain "Sign in".
WAY_IN = re.compile(r"\b(sign|log).?in\b", re.I)
KEY = re.compile(r"(?=[\w.-]*\d)(?=[\w.-]*[a-z])[\w.-]{20,}", re.I)
#: Never opened: a link that changes a password is not one that confirms an address.
RESET = re.compile(r"reset|forgot|change.?password", re.I)
OTHER = re.compile(r"unsubscrib|privacy|preferences|terms|opt.?out|support|help", re.I)
_USED: set[str] = set()


def base(host: str) -> str:
    p = (host or "").lower().split(".")
    return ".".join(p[-3:] if len(p) > 2 and len(p[-1]) == 2 and p[-2] in ("co", "com", "org", "net", "ac", "gov") else p[-2:])


def _same_site(link: str, site: str, names: bool) -> bool:
    u = urlparse(link)
    h, own = (u.hostname or "").lower(), site.lower()
    if u.scheme != "https" or not h:
        return False
    if base(h) in SHARED:  # the company's name is in the host (acme.wd5.myworkdayjobs.com), or in the email
        return h == own and h.count(".") > 2 or h.split(".")[0] == own.split(".")[0] and names or h == own and names
    return base(h) == base(own)


def read(raw: bytes, site: str, company: str) -> tuple[str, str] | None:
    """("link", address) or ("code", digits) of one email, when it is this site's."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    senders = msg["from"].addresses if msg["from"] else ()
    if len(senders) != 1:
        return None
    text, who = _text(msg), f"{senders[0].display_name} {senders[0].addr_spec} {msg['subject'] or ''}"
    names = bool(company) and names_company(company, f"{who} {text}")
    links: dict[str, str] = {}
    for part in msg.walk():
        if part.get_content_maintype() != "text":
            continue
        body = part.get_content()
        found = [(html.unescape(a), re.sub(r"<[^>]+>", " ", t)) for a, t in re.findall(r"<a\b[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", body, re.S | re.I)]
        found += [(html.unescape(a).rstrip(".,)>"), "") for a in re.findall(r"https://[^\s\"'<>]+", re.sub(r"<a\b.*?</a>", " ", body, flags=re.S | re.I))]
        for a, t in found:
            path = unquote(a.split("://", 1)[-1].partition("/")[2])
            if _same_site(a, site, names) and (CONFIRMS.search(path + " " + t) or WAY_IN.search(path + " " + t) and KEY.search(path)) and not OTHER.search(t) and not RESET.search(unquote(a) + " " + t):
                links[a.rstrip("/")] = a
    if len(links) == 1:
        return "link", links.popitem()[1]
    domain = senders[0].addr_spec.rpartition("@")[2].lower()
    if not links and names and (base(domain) == base(site) or names_company(company, re.sub(r"[.-]", " ", domain)) or base(domain) in SHARED):
        codes = set(re.findall(r"\b(?:code|passcode|otp|pin|password)\b\D{0,90}?(?<![\w#.-])(\d{4,8})(?![\w-]|\.\d)", text, re.I))
        codes |= set(re.findall(r"(?<![\w#.-])(\d{4,8}) is your\b.{0,40}\bcode\b", text, re.I))
        codes -= {str(y) for y in range(2000, 2040)}
        if len(codes) == 1:
            return "code", codes.pop()
    return None


def ready() -> bool:
    return bool(os.environ.get("ORACLE_MAIL_USER") and os.environ.get("ORACLE_MAIL_PASSWORD"))


def wait(site: str, company: str, asked: datetime, *, limit_s: float = 100, every_s: float = 5) -> tuple[str, str] | None:
    """What the site emailed since ``asked`` (with its zone); None when nothing came."""
    user, password = os.environ.get("ORACLE_MAIL_USER", ""), re.sub(r"\s", "", os.environ.get("ORACLE_MAIL_PASSWORD", ""))
    if not (user and password):
        log.warning("mail_not_set")
        return None
    end = time.monotonic() + limit_s
    while True:
        try:
            box = imaplib.IMAP4_SSL(HOST, timeout=20)
            try:
                box.login(user, password)
                box.select("INBOX", readonly=True)
                ok, got = box.search(None, "SINCE", (asked - timedelta(days=1)).strftime("%d-%b-%Y"))
                for uid in reversed(((got[0] or b"").split() if ok == "OK" else [])[-100:]):  # the newest first, as far back as the asking
                    ok, part = box.fetch(uid.decode(), "(INTERNALDATE BODY.PEEK[])")
                    whole = next((g for g in part or [] if isinstance(g, tuple)), None)
                    when = whole and imaplib.Internaldate2tuple(whole[0] + b" ".join(g for g in part if isinstance(g, bytes)))
                    if not when or datetime.fromtimestamp(time.mktime(when), timezone.utc) < asked - CLOCK_SLACK:
                        break
                    hit = read(whole[1], site, company)
                    if hit and hit[1] not in _USED:
                        _USED.add(hit[1])
                        log.info("mail_found", site=site, kind=hit[0])
                        return hit
            finally:
                box.logout()
        except (OSError, imaplib.IMAP4.error) as exc:  # the class only: its text can name the address
            log.warning("mail_failed", error=type(exc).__name__)
        if time.monotonic() + every_s >= end:
            log.info("mail_none", site=site)
            return None
        time.sleep(every_s)
