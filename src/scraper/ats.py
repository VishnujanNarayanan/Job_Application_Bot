"""Layer 2 — ATS job boards read directly (#97).

Companies' own job boards on Greenhouse, Lever, Ashby and SmartRecruiters
have public JSON endpoints that need no login (hard rule #4 / FR-15). A job
found there has a live, direct application link, and appears there before it
reaches LinkedIn or Naukri.

Each adapter turns one board's response into :class:`Posting`\\ s, and
:func:`to_job` maps a posting to the same ``AllJobs`` row JobSpy produces, so
the filters, parser, scorer and builder run on it unchanged. Everything here
is pure (body in, postings out); fetching and pacing live in the poller.

Lists that carry no description (Greenhouse, SmartRecruiters) are fetched
light, and :func:`detail_url` / :func:`parse_detail` add the description only
for the postings that survive the cheap checks, so an hourly poll stays small.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from src.state.models import AllJobs

ATSES = ("greenhouse", "lever", "ashby", "smartrecruiters", "workday",
         "recruitee", "rippling", "workable", "bamboohr", "eightfold", "oracle", "amazon", "keka",
         "successfactors", "avature", "phenom", "xmlfeed",
         "goldman", "apple")

# SmartRecruiters pages hold at most 100 postings.
SR_PAGE = 100
# Eightfold returns 10 postings a page.
EIGHTFOLD_PAGE = 10
AMAZON_PAGE = 100


@dataclass
class Posting:
    ats: str
    board_id: str
    posting_id: str
    title: str
    location: str
    # Structured fields, when the ATS gives them: ISO country code, and
    # remote True/False (None = the ATS does not say).
    country: str | None = None
    remote: bool | None = None
    posted_at: datetime | None = None
    url: str | None = None
    apply_url: str | None = None
    description: str | None = None
    company: str | None = None
    employment_type: str | None = None
    level: str | None = None
    # An ATS-side key the detail call needs besides the posting id (Phenom's jobSeqNo).
    ref: str | None = None
    # Why the detail call gave no description (#202): "http_<status>" or
    # "parse_error"; None when it was not called or succeeded.
    detail_error: str | None = None

    @property
    def job_id(self) -> str:
        # Workday board ids are tenant/wdN/site: no slashes in a job id.
        board = self.board_id.replace('/', '_')
        if self.ats == "xmlfeed":   # a feed URL: no "?", "=" or "&" in a job id (it is used in URLs)
            board = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.board_id).strip("_")
        return f"{self.ats}-{board}-{self.posting_id}"


# --- Company names ----------------------------------------------------------------
# One key per company, so a board, a LinkedIn/Naukri listing and a company
# list can be matched ("Acme Technologies Pvt Ltd" -> "acme").

# Trailing words that are not part of a board id.
SUFFIXES = {
    "pvt", "private", "ltd", "limited", "llp", "llc", "inc", "incorporated",
    "corp", "corporation", "co", "company", "plc", "gmbh", "ag", "sa", "bv",
    "technologies", "technology", "solutions", "services", "systems",
    "software", "labs", "lab", "india", "global", "group", "consulting",
    "international", "in", "of", "the", "and", "center", "centre",
    "acceleration", "north", "america", "research", "development", "com", "io",
}
def words(name: str) -> list[str]:
    s = name.lower().replace("&", " and ").replace("+", " plus ")
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return s.split()


def core_words(name: str) -> list[str]:
    w = [x for x in words(name)]
    while len(w) > 1 and w[-1] in SUFFIXES:
        w.pop()
    while len(w) > 1 and w[0] == "the":
        w.pop(0)
    return w


def key(name: str) -> str:
    return "".join(core_words(name))


# --- URLs -------------------------------------------------------------------------

def list_url(ats: str, board_id: str, *, country: str | None = None, offset: int = 0) -> str:
    """The endpoint that lists a board's open postings. Workday's is POSTed
    (:func:`workday_search`)."""
    if ats == "workday":
        tenant, shard, site = workday_parts(board_id)
        return f"{workday_host(board_id)}/wday/cxs/{tenant}/{site}/jobs"
    if ats == "oracle":
        return oracle_search_url(board_id, offset=offset, location_id=country)
    if ats == "goldman":
        # #161: Goldman Sachs' own careers site (higher.gs.com), a GraphQL search.
        return "https://api-higher.gs.com/gateway/api/v1/graphql"
    if ats == "apple":
        # #361: Apple's own careers site, a server-rendered search, India only, newest first.
        return f"https://{board_id}/en-in/search?location=india-INDC&sort=newest&page={offset // APPLE_PAGE + 1}"
    if ats == "xmlfeed":
        # #161: an employer's full XML job feed; the board id is its URL sans scheme.
        return f"https://{board_id}"
    if ats == "phenom":
        # #160: Phenom career site ("host/lang"); the search is a POST (phenom_search).
        return f"https://{board_id.split('/', 1)[0]}/widgets"
    if ats == "avature":
        # #160: Avature career portal ("host/locale/portal"), 10 a page.
        return f"https://{board_id}/SearchJobs?jobOffset={offset}"
    if ats == "successfactors":
        # The career site's JSON job search (POST, sf_search_body).
        return f"https://{board_id}/services/recruiting/v1/jobs"
    if ats == "keka":
        # The careers page: it names the org id the jobs call needs (#160).
        return f"https://{quote(board_id, safe='')}.keka.com/careers/"
    if ats == "amazon":
        # #161: Amazon's own site, one board ("amazon"), India only, newest first.
        return (f"https://www.amazon.jobs/en/search.json?country=IND&result_limit={AMAZON_PAGE}"
                f"&offset={offset}&sort=recent")
    b = quote(board_id, safe="")
    if ats == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs"
    if ats == "lever":
        return f"https://api.lever.co/v0/postings/{b}?mode=json"
    if ats == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{b}"
    if ats == "smartrecruiters":
        url = f"https://api.smartrecruiters.com/v1/companies/{b}/postings?limit={SR_PAGE}&offset={offset}"
        return f"{url}&country={country}" if country else url
    # #160: the next ATSes. Eightfold needs the company's web domain too;
    # every board seen so far is {id}.com (hsbc, netapp, netflix, insight).
    if ats == "recruitee":
        return f"https://{b}.recruitee.com/api/offers"
    if ats == "rippling":
        return f"https://api.rippling.com/platform/api/ats/v1/board/{b}/jobs"
    if ats == "workable":
        return f"https://apply.workable.com/api/v1/widget/accounts/{b}"
    if ats == "bamboohr":
        return f"https://{b}.bamboohr.com/careers/list"
    if ats == "eightfold":
        return (f"https://{b}.eightfold.ai/api/apply/v2/jobs?domain={b}.com"
                f"&location=India&num={EIGHTFOLD_PAGE}&start={offset}")
    raise ValueError(f"no adapter for {ats}")


# --- Boards from apply links (#158) -------------------------------------------------
# A LinkedIn / Naukri job's own apply link names the company's ATS board, so
# every portal job can teach us a board. Hosts where the board id is a path
# segment, and hosts where it is the subdomain.

_PATH_HOSTS = {
    "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
    "boards.eu.greenhouse.io": "greenhouse", "job-boards.eu.greenhouse.io": "greenhouse",
    # jobs.eu.lever.co boards live on Lever's EU API, which the adapter does
    # not read: left out rather than polled as 404s.
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "jobs.smartrecruiters.com": "smartrecruiters", "careers.smartrecruiters.com": "smartrecruiters",
    "apply.workable.com": "workable",
    "ats.rippling.com": "rippling",
}
_SUBDOMAIN_HOSTS = {
    "recruitee.com": "recruitee", "bamboohr.com": "bamboohr", "breezy.hr": "breezy",
    "teamtailor.com": "teamtailor", "applytojob.com": "jazzhr", "darwinbox.in": "darwinbox",
    "keka.com": "keka", "freshteam.com": "freshteam", "zohorecruit.com": "zoho_recruit",
    "zohorecruit.in": "zoho_recruit", "eightfold.ai": "eightfold",
}
# Path segments that are pages of the ATS itself, not a board.
_NOT_BOARDS = {"embed", "api", "v1", "jobs", "job_app", "o", "j", "careers", ""}
_WORKDAY = re.compile(r"^(?P<tenant>[a-z0-9-]+)\.(?P<shard>wd\d+)\.myworkdayjobs\.com$")
_WORKDAY_SITE = re.compile(r"^(?P<shard>wd\d+)\.myworkdaysite\.com$")
_LOCALE = re.compile(r"^[a-z]{2}(-[a-zA-Z]{2})?$")
# Generic subdomains that are never a customer's board.
_NOT_TENANTS = {"www", "api", "app", "careers", "jobs", "help", "support"}


def board_from_url(url: str | None) -> tuple[str, str] | None:
    """(ats, board_id) named by a job's apply link, or None. Workday's id is
    ``tenant/wdN/site``; every other id is what ``list_url`` takes."""
    from urllib.parse import parse_qs, urlsplit

    if not url:
        return None
    try:
        u = urlsplit(url.strip())
    except ValueError:
        return None
    from urllib.parse import unquote

    host = (u.hostname or "").lower()
    # Decoded: "jobs.ashbyhq.com/Anthos%20Capital" is the board "Anthos Capital".
    parts = [unquote(p) for p in u.path.split("/") if p]
    if host in _PATH_HOSTS:
        ats = _PATH_HOSTS[host]
        # boards.greenhouse.io/embed/job_app?for=acme&token=...
        if ats == "greenhouse" and parts[:1] == ["embed"]:
            board = (parse_qs(u.query).get("for") or [""])[0]
        else:
            board = parts[0] if parts else ""
        if board.lower() in _NOT_BOARDS:
            return None
        return ats, board.lower() if ats in ("smartrecruiters", "greenhouse") else board
    # SuccessFactors: career{n}.successfactors.com/career?company=acme (#160).
    if host.endswith((".successfactors.com", ".successfactors.eu")) and host.startswith("career"):
        company = (parse_qs(u.query).get("company") or [""])[0].strip()
        return ("successfactors", company) if company else None
    # Oracle HCM Candidate Experience (#160):
    # {pod}.fa.{region}.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/...
    if host.endswith(".oraclecloud.com") and "sites" in parts:
        i = parts.index("sites")
        if i + 1 < len(parts) and "CandidateExperience" in parts:
            return "oracle", f"{host}/{parts[i + 1]}"
        return None
    # iCIMS: the whole host is the board (careers-acme.icims.com) (#160).
    if host.endswith(".icims.com"):
        sub = host[: -len(".icims.com")]
        return ("icims", sub) if sub and sub not in _NOT_TENANTS else None
    m = _WORKDAY_SITE.match(host)
    if m:
        # [locale/]recruiting/{tenant}/{site}/...: read after "recruiting", so a
        # two-letter tenant ("wf") is not mistaken for a locale.
        if "recruiting" in parts:
            i = parts.index("recruiting")
            if i + 2 < len(parts):
                return "workday", f"{parts[i + 1].lower()}/{SITE_SHARD}{m['shard']}/{parts[i + 2]}"
        return None
    m = _WORKDAY.match(host)
    if m:
        site = next((p for p in parts if not _LOCALE.match(p)), None)
        if not site or site in ("wday", "job"):
            return None
        return "workday", f"{m['tenant']}/{m['shard']}/{site}"
    for suffix, ats in _SUBDOMAIN_HOSTS.items():
        if host.endswith("." + suffix):
            tenant = host[: -len(suffix) - 1].split(".")[-1]
            if tenant and tenant not in _NOT_TENANTS:
                return ats, tenant
    return None


# --- Workday (#103) ---------------------------------------------------------------
# A board is {tenant}.{wdN}.myworkdayjobs.com/{site}; its id here is
# "tenant/wdN/site". The search is an unofficial JSON POST that returns 20
# postings a page plus location facets; India is a facet value whose id
# differs per tenant, so the first page (unfiltered) is read for it.

WORKDAY_PAGE = 20


def workday_parts(board_id: str) -> tuple[str, str, str]:
    tenant, shard, site = board_id.split("/", 2)
    return tenant, shard, site


# Workday's second domain: wd1.myworkdaysite.com/recruiting/{tenant}/{site}
# (Wells Fargo, Avnet, ...). Same API; its board ids carry the shard as
# "site.wd1" ("wf/site.wd1/WellsFargoJobs").
SITE_SHARD = "site."


def workday_host(board_id: str) -> str:
    tenant, shard, _site = workday_parts(board_id)
    if shard.startswith(SITE_SHARD):
        return f"https://{shard[len(SITE_SHARD):]}.myworkdaysite.com"
    return f"https://{tenant}.{shard}.myworkdayjobs.com"


def workday_public_base(board_id: str) -> str:
    """Where a site's postings live for a person (job links)."""
    tenant, shard, site = workday_parts(board_id)
    if shard.startswith(SITE_SHARD):
        return f"{workday_host(board_id)}/recruiting/{tenant}/{site}"
    return f"{workday_host(board_id)}/{site}"


