"""A Phenom career site is a front: the application is made on the company's Workday (2026-12-24)."""
from types import SimpleNamespace as N

from src.atsapply import run, sites

ABBOTT = "https://abbott.wd5.myworkdayjobs.com/abbottcareers/job/India---Mumbai/Senior-Analyst_31170258"


def row(job_id, site, direct, status="pending"):
    return N(job_id=job_id, site=site, job_url="https://www.jobs.abbott/us/en/job/31170258" if site == "ats:phenom" else direct,
             job_url_direct=direct, user_status=status, role="r", company="c", final_score=1.0)


def test_a_phenom_job_is_applied_to_on_workday() -> None:
    job = run.job_of(row("phenom-x", "ats:phenom", ABBOTT + "/apply"))
    assert (job["site"], job["apply_url"]) == ("ats:workday", ABBOTT)


def test_other_ends_are_not_workday() -> None:
    sap = "https://career8preview.sapsf.com/career?company=NTTDTEST2&career_job_req_id=1769"
    assert sites.routed("ats:phenom", sap) == "ats:phenom" and sites.routed("ats:phenom", None) == "ats:phenom"
    assert sites.routed("ats:greenhouse", ABBOTT) == "ats:greenhouse"


def test_the_same_requisition_however_found() -> None:
    k = sites.workday_key
    assert k(ABBOTT) == k(ABBOTT + "/apply") == k(ABBOTT.replace(".com/", ".com/en-US/") + "/apply?source=x") == ("abbott", "31170258")
    base = "https://fiserv.wd5.myworkdayjobs.com/EXT/job/Chennai-India/Sr-Associate_"
    assert k(base + "R-10408866-1/apply") == k(base + "R-10408866") != k(base + "R-10408867")
    assert k(base + "J-12") != k(base + "J-34")
    assert k("https://careers.cisco.com/global/en/job/1") is None


def test_one_job_found_twice_is_applied_to_once() -> None:
    own, front = row("workday-a", "ats:workday", ABBOTT), row("phenom-a", "ats:phenom", ABBOTT + "/apply")
    ids = lambda rows, known, handled: [r.job_id for r in run._one_each(rows, known, handled)]
    assert ids([front, own], [front, own], {}) == ["workday-a"]
    assert ids([front], [front, own], {}) == []                                   # Workday's own match has its turn
    assert ids([own], [front, own], {"phenom-a": {}}) == []                       # handled through the front
    done = row("phenom-a", "ats:phenom", ABBOTT + "/apply", "applied")
    assert ids([own], [done, own], {}) == []
    assert ids([front], [front], {}) == ["phenom-a"]
