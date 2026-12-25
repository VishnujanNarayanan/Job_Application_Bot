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
    opener: re.Pattern = re.compile(r"^\s*(apply( now| for this (job|position|role)| to this job)?|i.?m interested"
                                    r"|apply with (your )?(resume|cv))\s*$", re.I)


GENERIC_SUCCESS = re.compile(
    r"thank(s| you) for (your )?(applying|application|your interest)|application (has been |was )?(received|submitted|sent)"
    r"|we.ve received your application|successfully (applied|submitted)|your application is (in|complete)", re.I)

#: "Submit", "Submit application", "Send application", "Submit my application".
SUBMIT = re.compile(r"^\s*(submit|send)( (my |your )?application)?\s*$", re.I)

SITES: dict[str, Site] = {
    "greenhouse": Site("greenhouse", SUBMIT, re.compile(GENERIC_SUCCESS.pattern + r"|/confirmation\b", re.I)),
    "lever": Site("lever", SUBMIT, re.compile(GENERIC_SUCCESS.pattern + r"|/thanks\b", re.I)),
    "ashby": Site("ashby", SUBMIT, GENERIC_SUCCESS),
    "workable": Site("workable", SUBMIT, GENERIC_SUCCESS),
    # The job page first; "I'm interested" opens the form (oneclick-ui).
    "smartrecruiters": Site("smartrecruiters", SUBMIT, re.compile(GENERIC_SUCCESS.pattern + r"|/confirmation\b|/success\b", re.I)),
    # The job page first; "Apply" (or "Apply for this job") opens the form.
    "keka": Site("keka", re.compile(SUBMIT.pattern + r"|^\s*apply\s*$", re.I), GENERIC_SUCCESS),
    "bamboohr": Site("bamboohr", SUBMIT, GENERIC_SUCCESS),
    "recruitee": Site("recruitee", re.compile(SUBMIT.pattern + r"|^\s*apply( now)?\s*$", re.I), GENERIC_SUCCESS),
    # Rippling's button says "Apply" (Forbes Advisor, 2026-12-11).
    "rippling": Site("rippling", re.compile(SUBMIT.pattern + r"|^\s*apply\s*$", re.I), GENERIC_SUCCESS),
    # SAP SuccessFactors (Wipro, HCLTech, #329): the application page's own button is "Apply"
    # (beside "Save", which only keeps the profile).
    "successfactors": Site("successfactors", re.compile(SUBMIT.pattern + r"|^\s*apply\s*$", re.I),
                           re.compile(GENERIC_SUCCESS.pattern + r"|you have (successfully )?applied|application.{0,20}complete"
                                      r"|your application for .{1,160}? has been submitted", re.I)),
    # Workday (#343): Review's own "Submit"; then "Application Submitted" (or Candidate Home).
    "workday": Site("workday", SUBMIT, re.compile(GENERIC_SUCCESS.pattern + r"|application submitted|you.ve applied"
                                                  r"|successfully submitted|/userHome\b", re.I)),
}

#: The job is gone: the site says so, or sends us to its list of openings.
CLOSED = re.compile(
    r"no longer (open|available|accepting|active|posted)|(job|position|posting|role)( ad| advert| listing)? (has been |has |is )?(closed|filled|expired)"
    r"|job you are looking for (is|was)|couldn.?t find (that|this|the) job|page (you.re looking for )?(was )?not found"
    r"|\b404\b.{0,40}not found|this job (is )?(no longer|not) available"
    # HCLTech (SuccessFactors): "You can't view this job because it's not available at this time."
    r"|(view|see|open) this (job|position|posting) because it.?s not available"
    # SuccessFactors career sites (Swiss Re): "Sorry, this position is not posted any longer."
    r"|not posted any ?(longer|more)", re.I)

#: Signs a site wants an account first: a password box, or a sign-in wall.
LOGIN = re.compile(r"sign in to (apply|continue)|log ?in to (apply|continue)|create an account to apply", re.I)

#: A challenge a person must solve: the job waits for the operator.
#: DataDome's full-page challenge (geo.captcha-delivery.com) replaces the whole page: SmartRecruiters
#: showed it on every page from 15:36 on 2026-12-14, read as "no form" and retried 3 times a job.
CAPTCHA_FRAMES = ("recaptcha/api2/bframe", "recaptcha/enterprise/bframe", "hcaptcha.com", "captcha-delivery.com")
#: An "I'm not a robot" box (shown on the form; BambooHR), or Cloudflare's "Verify you are human"
#: box (Turnstile, ~300x65; Workable showed it after Submit and the button stuck on "Submitting...").
#: The invisible kind (size=invisible) is not one.
CAPTCHA_BOXES = ("recaptcha/api2/anchor", "recaptcha/enterprise/anchor", "challenges.cloudflare.com")