def workday_search(offset: int = 0, facets: dict | None = None) -> dict:
    return {"appliedFacets": facets or {}, "limit": WORKDAY_PAGE, "offset": offset, "searchText": ""}


def workday_india_facets(data: dict, *, country_only: bool = False) -> dict[str, list[str]]:
    """{facet parameter: [ids]} that select India, from a search response.
    A country-level value ("India") is used when there is one; otherwise every
    site whose name is in India ("India, Bengaluru", "Pune"). Empty = the
    board has no India postings. ``country_only`` leaves the sites out: a
    country's id stays the same, while the list of sites grows."""
    countries: dict[str, list[str]] = {}
    sites: dict[str, list[str]] = {}

    def walk(facet: dict, param: str | None) -> None:
        param = facet.get("facetParameter") or param
        for v in facet.get("values") or []:
            if v.get("values"):
                walk(v, param)
                continue
            name = (v.get("descriptor") or "").strip()
            if not v.get("id") or not param:
                continue
            if name.lower() == "india":
                countries.setdefault(param, []).append(v["id"])
            elif in_india(name):
                sites.setdefault(param, []).append(v["id"])

    for f in data.get("facets") or []:
        walk(f, None)
    if countries:
        # One country facet is enough; several would AND together.
        param = next(iter(countries))
        return {param: countries[param]}
    if country_only:
        return {}
    if sites:
        param = max(sites, key=lambda k: len(sites[k]))
        return {param: sites[param]}
    return {}


_POSTED_DAYS = re.compile(r"(\d+)\+?\s+days?\s+ago", re.I)


def _workday_posted(text: str | None, now: datetime) -> datetime | None:
    """"Posted Today" / "Posted Yesterday" / "Posted 3 Days Ago" /
    "Posted 30+ Days Ago" -> an approximate time; the detail's startDate
    replaces it."""
    t = (text or "").lower()
    if "today" in t:
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    m = _POSTED_DAYS.search(t)
    if m:
        return now - timedelta(days=int(m.group(1)) + (1 if "+" in t else 0))
    return None


def _workday(board_id: str, data: dict, now: datetime | None = None) -> list[Posting]:
    """Postings of an India-filtered page: every one is in India (country IN),
    even when its location says "3 Locations"."""
    now = now or datetime.now(timezone.utc)
    host = workday_host(board_id)
    _tenant, _shard, site = workday_parts(board_id)
    out = []
    for j in data.get("jobPostings") or []:
        path = j.get("externalPath") or ""
        if not path:
            continue
        ref = (j.get("bulletFields") or [None])[0] or path.rsplit("_", 1)[-1]
        loc = j.get("locationsText") or ""
        out.append(Posting(
            ats="workday", board_id=board_id, posting_id=str(ref), title=(j.get("title") or "").strip(),
            location=loc, country="IN",
            remote=True if re.search(r"\bremote\b", loc, re.I) else None,
            posted_at=_workday_posted(j.get("postedOn"), now),
            url=f"{workday_public_base(board_id)}{path}", apply_url=f"{workday_public_base(board_id)}{path}",
        ))
    return out


# --- Oracle HCM (#160) -------------------------------------------------------------
# A board is a Candidate Experience site: {host}/{siteNumber}, e.g.
# "jpmc.fa.oraclecloud.com/CX_1001". The public REST finder lists 25 a page;
# India is a location facet id per site, read from an unfiltered first call.

ORACLE_PAGE = 25


def oracle_parts(board_id: str) -> tuple[str, str]:
    host, site = board_id.split("/", 1)
    return host, site


def oracle_search_url(board_id: str, *, offset: int = 0, location_id: str | None = None,
                      limit: int = ORACLE_PAGE) -> str:
    host, site = oracle_parts(board_id)
    finder = (f"findReqs;siteNumber={site},facetsList=LOCATIONS,limit={limit},offset={offset},"
              f"sortBy=POSTING_DATES_DESC" + (f",locationId={location_id}" if location_id else ""))
    return (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            f"?onlyData=true&expand=requisitionList.secondaryLocations&finder={finder}")


def oracle_india_location(data: dict) -> str | None:
    """The site's location-facet id for India, or None (no India postings)."""
    items = data.get("items") or [{}]
    for f in items[0].get("locationsFacet") or []:
        if (f.get("Name") or "").strip().lower() == "india":
            return str(f["Id"])
    return None


def oracle_total(data: dict) -> int:
    items = data.get("items") or [{}]
    return int(items[0].get("TotalJobsCount") or 0)


