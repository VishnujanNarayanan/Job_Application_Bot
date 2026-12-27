"""The 6-digit code Oracle's career sites email before an application (#408).

The main mailbox forwards only Oracle's code emails to a second one, which this module reads over IMAP
(ORACLE_MAIL_USER, ORACLE_MAIL_PASSWORD in .env). It searches by Oracle's sender and by the words
"confirm your identity", and opens nothing else; the mailbox is opened read-only, so no email is changed, marked as
read or deleted.

A code is used only when its email is from Oracle or from the company's own address (American Express
sends its own, 2026-12-26), arrived after it was asked for, names the company applied to, and was not
used before. None: the job waits, nothing is sent.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import os
import re
import time
from datetime import datetime, timedelta, timezone

import structlog

log = structlog.get_logger(__name__)

HOST = "imap.gmail.com"
#: Only what the search asks for; _FROM decides. Oracle sends from oracle.com (Goldman Sachs: "Your verification
#: code", #432) and, for some companies, oraclecloud.com (Pearson).
SENDER = "oracle"
#: In the subject or the text: each company words its subject its own way (#432).
PHRASE = "confirm your identity"
#: The clocks of the laptop and the mail server differ a little.
CLOCK_SLACK = timedelta(seconds=20)
_FROM = re.compile(r"@(?:[\w-]+\.)*oracle(?:cloud)?\.com$", re.I)
_CODE = re.compile(r"(?<![\w-])(\d{6})(?![\w-])")
_NO_NAME = frozenset("the and of for in india limited ltd inc llc pvt private company co corp corporation group global services "
                     "technologies technology solutions bank human resources careers career oracle cloud".split())
_USED: set[str] = set()


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2} - _NO_NAME


def names_company(company: str, said: str) -> bool:
    """"JPMorganChase" is "JPMorgan Chase & Co. Human Resources"; Oracle's own jobs come from Oracle."""
    want = _words(company)
    if not want:  # only general words in its name ("Oracle"): the name as it stands
        return bool(company.strip()) and company.strip().lower() in said.lower()
    if want & _words(said):
        return True
    joined = re.sub(r"[^a-z0-9]+", "", said.lower())
    return any(len(w) > 4 and w in joined for w in want)


def _trusted(address: str, company: str) -> bool:
    """Oracle's own sender, or one at the company's domain."""
    domain = re.sub(r"[^a-z0-9]+", "", address.rpartition("@")[2].lower())
    if _FROM.search(address) or any(len(w) > 4 and w in domain for w in _words(company)):
        return True
    # A short name ("EXL") only as the start of the domain's own name: exlservice.com, never exl.other.com.
    labels = address.rpartition("@")[2].lower().split(".")
    own = labels[-3] if len(labels) > 2 and labels[-2] in ("co", "com", "org", "net") else labels[-2] if len(labels) > 1 else ""
    return any(own.startswith(w) for w in _words(company))


def _text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    text = part.get_content() if part else ""
    if part and part.get_content_type() == "text/html":
        text = re.sub(r"<(style|script)\b.*?</\1>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>|&nbsp;|&#160;", " ", text)
    return re.sub(r"\s+", " ", text)


def code_in(raw: bytes, company: str) -> str | None:
    """The code in one email, when it is Oracle's, for this company, and holds exactly one."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    senders = msg["from"].addresses if msg["from"] else ()
    if len(senders) != 1 or not _trusted(senders[0].addr_spec, company):
        return None
    text = _text(msg)
    if not names_company(company, f"{senders[0].display_name} {msg['subject'] or ''} {text}"):
        log.info("oracle_code_other_company", company=company)
        return None
    codes = set(_CODE.findall(text))
    return codes.pop() if len(codes) == 1 and re.search(r"\b(?:pass)?code\b", text, re.I) else None


def _look(box, company: str, asked: datetime) -> str | None:
    since = (asked - timedelta(days=1)).strftime("%d-%b-%Y")
    ok, found = box.search(None, "SINCE", since, "OR", "FROM", f'"{SENDER}"', "TEXT", f'"{PHRASE}"')
    ids = (found[0] or b"").split() if ok == "OK" else []
    for uid in reversed(ids[-10:]):  # the newest first
        ok, got = box.fetch(uid.decode(), "(INTERNALDATE BODY.PEEK[])")
        part = next((g for g in got or [] if isinstance(g, tuple)), None)
        if ok != "OK" or part is None:
            continue
        head = part[0] + b" ".join(g for g in got if isinstance(g, bytes))
        when = imaplib.Internaldate2tuple(head)
        if when is None or datetime.fromtimestamp(time.mktime(when), timezone.utc) < asked - CLOCK_SLACK:
            continue
        code = code_in(part[1], company)
        if code and code not in _USED:
            _USED.add(code)
            return code
    return None


def wait_for_code(company: str, asked: datetime, *, limit_s: float = 120, every_s: float = 5) -> str | None:
    """The code emailed since ``asked`` (a time with its zone), waited for. None when none came."""
    user, password = os.environ.get("ORACLE_MAIL_USER", ""), re.sub(r"\s", "", os.environ.get("ORACLE_MAIL_PASSWORD", ""))
    if not user or not password:
        log.warning("oracle_mail_not_set")
        return None
    end = time.monotonic() + limit_s
    while True:
        try:
            box = imaplib.IMAP4_SSL(HOST, timeout=20)
            try:
                box.login(user, password)
                box.select("INBOX", readonly=True)
                code = _look(box, company, asked)
            finally:
                box.logout()
        except (OSError, imaplib.IMAP4.error) as exc:  # the class only: its text can name the address
            log.warning("oracle_mail_failed", error=type(exc).__name__)
            code = None
        if code:
            log.info("oracle_code_found", company=company)  # never the code itself
            return code
        if time.monotonic() + every_s >= end:
            log.info("oracle_code_none", company=company)
            return None
        time.sleep(every_s)