#: A question put there to keep bots out: "To help us prevent automated submissions, please select the
#: word 'human'" (Blue Yonder, 2026-12-24). Like a CAPTCHA, a person's to answer: never filled.
HUMAN_CHECK = re.compile(r"(prevent|stop|avoid|block|detect)\w* (automated|automatic|bot|robot|spam)\w*( submissions?| applications?)?"
                         r"|(are|confirm|prove|verify)( that)? you( are|.re)? (a )?(human|not a (ro)?bot)|select the word .{0,3}human"
                         # Whether a bot or an AI is applying: never answered for the operator, the job is theirs to do by hand.
                         r"|\bare you (an? )?((ro)?bot\b|ai(?=\s*(\?|$|,|/|or\b))|automated)|\b(real|actual) (person|human)\b.{0,30}\bnot an? ((ro)?bot|ai)\b"
                         r"|\b(application|form|answers?|responses?)\b.{0,60}\b(submitted|completed|written|generated|filled)\b.{0,30}\b(by|using|with)\b.{0,20}\b((ro)?bot|automat\w*|ai|chatgpt|artificial intelligence)\b"
                         r"|\b(did|do|have|are|were) you\b.{0,30}\b(use[ds]?|using)\b.{0,30}\b(ai|chatgpt|artificial intelligence|automat\w*|(ro)?bot)\b.{0,50}\b(this|your|the) (job )?(application|form|answers?|responses?|resume|cover letter)\b", re.I)

#: A code sent to the operator's email before the application is accepted (some Greenhouse boards).
EMAIL_CODE = re.compile(r"(security|verification|confirmation) code|code (was |has been )?sent to (your )?e-?mail"
                        r"|enter the \d+.character code", re.I)


def kind(site: str) -> str:
    """``ats:greenhouse`` -> ``greenhouse``."""
    return (site or "").split(":", 1)[-1]


_WD_JOB = re.compile(r"^https?://([\w-]+)\.(?:[\w-]+\.)?myworkdayjobs\.com/.*/job/(?:.*/)?[^/?#]*_([^/_?#]+?)(?:/apply)?/?(?:[?#].*)?$", re.I)


def routed(site: str, job_url_direct: str | None) -> str:
    """The kind of site the application is really made on. A Phenom career site is only a front: its
    Apply button leads to the company's Workday (Cisco, Roche, State Street; 2026-12-24)."""
    if kind(site) == "phenom" and _WD_JOB.match(job_url_direct or ""):
        return "ats:workday"
    return site


#: A posting's own ending after its requisition ("R-10408866-1", "R0126078-1", "R-2026-51382-1"): a
#: small number after one of 4+ digits. After a year it is the requisition itself ("2024-15", "R-2026-12").
_WD_REPOST = re.compile(r"(?<!\d)(?!(?:19|20)\d{2}-)(\d{4,})-[1-9]\d?$")


def workday_key(url: str | None) -> tuple[str, str] | None:
    """(company, requisition) of a Workday job's address: the same job however it was found. The
    posting's own ending ("_R-10408866-1") is not part of the requisition."""
    m = _WD_JOB.match(url or "")
    if not m:
        return None
    req = _WD_REPOST.sub(r"\1", m.group(2))
    return m.group(1).lower(), req.lower()


def workday_board(job_id: str, *urls: str | None) -> str | None:
    """The company's Workday ("citi.wd5") behind a job, from its address, else its id ("workday-citi_wd5_2-26983451")."""
    for url in urls:
        if m := re.match(r"https?://([\w-]+)\.(wd\d+)\.myworkday(?:jobs|site)\.com/", url or "", re.I):
            return f"{m.group(1)}.{m.group(2)}".lower()
    m = re.match(r"workday-(.+?)[_.](wd\d+)_", job_id or "", re.I)
    return f"{m.group(1)}.{m.group(2)}".lower() if m else None


def untested_workday(site: str, tested: list[str] | None, job_id: str, *urls: str | None) -> bool:
    """A Workday company whose form has not been filled in a practice run with every answer read
    (``atsapply.workday_tested``): no real application goes there. ``tested`` None: no such list."""
    if tested is None or kind(site) != "workday":
        return False
    return workday_board(job_id, *urls) not in {str(t).lower() for t in tested}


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
    if k == "phenom" and kind(routed(site, job_url_direct)) == "workday":
        return re.sub(r"/apply/?(?=$|[?#])", "", job_url_direct)  # the job's page, as Workday's own jobs
    if k in ("lever", "ashby", "workable", "recruitee") and job_url_direct:
        return job_url_direct  # the form itself (/apply, /application, /c/new)
    return job_url_direct or job_url


#: A job in mainland China: never applied to, by either bot (operator, 2026-12-10). Hong Kong and
#: Taiwan are not in it.
CHINA = re.compile(r"\b(mainland china|china|prc|beijing|shanghai|shenzhen|guangzhou|hangzhou|chengdu|suzhou|"
                   r"nanjing|wuhan|xi.an|tianjin|dalian|xiamen|qingdao|chongqing)\b", re.I)


def in_china(location: str | None) -> bool:
    return bool(CHINA.search(location or ""))