def _oracle(board_id: str, data: dict) -> list[Posting]:
    host, site = oracle_parts(board_id)
    items = data.get("items") or [{}]
    out = []
    for j in items[0].get("requisitionList") or []:
        locs = [j.get("PrimaryLocation") or ""] + [x.get("Name") or "" for x in j.get("secondaryLocations") or []]
        workplace = (j.get("WorkplaceType") or j.get("WorkplaceTypeCode") or "").lower()
        url = f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j['Id']}"
        out.append(Posting(
            ats="oracle", board_id=board_id, posting_id=str(j["Id"]), title=(j.get("Title") or "").strip(),
            location=" / ".join(x for x in locs if x), country=_country(j.get("PrimaryLocationCountry")),
            remote=True if "remote" in workplace else None, posted_at=_when(j.get("PostedDate")),
            url=url, apply_url=url, employment_type=j.get("JobSchedule"),
        ))
    return out


# --- Keka (#160) --------------------------------------------------------------------
# Indian SMB/startup HR suite. The careers page names the org id; the active
# jobs (with descriptions) come from careers/api/embedjobs/default/active/{id}.

_KEKA_ORG = re.compile(r"/ats/documents/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def keka_org_id(page: str) -> str | None:
    m = _KEKA_ORG.search(page or "")
    return m.group(1) if m else None


def keka_jobs_url(board_id: str, org_id: str) -> str:
    return f"https://{quote(board_id, safe='')}.keka.com/careers/api/embedjobs/default/active/{org_id}"


def _keka(board_id: str, data: list) -> list[Posting]:
    out = []
    for j in data or []:
        locs = j.get("jobLocations") or []
        codes = {(x.get("countryCode") or "").upper() for x in locs}
        loc = " / ".join(", ".join(x for x in (l.get("city"), l.get("state"), l.get("countryCode")) if x) for l in locs)
        url = f"https://{board_id}.keka.com/careers/jobdetails/{j['id']}"
        out.append(Posting(
            ats="keka", board_id=board_id, posting_id=str(j["id"]), title=(j.get("title") or "").strip(),
            location=loc, country="IN" if "IN" in codes else (sorted(codes)[0] if codes - {""} else None),
            posted_at=_when(j.get("publishedOn")), url=url, apply_url=url,
            description=html_to_text(j.get("description")),
        ))
    return out


# --- SuccessFactors career sites (#160) ---------------------------------------------
# SAP SuccessFactors "Career Site Builder" sites on the employer's own domain
# (careers.wipro.com, careers.hcltech.com, jobs.standardchartered.com). The
# board id is that host. The site's JSON search (newest first, 10 a page)
# lists postings; where the location lives differs by site (jobLocationCountry,
# custCountryRegion, ...), so every location-like field is read. The job page
# /job/{urlTitle}/{id}-en_US/ carries the description in itemprop="description".

SF_PAGE = 10
_SF_LOCATION_KEYS = ("jobLocationShort", "jobLocationCountry", "jobLocationState", "sfstd_jobLocation_obj",
                     "custCountryRegion", "custprimecity", "city", "country", "location")


def sf_search_body(page: int = 0) -> dict:
    return {"locale": "en_US", "pageNumber": page, "sortBy": "date", "keywords": "", "location": "",
            "facetFilters": {}, "brand": "", "skills": [], "categoryId": 0, "alertId": "", "rcmCandidateId": ""}


def _sf_date(text: str | None) -> datetime | None:
    """"11/3/26" (m/d/yy) -> a date."""
    try:
        return _date_only(datetime.strptime((text or "").strip(), "%m/%d/%y"))
    except ValueError:
        return None


def _sf_strings(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [x for x in v if isinstance(x, str)]
    return []


def _successfactors(board_id: str, data: dict) -> list[Posting]:
    out = []
    for item in data.get("jobSearchResult") or []:
        j = item.get("response") or {}
        if not j.get("id"):
            continue
        texts = [re.sub(r"<[^>]+>", " ", t).strip() for k in _SF_LOCATION_KEYS for t in _sf_strings(j.get(k))]
        location = " / ".join(dict.fromkeys(t for t in texts if t))
        url_title = j.get("urlTitle") or j.get("unifiedUrlTitle") or "job"
        url = f"https://{board_id}/job/{url_title}/{j['id']}-en_US/"
        out.append(Posting(
            ats="successfactors", board_id=board_id, posting_id=str(j["id"]),
            title=(j.get("unifiedStandardTitle") or url_title.replace("-", " ")).strip(), location=location,
            country="IN" if in_india(location) else None, posted_at=_sf_date(j.get("unifiedStandardStart")),
            url=url, apply_url=url,
        ))
    return out



# Classic SuccessFactors career sites (#371): careers.ey.com, careers.sap.com,
# careers.swissre.com. The JSON search above is off there (401 "Error retrieving
# jobs" to everyone); the search page is HTML, one <tr class="data-row"> a job:
# a jobTitle-link to /[brand/]job/{slug}/{id}/, a jobLocation ("Chennai, TN, IN,
# 600113") and on most sites a jobDate ("18 Dec 2026"). Newest first, India by
# the site's own location search; 25 a page, paged with startrow.

_SFC_ROW = re.compile(r'<tr class="data-row[^"]*"[^>]*>(.*?)</tr>', re.S)
_SFC_LINK = re.compile(r'<a\b[^>]*class="jobTitle-link"[^>]*>', re.S)
_SFC_TEXT = re.compile(r'<a\b[^>]*class="jobTitle-link"[^>]*>(.*?)</a>', re.S)
_SFC_LOC = re.compile(r'<span class="jobLocation"[^>]*>(.*?)</span>', re.S)
_SFC_DATE = re.compile(r'<span class="jobDate[^"]*"[^>]*>(.*?)</span>', re.S)
_SFC_TOTAL = re.compile(r'paginationLabel[^>]*>.*?of\s*<b>\s*([\d,.]+)\s*</b>', re.S)


def sf_classic_url(board_id: str, startrow: int = 0) -> str:
    return (f"https://{board_id}/search/?q=&locationsearch=India"
            f"&sortColumn=referencedate&sortDirection=desc&startrow={startrow}")


def _sfc_text(chunk: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", chunk)).split())


def _sfc_date(text: str) -> datetime | None:
    for fmt in ("%d %b %Y", "%b %d, %Y", "%d-%b-%Y", "%Y-%m-%d"):
        try:
            return _date_only(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def parse_sf_classic(board_id: str, page: str) -> list[Posting]:
    """The jobs of one classic SuccessFactors search page."""
    out, seen = [], set()
    for row in _SFC_ROW.finditer(page):
        chunk = row.group(1)
        tag = _SFC_LINK.search(chunk)
        href = re.search(r'href="([^"]+)"', tag.group(0)) if tag else None
        pid = re.search(r"/(\d+)/?(?:[?#]|$)", href.group(1)) if href else None
        if not pid or pid.group(1) in seen:
            continue
        seen.add(pid.group(1))
        path = html.unescape(href.group(1))
        url = path if path.startswith("http") else f"https://{board_id}{path}"
        title = _sfc_text(_SFC_TEXT.search(chunk).group(1))
        loc = _SFC_LOC.search(chunk)
        location = _sfc_text(loc.group(1)) if loc else ""
        date = _SFC_DATE.search(chunk)
        out.append(Posting(
            ats="successfactors", board_id=board_id, posting_id=pid.group(1), title=title, location=location,
            country="IN" if in_india(location) else None,
            posted_at=_sfc_date(_sfc_text(date.group(1))) if date else None, url=url, apply_url=url,
        ))
    return out


def sf_classic_total(page: str) -> int:
    m = _SFC_TOTAL.search(page)
    return int(re.sub(r"\D", "", m.group(1))) if m else 0


# --- Avature career portals (#160) --------------------------------------------------
# usijobs.deloitte.com/en_US/careersUSI, jobs.siemens.com/en_US/externaljobs.
# The search page is HTML: each result links to JobDetail/[slug/]{id}, and the
# text up to the next result holds the title and location. The job page
# carries a JSON-LD JobPosting (description, datePosted, address).

AVATURE_PAGE = 10
_AV_LINK = re.compile(r'href="(https?://[^"]+?/JobDetail/(?:[^"/]+/)?(\d+))"[^>]*>(.*?)</a>', re.S)


def _avature(board_id: str, page: str) -> list[Posting]:
    out, seen = [], set()
    matches = list(_AV_LINK.finditer(page))
    for i, m in enumerate(matches):
        url, pid, label = m.group(1), m.group(2), html.unescape(re.sub(r"<[^>]+>", " ", m.group(3))).strip()
        if pid in seen or not label or label.lower() in ("learn more", "apply", "view job"):
            continue
        seen.add(pid)
        end = next((n.start() for n in matches[i + 1:] if n.group(2) != pid), m.end() + 4000)
        block = html.unescape(re.sub(r"<[^>]+>", " | ", page[m.end():end]))
        block = re.sub(r"(\s*\|\s*)+", " | ", block).strip(" |")
        out.append(Posting(
            ats="avature", board_id=board_id, posting_id=pid, title=" ".join(label.split()),
            location=block[:300], country="IN" if in_india(block) else None, url=url, apply_url=url,
        ))
    return out


def _json_ld_job(page: str) -> dict:
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                return d
    return {}


# --- Phenom career sites (#160) -----------------------------------------------------
# careers.nttdata.com and similar. Board id "host/lang" (lang e.g. en_global;
# its country part is the site's "country"). The widgets endpoint answers a
# refineSearch (India via selected_fields) and a jobDetail (by jobSeqNo). The
# search ignores date sorting, so every India page is read each poll.

PHENOM_PAGE = 100


def _phenom_parts(board_id: str) -> tuple[str, str, str]:
    host, _, lang = board_id.partition("/")
    lang = lang or "en_global"
    return host, lang, lang.split("_", 1)[-1]


def phenom_search(board_id: str, offset: int = 0) -> dict:
    _host, lang, country = _phenom_parts(board_id)
    return {"lang": lang, "deviceType": "desktop", "country": country, "pageName": "search-results",
            "ddoKey": "refineSearch", "sortBy": "Most recent", "subsearch": "", "from": offset, "jobs": True,
            "counts": True, "all_fields": ["country"], "size": PHENOM_PAGE, "clearAll": False,
            "jdsource": "facets", "isSliderEnable": False, "pageId": "page20", "siteType": "external",
            "keywords": "", "global": True, "selected_fields": {"country": ["India"]}, "locationData": {}}


def phenom_detail_body(posting: Posting) -> dict:
    _host, lang, country = _phenom_parts(posting.board_id)
    return {"lang": lang, "deviceType": "desktop", "country": country, "pageName": "job",
            "ddoKey": "jobDetail", "jobSeqNo": posting.ref, "siteType": "external"}


def phenom_total(data: dict) -> int:
    return int((data.get("refineSearch") or {}).get("totalHits") or 0)


def _phenom(board_id: str, data: dict) -> list[Posting]:
    host, lang, country = _phenom_parts(board_id)
    language = lang.split("_", 1)[0]
    out = []
    for j in ((data.get("refineSearch") or {}).get("data") or {}).get("jobs") or []:
        if not j.get("jobId"):
            continue
        url = f"https://{host}/{country}/{language}/job/{j['jobId']}"
        out.append(Posting(
            ats="phenom", board_id=board_id, posting_id=str(j["jobId"]), title=(j.get("title") or "").strip(),
            location=j.get("location") or j.get("cityStateCountry") or "",
            country="IN" if (j.get("country") or "").lower() == "india" else _country(j.get("country")),
            posted_at=_when(str(j.get("postedDate") or "").replace("+0000", "+00:00")),
            url=url, apply_url=j.get("applyUrl") or url, employment_type=j.get("type"), ref=j.get("jobSeqNo"),
        ))
    return out


# --- XML job feeds (#161) -----------------------------------------------------------
# Some employers publish every open job as one Indeed-style XML feed
# (Cognizant: careers.cognizant.com/global-en/jobs/xml/?rss=true, 2,100 jobs,
# descriptions included). <job> elements with title, date, referencenumber /
# requisitionid, url, company, city, state, country, description. Filters in
# the URL are ignored by such feeds, so India is picked from <country>.

def _xmlfeed(board_id: str, body: str) -> list[Posting]:
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    root = ET.fromstring(body.encode("utf-8"))

    def text(el, *names):
        for n in names:
            v = el.findtext(n)
            if v and v.strip():
                return v.strip()
        return ""

    out = []
    for j in root.iter("job"):
        pid = text(j, "referencenumber", "requisitionid", "apijobid", "id")
        if not pid:
            continue
        country = text(j, "country")
        location = ", ".join(x for x in (text(j, "city"), text(j, "state"), country) if x)
        try:
            posted = parsedate_to_datetime(text(j, "date", "pubDate"))
        except (TypeError, ValueError):
            posted = None
        url = text(j, "url", "link")
        out.append(Posting(
            ats="xmlfeed", board_id=board_id, posting_id=pid, title=text(j, "title"), location=location,
            country=_country(country), posted_at=posted, url=url, apply_url=url,
            description=html_to_text(text(j, "description")) or None, company=text(j, "company") or None,
            employment_type=text(j, "jobtype") or None,
        ))
    return out


# --- Goldman Sachs (#161) -----------------------------------------------------------
# higher.gs.com: the page's own GraphQL query (GetRoles), India-filtered, 20 a
# page; the role page /roles/{sourceId} embeds descriptionHtml in its Next.js
# data. No posting date is exposed: first seen stands in for it.

GOLDMAN_PAGE = 20
_GS_QUERY = ("query GetRoles($searchQueryInput: RoleSearchQueryInput!) { roleSearch(searchQueryInput: "
             "$searchQueryInput) { totalCount items { roleId corporateTitle jobTitle jobFunction locations "
             "{ primary state country city } status division externalSource { sourceId } } } }")


def goldman_search(page: int = 0) -> dict:
    return {"operationName": "GetRoles", "query": _GS_QUERY, "variables": {"searchQueryInput": {
        "page": {"pageSize": GOLDMAN_PAGE, "pageNumber": page},
        "sort": {"sortStrategy": "POSTED_DATE", "sortOrder": "DESC"},
        "filters": [{"filterCategoryType": "LOCATION", "filters": [{"filter": "India", "subFilters": []}]}],
        "experiences": ["EARLY_CAREER", "PROFESSIONAL"], "searchTerm": ""}}}


def goldman_total(data: dict) -> int:
    return int((((data.get("data") or {}).get("roleSearch")) or {}).get("totalCount") or 0)


def _goldman(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in (((data.get("data") or {}).get("roleSearch")) or {}).get("items") or []:
        src = (j.get("externalSource") or {}).get("sourceId") or j.get("roleId")
        if not src:
            continue
        locs = j.get("locations") or []
        loc = " / ".join(", ".join(x for x in (l.get("city"), l.get("state"), l.get("country")) if x) for l in locs)
        url = f"https://higher.gs.com/roles/{src}"
        out.append(Posting(
            ats="goldman", board_id=board_id, posting_id=str(src), title=(j.get("jobTitle") or "").strip(),
            location=loc, country="IN" if any((l.get("country") or "") == "India" for l in locs) else None,
            url=url, apply_url=url, company="Goldman Sachs", level=j.get("corporateTitle"),
        ))
    return out


# --- Apple (#361) -------------------------------------------------------------------
# jobs.apple.com renders its search and role pages on the server, with the data in
# window.__staticRouterHydrationData: 20 roles a page, one row per place.

APPLE_PAGE = 20
_APPLE_DATA = re.compile(r'__staticRouterHydrationData = JSON\.parse\(("(?:[^"\\]|\\.)*")\)')


def _apple_data(body: str, part: str) -> dict:
    m = _APPLE_DATA.search(body)
    data = json.loads(json.loads(m.group(1))) if m else {}
    found = (data.get("loaderData") or {}).get(part)
    if not isinstance(found, dict):
        raise ValueError(f"apple: no {part} data on the page")
    return found


def apple_total(body: str) -> int:
    return int(_apple_data(body, "search").get("totalRecords") or 0)


def _apple(board_id: str, body: str) -> list[Posting]:
    """One row per role and place, as listed: the poller joins a role's places."""
    out = []
    for j in _apple_data(body, "search").get("searchResults") or []:
        pid = str(j.get("positionId") or "")
        if not pid:
            continue
        places = [", ".join(dict.fromkeys(x for x in (l.get("name"), l.get("countryName")) if x)) for l in j.get("locations") or []]
        url = f"https://{board_id}/en-in/details/{pid}/{j.get('transformedPostingTitle') or ''}".rstrip("/")
        out.append(Posting(
            ats="apple", board_id=board_id, posting_id=pid, title=(j.get("postingTitle") or "").strip(),
            location=" / ".join(places), country="IN", remote=True if j.get("homeOffice") else None,
            # A standing role ("PIPE-...", mostly shops) is dated today every day: no real date.
            posted_at=None if j.get("managedPipelineRole") else _when(j.get("postDateInGMT")),
            url=url, apply_url=url, company="Apple",
        ))
    return out


def sf_total(data: dict) -> int:
    return int(data.get("totalJobs") or 0)


def _amazon_date(text: str | None) -> datetime | None:
    try:
        return _date_only(datetime.strptime(" ".join((text or "").split()), "%B %d, %Y"))
    except ValueError:
        return None


def _amazon(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("jobs") or []:
        parts = [html_to_text(j.get(k)) for k in ("description", "basic_qualifications", "preferred_qualifications")]
        heads = ("", "## Basic qualifications\n\n", "## Preferred qualifications\n\n")
        desc = "\n\n".join(h + t for h, t in zip(heads, parts) if t)
        url = f"https://www.amazon.jobs{j.get('job_path') or ''}"
        out.append(Posting(
            ats="amazon", board_id=board_id, posting_id=str(j.get("id_icims") or j.get("id")),
            title=(j.get("title") or "").strip(), location=j.get("normalized_location") or j.get("location") or "",
            country=_country(j.get("country_code")), posted_at=_amazon_date(j.get("posted_date")),
            url=url, apply_url=url, description=desc or None, company=j.get("company_name") or "Amazon",
            employment_type=j.get("job_schedule_type"),
        ))
    return out


def detail_url(posting: Posting) -> str | None:
    """Where the description is, for lists that leave it out; else None."""
    if posting.description is not None:
        return None
    if posting.ats in ("successfactors", "avature", "goldman", "apple"):
        return posting.url
    if posting.ats == "phenom":   # POSTed with phenom_detail_body
        return list_url("phenom", posting.board_id)
    if posting.ats == "oracle":
        host, site = oracle_parts(posting.board_id)
        return (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
                f'?expand=all&onlyData=true&finder=ById;Id="{posting.posting_id}",siteNumber={site}')
    if posting.ats == "workday":
        tenant, _shard, site = workday_parts(posting.board_id)
        host = workday_host(posting.board_id)
        path = (posting.url or "").split(f"/{site}", 1)[-1]
        return f"{host}/wday/cxs/{tenant}/{site}{path}"
    b = quote(posting.board_id, safe="")
    if posting.ats == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs/{posting.posting_id}"
    if posting.ats == "smartrecruiters":
        return f"https://api.smartrecruiters.com/v1/companies/{b}/postings/{posting.posting_id}"
    if posting.ats == "rippling":
        return f"https://api.rippling.com/platform/api/ats/v1/board/{b}/jobs/{posting.posting_id}"
    if posting.ats == "workable":
        return f"https://apply.workable.com/api/v2/accounts/{b}/jobs/{posting.posting_id}"
    if posting.ats == "bamboohr":
        return f"https://{b}.bamboohr.com/careers/{posting.posting_id}/detail"
    if posting.ats == "eightfold":
        return f"https://{b}.eightfold.ai/api/apply/v2/jobs/{posting.posting_id}?domain={b}.com"
    return None


# --- Company names (#182) ------------------------------------------------------------
# Most lists name no company, so a board with no ats_boards name showed its id,
# tidied: Oracle pods ("Fa Etvl Saasfaprod1" for Zensar, "Hcbt" for Kotak),
# Workday tenants ("Wf", "Pwc", Avanade jobs as "Accenture"). The board's own
# careers page names the company; read once per board and saved.

def name_page_url(ats: str, board_id: str) -> str | None:
    """A page of the board's whose title names the company; None when the
    list itself names it (Greenhouse, SmartRecruiters, Workable, ...)."""
    b = quote(board_id, safe="")
    if ats == "oracle":
        host, site = oracle_parts(board_id)
        return f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}"
    if ats == "workday":
        return workday_public_base(board_id)
    # Keka is left out: its careers page is filled in by script and names
    # nobody (2026-11-05); its slugs read as names ("signzy").
    pages = {"lever": f"https://jobs.lever.co/{b}", "ashby": f"https://jobs.ashbyhq.com/{b}",
             "rippling": f"https://ats.rippling.com/{b}/jobs", "bamboohr": f"https://{b}.bamboohr.com/careers"}
    return pages.get(ats)


_META_NAME = [re.compile(p, re.I | re.S) for p in (
    r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']*)',
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']og:site_name',
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']*)',
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']og:title',
    r"<title[^>]*>(.*?)</title>")]
_NAME_PREFIX = re.compile(r"^(?:(?:careers?|jobs?|work(?:ing)?|life|job listings)\s+(?:at|with|@)\s+|"
                          r"join\s+(?:us\s+at\s+)?|jobs\s+(?=\w))", re.I)
_NAME_SUFFIX = re.compile(
    r"\s*(?:[-|–—:,]\s*)?(?:(?:additional|external|global|professional|experienced|official)\s+)*"
    r"(?:career(?:s)?(?:\s+(?:site|page|portal|home))?|jobs?(?:\s+(?:site|board|portal|page))?|"
    r"open\s+(?:positions|roles)|opportunities|recruiting|recruitment(?:\s+team)?|talent\s+community|"
    r"talent\s+acquisition|candidate\s+experience(?:\s+(?:site|page))?|external|v\d+)\s*$", re.I)
# Titles that name the platform, the page or a team, not the employer.
_NOT_A_NAME = re.compile(
    r"^(?:|home|welcome|search|search jobs|job search|jobs|careers|workday|oracle|oracle cloud|lever|ashby|"
    r"rippling|keka|bamboohr|recruitee|candidate experience(?: page)?|sign in|error|page not found|not found|"
    r"hr|llp|alumni|campus|lateral|our vacancies|join us|"
    r"india|global|international|us|usa|uk|emea|apac|americas|europe|asia|mexico|canada|china|japan)$", re.I)


def _tidy_title(name: str) -> str:
    name = " ".join(html.unescape(name).replace("_", " ").split())
    m = re.match(r"^career\s+site\s*\((.+)\)$", name, re.I)   # "Career Site(Servify)"
    if m:
        name = m.group(1)
    name = _NAME_PREFIX.sub("", name)
    for _ in range(4):
        name = _NAME_SUFFIX.sub("", name).strip(" -|:–—,")
    return name


def page_name(body: str) -> str | None:
    """The company a careers page names: og:site_name, else og:title, else
    <title>, without "Careers"/"Jobs" wording ("Zensar Careers" -> "Zensar",
    "Kotak Additional Career Site" -> "Kotak"). Of "Verisk Careers | Verisk"
    the first part that names someone."""
    for pattern in _META_NAME:
        m = pattern.search(body or "")
        if not m:
            continue
        for part in re.split(r"\s+[|–—]\s+|\s+-\s+", m.group(1)):
            name = _tidy_title(part)
            if not _NOT_A_NAME.match(name) and len(name) <= 60:
                return name
    return None


_OG_IMAGE_HOST = re.compile(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']https?://([^/"\':]+)', re.I)
_NOT_EMPLOYER_DOMAIN = {"oracle", "oraclecloud", "myworkday", "myworkdayjobs", "workday", "lever", "ashbyhq",
                        "rippling", "keka", "bamboohr", "cloudfront", "amazonaws", "googleusercontent", "akamaized",
                        "imgur", "emmi", "wp", "squarespace", "wixstatic", "hubspot", "ctfassets"}


def _logo_name(body: str) -> str | None:
    """The domain an Oracle site's logo is on (cdn.tradeweb.com -> "Tradeweb")."""
    m = _OG_IMAGE_HOST.search(body or "")
    if not m:
        return None
    parts = m.group(1).lower().split(".")
    # The registrable label: "tradeweb" of cdn.tradeweb.com, "kotak" of www.kotak.co.in.
    second_level = len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov")
    label = parts[-3] if second_level else (parts[-2] if len(parts) >= 2 else "")
    if len(label) <= 2 or label in _NOT_EMPLOYER_DOMAIN:
        return None
    return label.capitalize()


# "Professional Careers at Kyndryl", "Current openings at StockTwits".
_AT_COMPANY = re.compile(r"^.*?\b(?:careers?|opportunities|openings|positions|roles|jobs?|vacancies)\s+(?:at|with)\s+(.+?)[.!]?$",
                         re.I)
_LEGAL = re.compile(r"(?:,?\s+(?:inc|llc|pllc|ltd|limited|corp|corporation|gmbh|plc|pvt|private)\.?)+\s*$", re.I)


def fit_name(ats: str, board_id: str, name: str | None) -> str | None:
    """A page title as the board's company name, or None. Outside Oracle the
    name must resemble the board's own id: Rippling and Workday pages are
    often titled with a slogan ("Come work with us!", "Confidence at every
    turn"). Oracle ids are pod codes that resemble nothing; its titles name
    the employer (252 of 262 boards, 2026-11-05)."""
    if not name:
        return None
    m = _AT_COMPANY.match(name)
    if m:
        name = m.group(1)
    name = _LEGAL.sub("", html.unescape(name)).strip(" ,.-")
    if not name or _NOT_A_NAME.match(name) or len(name) > 60:
        return None
    if ats == "oracle":
        return name
    slug = re.sub(r"[^a-z0-9]", "", board_id.lower())
    k = re.sub(r"[^a-z0-9]", "", name.lower())
    first = re.sub(r"[^a-z0-9]", "", name.split()[0].lower())
    # "PPA" for Progressive Physician Associates, "uei" for Universal Electronics Inc.
    initials = "".join(w[0] for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("of", "and", "the", "for"))
    if len(k) >= 3 and (k in slug or slug in k or (len(first) >= 4 and first in slug)):
        return name
    if len(initials) >= 2 and (slug.startswith(initials) or initials.startswith(slug)) and len(slug) >= 2:
        return name
    import difflib

    return name if difflib.SequenceMatcher(None, k, slug).ratio() >= 0.75 else None


def board_page_name(ats: str, body: str, board_id: str = "") -> str | None:
    """The company a board's careers page names (:func:`page_name`, checked
    by :func:`fit_name`); for an Oracle site titled only "Candidate
    Experience site", the domain its logo is on."""
    name = fit_name(ats, board_id, page_name(body))
    if name or ats != "oracle":
        return name
    return _logo_name(body)


_KNOWN_NAMES: dict | None = None


def known_name(ats: str, board_id: str) -> str | None:
    """The name config/ats_company_names.yaml gives a Workday tenant or an
    Oracle pod whose id is not readable ("wf" -> "Wells Fargo")."""
    global _KNOWN_NAMES
    if _KNOWN_NAMES is None:
        from pathlib import Path

        import yaml

        f = Path(__file__).resolve().parents[2] / "config" / "ats_company_names.yaml"
        _KNOWN_NAMES = yaml.safe_load(f.read_text()) if f.exists() else {}
    if ats == "workday":
        ident = workday_parts(board_id)[0]
    elif ats == "oracle":
        ident = oracle_parts(board_id)[0].split(".")[0]
    else:
        return None
    return ((_KNOWN_NAMES or {}).get(ats) or {}).get(ident.lower())


# --- Parsing ----------------------------------------------------------------------

def html_to_text(raw: str | None) -> str | None:
    """HTML (possibly entity-escaped, as Greenhouse sends it) to the markdown
    JobSpy stores in ``jd_text``."""
    if not raw:
        return None
    from jobspy.util import markdown_converter

    text = markdown_converter(html.unescape(raw))
    return (text or "").strip() or None


class PostedDate(datetime):
    """A posting date with no time of day (#180), held as midnight UTC.

    Oracle ``PostedDate``, SuccessFactors ``unifiedStandardStart``, Workable
    ``published_on``, BambooHR ``datePosted``, Amazon, Avature and Workday's
    ``startDate`` give only the date (some as a timestamp at 00:00:00, see
    :func:`_when`). Stored as midnight, a job posted at
    14:00 IST and found within the hour looks 9-14 hours old and loses
    recency. The type is the flag, so it survives every ``x or
    posting.posted_at`` fallback: :func:`effective_posted_at` gives a same-day
    one the board's previous check as its time.
    """


def _date_only(dt: datetime) -> PostedDate:
    """Midnight of ``dt``'s date, in its own zone (UTC when it has none)."""
    return PostedDate(dt.year, dt.month, dt.day, tzinfo=dt.tzinfo or timezone.utc)


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

#: A date-only posting first seen within this long after its date's midnight
#: was posted that day, so the board's previous check stands in for the hour.
SAME_DAY = timedelta(hours=24)


def effective_posted_at(posted: datetime | None, first_seen: datetime | None,
                        now: datetime, previous_check: datetime | None = None) -> datetime | None:
    """The time scoring should read as "posted" (#180).

    A date-only posting first seen on its own date takes the board's previous
    check (``previous_check``): the earliest it can have been posted, since
    that check did not list it. Never earlier than the date's midnight, never
    later than when it was first seen or ``now``. This was chosen over the
    first-seen time (operator, 2026-12-03): after a gap in polling, first-seen
    made a posting hours old look brand new (41 verdicts flipped on the day
    of a catch-up poll); the previous check stays honest, and in normal
    polling is at most one check interval early.

    With no previous check (a board's first poll) the date is kept, as is an
    older posting's: the date is all there is. A posting with a real time is
    returned unchanged.
    """
    if (not isinstance(posted, PostedDate) or first_seen is None or previous_check is None
            or first_seen - posted >= SAME_DAY):
        return posted
    out = min(max(previous_check, posted), first_seen, now)
    return datetime.fromtimestamp(out.timestamp(), timezone.utc)


def _when(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, str) and _ISO_DATE.fullmatch(value.strip()):
        try:
            return _date_only(datetime.fromisoformat(value.strip()))
        except ValueError:
            return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OSError, OverflowError):
        return None
    dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    # A date written as a timestamp: Workable's detail sends "published":
    # "2026-09-21T00:00:00.000Z" for a job its list dates 2026-09-21. A real
    # posting time that falls on the exact second of midnight is rare enough
    # that a zero time of day in a string means "date only".
    if isinstance(value, str) and (dt.hour, dt.minute, dt.second, dt.microsecond) == (0, 0, 0, 0):
        return _date_only(dt)
    return dt


def _country(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if text in ("in", "ind", "india"):
        return "IN"
    if len(text) == 2 and text.isalpha():
        return text.upper()
    # A country name, not a placeholder such as "Remote".
    return None if text in ("", "remote", "anywhere", "global") else text.title()


def _greenhouse(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("jobs") or []:
        loc = (j.get("location") or {}).get("name") or ""
        out.append(Posting(
            ats="greenhouse", board_id=board_id, posting_id=str(j["id"]),
            title=j.get("title") or "", location=loc,
            remote=True if re.search(r"\bremote\b", loc, re.I) else None,
            # first_published, never updated_at: an edit must not make an old
            # job look new.
            posted_at=_when(j.get("first_published")),
            url=j.get("absolute_url"), apply_url=j.get("absolute_url"),
            description=html_to_text(j["content"]) if j.get("content") else None,
            company=j.get("company_name"),
        ))
    return out


def _lever(board_id: str, data: list) -> list[Posting]:
    out = []
    for j in data or []:
        cats = j.get("categories") or {}
        locs = cats.get("allLocations") or [cats.get("location") or ""]
        parts = [j.get("descriptionPlain") or ""]
        for block in j.get("lists") or []:
            parts.append(block.get("text") or "")
            parts.append(html_to_text(block.get("content")) or "")
        parts.append(j.get("additionalPlain") or "")
        wt = (j.get("workplaceType") or "").lower()
        out.append(Posting(
            ats="lever", board_id=board_id, posting_id=str(j["id"]),
            title=j.get("text") or "", location=" / ".join(x for x in locs if x),
            country=_country(j.get("country")) if j.get("country") else None,
            remote=True if wt == "remote" else (False if wt in ("onsite", "on-site", "hybrid") else None),
            posted_at=_when(j.get("createdAt")),
            url=j.get("hostedUrl"), apply_url=j.get("applyUrl") or j.get("hostedUrl"),
            description="\n\n".join(p.strip() for p in parts if p and p.strip()) or None,
            employment_type=cats.get("commitment"),
        ))
    return out


def _ashby(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("jobs") or []:
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [x.get("location") or "" for x in j.get("secondaryLocations") or []]
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        countries = {_country(addr.get("addressCountry"))} | {
            _country(((x.get("address") or {}).get("postalAddress") or {}).get("addressCountry"))
            for x in j.get("secondaryLocations") or []}
        out.append(Posting(
            ats="ashby", board_id=board_id, posting_id=str(j["id"]),
            title=(j.get("title") or "").strip(), location=" / ".join(x for x in locs if x),
            country="IN" if "IN" in countries else _country(addr.get("addressCountry")),
            remote=bool(j.get("isRemote")) or (j.get("workplaceType") or "").lower() == "remote",
            posted_at=_when(j.get("publishedAt")),
            url=j.get("jobUrl"), apply_url=j.get("applyUrl") or j.get("jobUrl"),
            description=(j.get("descriptionPlain") or "").strip() or html_to_text(j.get("descriptionHtml")),
            employment_type=j.get("employmentType"),
        ))
    return out


def _smartrecruiters(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("content") or []:
        loc = j.get("location") or {}
        out.append(Posting(
            ats="smartrecruiters", board_id=board_id, posting_id=str(j["id"]),
            title=j.get("name") or "",
            location=loc.get("fullLocation") or ", ".join(
                str(loc[k]) for k in ("city", "region", "country") if loc.get(k)),
            country=_country(loc.get("country")) if loc.get("country") else None,
            remote=bool(loc.get("remote")) if "remote" in loc else None,
            posted_at=_when(j.get("releasedDate")),
            url=f"https://jobs.smartrecruiters.com/{quote(board_id, safe='')}/{j['id']}",
            company=(j.get("company") or {}).get("name"),
            employment_type=(j.get("typeOfEmployment") or {}).get("label"),
            level=(j.get("experienceLevel") or {}).get("label"),
        ))
    return out


def _recruitee(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("offers") or []:
        locs = j.get("locations") or []
        codes = {(x.get("country_code") or "").upper() for x in locs}
        desc = "\n\n".join(t for t in (html_to_text(j.get("description")), html_to_text(j.get("requirements"))) if t)
        out.append(Posting(
            ats="recruitee", board_id=board_id, posting_id=str(j["id"]), title=(j.get("title") or "").strip(),
            location=j.get("location") or " / ".join(x.get("name") or "" for x in locs),
            country="IN" if "IN" in codes else _country(j.get("country_code") or j.get("country")),
            remote=bool(j.get("remote")) or None,
            posted_at=_when((j.get("published_at") or j.get("created_at") or "").replace(" UTC", "+00:00")),
            url=j.get("careers_url"), apply_url=j.get("careers_apply_url") or j.get("careers_url"),
            description=desc or None, company=j.get("company_name"),
            employment_type=j.get("employment_type_code"),
        ))
    return out


def _rippling(board_id: str, data: list) -> list[Posting]:
    out = []
    for j in data or []:
        loc = (j.get("workLocation") or {}).get("label") or ""
        out.append(Posting(
            ats="rippling", board_id=board_id, posting_id=str(j["uuid"]), title=(j.get("name") or "").strip(),
            location=loc, remote=True if re.search(r"\bremote\b", loc, re.I) else None,
            url=j.get("url"), apply_url=j.get("url"),
        ))
    return out


def _workable(board_id: str, data: dict) -> list[Posting]:
    out = []
    # The account's name, at the top of the widget response (#182).
    company = (data.get("name") or "").strip() or None
    for j in data.get("jobs") or []:
        locs = j.get("locations") or []
        codes = {(x.get("countryCode") or "").upper() for x in locs}
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        out.append(Posting(
            ats="workable", board_id=board_id, posting_id=str(j["shortcode"]), title=(j.get("title") or "").strip(),
            location=loc, country="IN" if "IN" in codes else _country(j.get("country")),
            remote=True if j.get("telecommuting") else None,
            posted_at=_when(j.get("published_on")),
            url=j.get("url"), apply_url=j.get("application_url") or j.get("url"),
            employment_type=j.get("employment_type"), company=company,
        ))
    return out


def _bamboohr(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("result") or []:
        loc = j.get("location") or {}
        ats_loc = j.get("atsLocation") or {}
        place_text = ", ".join(x for x in (loc.get("city") or ats_loc.get("city"), loc.get("state") or ats_loc.get("state"),
                                            ats_loc.get("country")) if x)
        out.append(Posting(
            ats="bamboohr", board_id=board_id, posting_id=str(j["id"]), title=(j.get("jobOpeningName") or "").strip(),
            location=place_text, country=_country(ats_loc.get("country")) if ats_loc.get("country") else None,
            remote=True if j.get("isRemote") else None,
            url=f"https://{board_id}.bamboohr.com/careers/{j['id']}",
            apply_url=f"https://{board_id}.bamboohr.com/careers/{j['id']}",
            employment_type=j.get("employmentType"),
        ))
    return out


def _eightfold(board_id: str, data: dict) -> list[Posting]:
    out = []
    for j in data.get("positions") or []:
        locs = j.get("locations") or [j.get("location") or ""]
        out.append(Posting(
            ats="eightfold", board_id=board_id, posting_id=str(j["id"]),
            title=(j.get("posting_name") or j.get("name") or "").strip(), location=" / ".join(x for x in locs if x),
            remote=True if (j.get("work_location_option") or "").lower() == "remote" else None,
            posted_at=_when(j.get("t_create")),
            url=j.get("canonicalPositionUrl"), apply_url=j.get("canonicalPositionUrl"),
        ))
    return out


_PARSERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby,
            "smartrecruiters": _smartrecruiters, "workday": _workday, "recruitee": _recruitee,
            "rippling": _rippling, "workable": _workable, "bamboohr": _bamboohr, "eightfold": _eightfold,
            "oracle": _oracle, "amazon": _amazon, "keka": _keka, "successfactors": _successfactors,
            "phenom": _phenom, "goldman": _goldman}


def parse_list(ats: str, board_id: str, body: str) -> list[Posting]:
    if ats == "avature":   # an HTML search page
        return _avature(board_id, body)
    if ats == "apple":   # likewise
        return _apple(board_id, body)
    if ats == "xmlfeed":   # an XML feed
        try:
            return _xmlfeed(board_id, body)
        except Exception as exc:  # noqa: BLE001 - xml.etree's ParseError and kin
            raise ValueError(f"xmlfeed/{board_id}: not a job feed") from exc
    """A board's postings from its list response. Raises ValueError when the
    body is not the expected JSON, so a changed API fails loudly per board."""
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise ValueError(f"{ats}/{board_id}: not JSON") from exc
    expected = list if ats in ("lever", "rippling", "keka") else dict
    if not isinstance(data, expected):
        raise ValueError(f"{ats}/{board_id}: unexpected {type(data).__name__}")
    return _PARSERS[ats](board_id, data)


def sr_total(body: str) -> int:
    """SmartRecruiters' total for the query, to page through it."""
    try:
        return int(json.loads(body).get("totalFound") or 0)
    except (ValueError, AttributeError):
        return 0


def _sf_description(page: str) -> str | None:
    """The itemprop="description" blocks of a SuccessFactors job page."""
    parts = []
    for m in re.finditer(r'itemprop="description"[^>]*>', page):
        start = m.end()
        nxt = page.find('itemprop="', start)
        chunk = page[start:nxt if nxt > 0 else start + 20000]
        text = html_to_text(chunk)
        if text and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts) or None


def parse_detail(posting: Posting, body: str) -> None:
    """Fill ``posting`` from its detail response: description, and the apply
    link SmartRecruiters only gives there."""
    if posting.ats == "successfactors":   # an HTML page, not JSON
        posting.description = _sf_description(body)
        return
    if posting.ats == "apple":
        job = _apple_data(body, "jobDetails").get("jobsData") or {}
        parts = [f"{head}{html_to_text(job.get(k))}" for k, head in (
            ("jobSummary", ""), ("description", "## Description\n\n"),
            ("minimumQualifications", "## Minimum qualifications\n\n"),
            ("preferredQualifications", "## Preferred qualifications\n\n")) if job.get(k)]
        posting.description = "\n\n".join(parts) or None
        return
    if posting.ats == "goldman":   # the role page's Next.js data
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', body, re.S)
        found = re.search(r'"descriptionHtml"\s*:\s*("(?:[^"\\]|\\.)*")', m.group(1)) if m else None
        posting.description = html_to_text(json.loads(found.group(1))) if found else None
        return
    if posting.ats == "avature":   # HTML: a JSON-LD JobPosting, or plain sections
        job = _json_ld_job(body)
        if job:
            posting.description = html_to_text(job.get("description"))
            posting.posted_at = _when(job.get("datePosted")) or posting.posted_at
            posting.employment_type = _as_text(job.get("employmentType")) or posting.employment_type
            return
        # No JSON-LD (Siemens): the description is the second content section,
        # the date a "Posted since 03-Nov-2026" field.
        m = re.search(r'id="section1__content"[^>]*>(.*?)(?:<div[^>]+id="section2__content"|Apply\s*</a>|$)', body, re.S)
        posting.description = html_to_text(m.group(1)) if m else None
        d = re.search(r"Posted since\s*(?:<[^>]+>\s*)*(\d{1,2}-[A-Za-z]{3}-\d{4})", body)
        if d:
            try:
                posting.posted_at = _date_only(datetime.strptime(d.group(1), "%d-%b-%Y"))
            except ValueError:
                pass
        return
    data = json.loads(body)
    if posting.ats == "greenhouse":
        posting.description = html_to_text(data.get("content"))
        # Structured offices: a vague board location ("Hybrid") often names
        # the office here.
        offices = [o.get("location") or o.get("name") or "" for o in data.get("offices") or []]
        if any(INDIA.search(o) for o in offices):
            posting.country = "IN"
    elif posting.ats == "smartrecruiters":
        sections = (data.get("jobAd") or {}).get("sections") or {}
        parts = []
        for key in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"):
            sec = sections.get(key) or {}
            text = html_to_text(sec.get("text"))
            if text:
                parts.append(f"## {sec.get('title') or key}\n\n{text}")
        posting.description = "\n\n".join(parts) or None
        posting.apply_url = data.get("applyUrl") or posting.apply_url
        posting.url = data.get("postingUrl") or posting.url
    elif posting.ats == "rippling":
        d = data.get("description") or {}
        posting.description = "\n\n".join(t for t in (html_to_text(d.get("role")), html_to_text(d.get("company"))) if t) or None
        posting.posted_at = _when(data.get("createdOn")) or posting.posted_at
        posting.employment_type = (data.get("employmentType") or {}).get("id") or posting.employment_type
        locs = data.get("workLocations") or []
        if locs and not posting.location:
            posting.location = " / ".join(locs)
    elif posting.ats == "workable":
        posting.description = "\n\n".join(
            t for t in (html_to_text(data.get("description")), html_to_text(data.get("requirements"))) if t) or None
        posting.posted_at = _when(data.get("published")) or posting.posted_at
        if data.get("remote"):
            posting.remote = True
    elif posting.ats == "bamboohr":
        job = (data.get("result") or {}).get("jobOpening") or {}
        posting.description = html_to_text(job.get("description"))
        posting.posted_at = _when(job.get("datePosted")) or posting.posted_at
        country = ((job.get("atsLocation") or {}).get("country"))
        if country:
            posting.country = _country(country)
        # "India - Salaried" says where the role is when the location does not.
        if in_india(job.get("employmentStatusLabel")):
            posting.country = "IN"
    elif posting.ats == "phenom":
        job = ((data.get("jobDetail") or {}).get("data") or {}).get("job") or {}
        posting.description = html_to_text(job.get("description"))
        posting.company = job.get("companyName") or posting.company
        posting.posted_at = _when(str(job.get("postedDate") or "").replace("+0000", "+00:00")) or posting.posted_at
    elif posting.ats == "oracle":
        job = (data.get("items") or [{}])[0]
        parts = [html_to_text(job.get(k)) for k in
                 ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")]
        posting.description = "\n\n".join(t for t in parts if t) or html_to_text(job.get("ShortDescriptionStr"))
        posting.posted_at = _when(job.get("ExternalPostedStartDate")) or posting.posted_at
        posting.employment_type = job.get("JobSchedule") or posting.employment_type
        if job.get("PrimaryLocationCountry"):
            posting.country = _country(job.get("PrimaryLocationCountry"))
    elif posting.ats == "eightfold":
        posting.description = html_to_text(data.get("job_description"))
        posting.apply_url = data.get("apply_redirect_url") or posting.apply_url
    elif posting.ats == "workday":
        info = data.get("jobPostingInfo") or {}
        posting.description = html_to_text(info.get("jobDescription"))
        # The real first-posted date, in place of "Posted 3 Days Ago".
        posting.posted_at = _when(info.get("startDate")) or posting.posted_at
        posting.employment_type = info.get("timeType") or posting.employment_type
        posting.location = info.get("location") or posting.location
        posting.apply_url = info.get("externalUrl") or posting.apply_url
        country = (info.get("country") or {}).get("descriptor")
        if country:
            posting.country = _country(country)


# --- Where a posting is -------------------------------------------------------------

INDIA = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|secunderabad|pune|chennai|mumbai|navi mumbai|thane|"
    r"gurgaon|gurugram|noida|delhi|ncr|kolkata|ahmedabad|gandhinagar|vadodara|surat|kochi|cochin|"
    r"kerala|thiruvananthapuram|trivandrum|kozhikode|calicut|thrissur|coimbatore|madurai|"
    r"jaipur|chandigarh|mohali|indore|bhopal|nagpur|nashik|lucknow|bhubaneswar|mysuru|mysore|"
    r"mangalore|mangaluru|visakhapatnam|vizag|vijayawada|hubli|goa|karnataka|maharashtra|"
    r"tamil nadu|telangana|andhra pradesh|gujarat|haryana|uttar pradesh|west bengal|odisha|"
    # A posting can give the town alone, with no country (#457).
    r"ghaziabad|faridabad|meerut|agra|kanpur|varanasi|dehradun|ludhiana|jalandhar|amritsar|jodhpur|"
    r"udaipur|gwalior|jabalpur|raipur|patna|ranchi|jamshedpur|guwahati|siliguri|durgapur|cuttack|"
    r"rajkot|gift[ -]city|gujarat international finance tec-city|aurangabad|sambhajinagar|kolhapur|panaji|"
    r"panjim|belagavi|belgaum|hubballi|hosur|vellore|tiruchirappalli|trichy|tirupati|guntur|warangal)\b",
    re.I)
# The country code, upper case only ("Mohali, IND"); "ind" in lower case is a
# word fragment ("Ind. Estate").
INDIA_CODE = re.compile(r"\bIND\b")
# Philippine "NCR" (Metro Manila) and Indiana.
NOT_INDIA = re.compile(r"\bph\b|philippines|indiana", re.I)
# Remote that names a region India is part of.
# Whole words: "Indianapolis, IN" and "Evansville, INDIANA" are not India
# (coverage check, 2026-11-01); "World Wide - Remote" is open.
OPEN_REGION = re.compile(r"\b(india|apac|asia|anywhere|global|worldwide|world[- ]wide|international)\b", re.I)
# Remote that names no region at all.
NO_REGION = re.compile(r"^[\s,;/()|-]*((fully|100%)?\s*remote|anywhere|wfh|work from home)?[\s,;/()|-]*$", re.I)
# A location that does not say where: decided from the description instead.
VAGUE = re.compile(r"^[\s,;/()|-]*(hybrid|on-?site|in-?office|office|headquarters|hq|multiple( locations)?|"
                   r"various( locations)?|flexible|global|apac|apj|asia( pacific)?|any|tbd|n/?a|"
                   r"locations?|)[\s,;/()|-]*$", re.I)


def in_india(text: str | None) -> bool:
    text = text or ""
    return bool((INDIA.search(text) or INDIA_CODE.search(text)) and not NOT_INDIA.search(text))


def place(p: Posting) -> str:
    """india | remote_open | remote_locked | unknown | elsewhere.

    India on the structured country first, then on the location text. Remote
    counts as open to India only when it says so or names no region; a remote
    job tied to another region is ``remote_locked``, and a foreign city that
    is not remote is ``elsewhere``. A location that says nothing ("Hybrid",
    "Multiple locations", empty) is ``unknown``: its description decides
    (:func:`mentions_india`).
    """
    loc = p.location or ""
    if p.country == "IN" or in_india(loc):
        return "india"
    if p.remote:
        if OPEN_REGION.search(loc) or NO_REGION.match(loc) or VAGUE.match(loc):
            return "remote_open"
        return "remote_locked"
    if VAGUE.match(loc):
        return "unknown"
    return "elsewhere"


def mentions_india(description: str | None) -> bool:
    """The description names India or an Indian city."""
    return in_india(description)


# --- Fields the pipeline expects in JobSpy's form --------------------------------------

_TYPES = (
    (re.compile(r"intern", re.I), "internship"),
    (re.compile(r"part[- ]?time", re.I), "parttime"),
    (re.compile(r"contract|freelance|consult", re.I), "contract"),
    (re.compile(r"temp|seasonal|fixed[- ]?term", re.I), "temporary"),
    (re.compile(r"full[- ]?time|permanent|regular", re.I), "fulltime"),
)


def _as_text(raw) -> str | None:
    """An ATS field as text: JSON-LD allows a list ("employmentType":
    ["FULL_TIME"]), and a list reaching a regex crashed every ATS run for six
    hours (2026-11-04)."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        raw = ", ".join(str(x) for x in raw if x is not None)
    text = str(raw).strip()
    return text or None


def employment_type(raw) -> str | None:
    """An ATS employment type in JobSpy's words, or None when not stated.
    Schema.org spells them FULL_TIME / PART_TIME."""
    raw = _as_text(raw)
    raw = raw.replace("_", " ") if raw else raw
    for pattern, value in _TYPES:
        if raw and pattern.search(raw):
            return value
    return None


_SPLIT = re.compile(r"\s*(?:/|;|\|)\s*")


def location_parts(location: str | None) -> list[str]:
    return [x for x in _SPLIT.split(location or "") if x.strip()]


def location_disallowed(p: Posting, regions) -> bool:
    """The operator's excluded regions (Delhi, Gurgaon...) for an ATS posting:
    excluded only when it is not remote and EVERY location it lists is in an
    excluded region. "Pune / Gurugram" is kept; a remote job with a Gurugram
    office is kept."""
    if p.remote:
        return False
    parts = location_parts(p.location)
    regions = [r.casefold() for r in regions]

    def excluded(part: str) -> bool:
        low = part.casefold()
        if not any(r in low for r in regions):
            return False
        # A comma list can name another city too: "Bengaluru, Karnataka,
        # India, Delhi, India" is not Delhi-only.
        others = {m.group(0).casefold() for m in INDIA.finditer(part)} - _NOT_CITIES
        return not any(not any(r in c for r in regions) for c in others)

    return bool(parts) and all(excluded(part) for part in parts)


# Names INDIA matches that are a country or state, not another city.
_NOT_CITIES = {"india", "ncr", "kerala", "karnataka", "maharashtra", "tamil nadu", "telangana",
               "andhra pradesh", "gujarat", "haryana", "uttar pradesh", "west bengal", "odisha", "goa"}


def clean_location(p: Posting) -> str | None:
    """A readable location: empty parts dropped ("bengaluru, , India" ->
    "Bengaluru, India"), duplicates removed, "(Remote)" added when remote."""
    out = []
    for part in location_parts(p.location):
        bits = [b.strip() for b in part.split(",") if b.strip()]
        # SmartRecruiters repeats the address and coordinates; keep the
        # leading place names only.
        bits = [b for b in bits if not re.fullmatch(r"-?\d+(\.\d+)?", b)][:3]
        text = ", ".join(b[:1].upper() + b[1:] if b.islower() else b for b in bits)
        if text and text not in out:
            out.append(text)
    loc = " / ".join(out)
    if p.remote and "remote" not in loc.lower():
        loc = f"{loc} (Remote)" if loc else "Remote"
    return loc or None


# --- To the pipeline's row ------------------------------------------------------------

def to_job(p: Posting, company: str | None = None) -> AllJobs:
    """The ``AllJobs`` row for a posting, shaped like a JobSpy one. ``site`` is
    ``ats:<name>`` so reports can tell the channels apart."""
    return AllJobs(
        job_id=p.job_id,
        company=company or p.company or p.board_id,
        role=p.title.strip(),
        site=f"ats:{p.ats}",
        location=clean_location(p),
        job_url=p.url,
        job_url_direct=p.apply_url or p.url,
        posted_at=p.posted_at,
        jd_text=p.description,
        job_type=employment_type(p.employment_type) or _as_text(p.employment_type),
        job_level=p.level,
    )
