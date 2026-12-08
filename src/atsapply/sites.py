"""What the ATS runner needs to know about each kind of career site (#290).

Only what differs between sites lives here: where the application form is, its
Submit button, and how the site says the application went through. Filling the
form is the userscript's job on every site.

A site is applied on only when it is listed in ``atsapply.sites``: each one is
added once its zoo page (tests/e2e) and live dry runs pass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote


@dataclass(frozen=True)
class Site:
    name: str
    #: The button that sends the application (its text or aria-label).
    submit: re.Pattern
    #: The site's own words (or address) once the application is received.
    success: re.Pattern
    #: A button that opens the form when the job page shows only the advert.
    opener: re.Pattern = re.compile(r"^\s*(apply( now| for this (job|position|role))?|i.?m interested)\s*$", re.I)


GENERIC_SUCCESS = re.compile(
    r"thank(s| you) for (your )?(applying|application|your interest)|application (has been |was )?(received|submitted|sent)"
    r"|we.ve received your application|successfully (applied|submitted)|your application is (in|complete)", re.I)

SITES: dict[str, Site] = {
    "greenhouse": Site("greenhouse", re.compile(r"^\s*submit( application)?\s*$", re.I),
                       re.compile(GENERIC_SUCCESS.pattern + r"|/confirmation\b", re.I)),
    "lever": Site("lever", re.compile(r"^\s*submit( application)?\s*$", re.I),
                  re.compile(GENERIC_SUCCESS.pattern + r"|/thanks\b", re.I)),
    "ashby": Site("ashby", re.compile(r"^\s*submit( application)?\s*$", re.I), GENERIC_SUCCESS),
    "workable": Site("workable", re.compile(r"^\s*submit( application)?\s*$", re.I), GENERIC_SUCCESS),
}

#: The job is gone: the site says so, or sends us to its list of openings.
CLOSED = re.compile(
    r"no longer (open|available|accepting|active)|(job|position|posting|role) (has been |is )?(closed|filled|expired)"
    r"|job you are looking for (is|was)|couldn.?t find (that|this|the) job|page (you.re looking for )?(was )?not found"
    r"|\b404\b.{0,40}not found|this job (is )?(no longer|not) available", re.I)

#: Signs a site wants an account first: a password box, or a sign-in wall.
LOGIN = re.compile(r"sign in to (apply|continue)|log ?in to (apply|continue)|create an account to apply", re.I)

#: A challenge a person must solve: the job waits for the operator.
CAPTCHA_FRAMES = ("recaptcha/api2/bframe", "recaptcha/enterprise/bframe", "hcaptcha.com", "challenges.cloudflare.com")

#: A code sent to the operator's email before the application is accepted (some Greenhouse boards).
EMAIL_CODE = re.compile(r"(security|verification|confirmation) code|code (was |has been )?sent to (your )?e-?mail"
                        r"|enter the \d+.character code", re.I)


def kind(site: str) -> str:
    """``ats:greenhouse`` -> ``greenhouse``."""
    return (site or "").split(":", 1)[-1]


def apply_url(site: str, job_id: str, job_url: str, job_url_direct: str | None = None) -> str:
    """Where the application form is.

    Greenhouse jobs are often listed on the company's own page (``?gh_jid=``),
    which shows the form in a frame; Greenhouse's own hosted form is opened
    instead, from the board and job in the job id (``greenhouse-<board>-<id>``).
    """
    k = kind(site)
    if k == "greenhouse":
        m = re.match(r"^greenhouse-(.+)-(\d+)$", job_id or "")
        if m:
            return f"https://job-boards.greenhouse.io/embed/job_app?for={quote(m.group(1))}&token={m.group(2)}"
    if k in ("lever", "ashby", "workable") and job_url_direct:
        return job_url_direct
    return job_url_direct or job_url
