"""#97 — the ATS run's own front stages (src/ats_pipeline.py)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src import ats_pipeline as pipe
from src.scraper import ats
from src.scraper import ats_poller as poller

NOW = datetime(2026, 10, 16, 6, 0, tzinfo=timezone.utc)
RULES = {
    "record_places": ["remote_locked"],
    "job_type": "fulltime",
    "title_patterns": [r"\bintern(s|ship)?\b"],
    "level_blocklist": ["director"],
    "disallowed_regions": ["Delhi", "Gurgaon", "Gurugram", "Noida"],
    "min_pool_skills": 3,
}


def _p(title="Backend Engineer", location="Bengaluru", remote=None, etype=None, level=None, desc=None):
    return ats.Posting(ats="lever", board_id="acme", posting_id="1", title=title, location=location,
                       remote=remote, employment_type=etype, level=level, description=desc)


@pytest.mark.parametrize("title,family", [
    ("Senior Backend Engineer", "tech"),        # no early cut on "senior"
    ("Software Engineering Support Technician II", "tech"),
    ("Sales Executive", "nontech"),
    ("Clinical Pharmacist", "nontech"),
    ("Director of Engineering", "exec"),
    ("Analyst", "unclear"),
    ("Engineering Manager", "manager"),
    ("Social Media Escalations (Support) - Team Lead", "unclear"),  # not "scala"
    ("Process Trainer - TL - Lending", "nontech"),
    ("Customer Success Manager", "nontech"),
    ("Developer Support Engineer", "tech"),
    ("Scala Developer", "tech"),
    ("Node.js Engineer", "tech"),
    ("Quantitative Researcher", "tech"),
    ("Assistant Manager - Business Finance", "nontech"),
    ("Senior BizOps Analyst - Product Operations", "nontech"),
    ("Program Operations Specialist", "nontech"),
    ("Service Desk Technician", "nontech"),
    ("Finance Data Engineer", "tech"),        # a tech word wins
    ("Cloud Operations Engineer", "tech"),     # not a business-operations title
    ("QA/QC Engineer", "nontech"),
    ("Senior Engineer-Dry Utility(Infrastructure)", "nontech"),
    ("PLC Automation Engineer-ECF2", "nontech"),
    ("Hydraulic Modeller - Water Supply", "nontech"),
    ("Software Engineer - Water Utility Platform", "tech"),  # a software word wins
    ("Principal Engineer (AI, Office of the CEO)", "tech"),
    ("Chief Executive Officer", "exec"),
    ("Senior IT Manager", "manager"),
    ("Senior Project Manager", "manager"),
    ("Engineering Manager - Backend", "tech"),  # a tech manager goes to the scorer
    ("Software Engineering Manager", "tech"),
    ("Data Engineering Manager", "tech"),
    ("Manager, Data Engineering", "tech"),
    # Bank VP / AVP titles name senior individual engineers.
    ("VP, Data Engineer (KDB Developer)", "tech"),
    ("Vice President, Senior Backend Developer - Lending/Commercial (Mumbai)", "tech"),
    ("Associate/VP, Back-End Software Engineer", "tech"),
    ("Agentic AI Engineer - Assistant Vice President / Vice President", "tech"),
    ("VP, Senior Blockchain Security Engineer", "tech"),
    ("Chief Technical Architect, Engineering (IC Role)", "unclear"),  # not exec: its description decides
    ("VP of Engineering", "exec"),
    ("VP Engineering, Ongoing Monitoring", "exec"),
    ("Vice President, Software", "exec"),
    ("Director of Data Engineering", "exec"),
    ("Head of Engineering, AI Platform", "exec"),
    # Tech titles a business word used to outvote.
    ("Senior Cloud Operations Specialist", "tech"),
    ("Staff Engineer - Linux Kernel and Device Driver", "tech"),
    ("Embedded C++ & PLC Automation Engineer-EPS1", "tech"),
    ("Revenue Operations Lead (GTM Engineer)", "tech"),
    ("GTM Data Specialist, Consumption & Revenue Operations", "tech"),
    ("Supply Chain Security Engineer", "tech"),
    ("Principal Engineer  (Warehouse Engineering)", "tech"),
    ("Associate Principal Engineer (Integration Lead- ESB & Kafka)", "tech"),
    # ...and the non-tech ones still are.
    ("Principal Engineer - Primary Substation", "nontech"),
    ("Mechanical Engineer - Data Centers", "nontech"),
    ("Sales Engineer - Enterprise", "nontech"),
    ("Truck Driver", "nontech"),
    # Operations engineer titles the operator searches for (2026-11-29): the
    # description's skills decide, but the business kinds stay non-tech.
    ("Business Operations Engineer", "unclear"),
    ("BizOps Engineer", "unclear"),
    ("Data Operations Engineer", "unclear"),
    ("Business Operations Analyst", "nontech"),
    ("BizOps Manager", "nontech"),
])
def test_role_family(title, family):
    assert pipe.role_family(title) == family


@pytest.mark.parametrize("posting,reason", [
    (_p(), None),
    (_p(location="Remote", remote=True), None),
    (_p(location="Hybrid"), None),                              # unknown: the description decides
    (_p(location="Berlin"), poller.DROP),
    (_p(location="Remote - US", remote=True), "place:remote_locked"),
    (_p(etype="Contract"), "type:contract"),
    (_p(etype="FullTime"), None),
    (_p(title="Data Engineering Intern"), "title"),
    (_p(level="Director"), "level"),
    (_p(location="Gurugram"), "location"),
    (_p(location="Pune / Gurugram"), None),
    (_p(title="Account Executive"), "role:nontech"),
    (_p(title="VP Engineering"), None),  # seniority drops no job (operator, 2026-12-31)
    (_p(title="Senior Project Manager"), "role:manager"),
    (_p(title="Data Engineering Manager"), None),
    (_p(title="VP, Data Engineer"), None),
    (_p(location="Indianapolis, IN, United States", remote=True), "place:remote_locked"),
])
def test_classify(posting, reason):
    assert pipe.classify(posting, RULES) == reason


def test_remote_locked_is_dropped_when_not_recorded():
    rules = {**RULES, "record_places": []}
    assert pipe.classify(_p(location="Remote - US", remote=True), rules) == poller.DROP


def test_an_unknown_place_needs_india_in_the_description(monkeypatch):
    assert pipe.decide(_p(location="Hybrid", desc="Join our Pune team. Python, SQL."), RULES) is None
    assert pipe.decide(_p(location="Hybrid", desc="Join our Berlin team."), RULES) == "place:unknown"


_PAD = " We are a growing team with a friendly culture." * 12  # past short_description_chars


def test_an_unclear_title_needs_the_operators_skills_in_the_description(monkeypatch):
    monkeypatch.setattr("src.parser._pool_terms", lambda: ("Python", "SQL", "Airflow", "fintech", "Kafka"))
    assert pipe.decide(_p(title="Analyst", desc="Python, SQL and Airflow daily." + _PAD), RULES) is None
    assert pipe.decide(_p(title="Analyst", desc="Python and Kafka." + _PAD), RULES) == "relevance:skills=2"
    # An industry is not a skill (#188 registry: fintech is a domain).
    assert pipe.decide(_p(title="Analyst", desc="Python and fintech." + _PAD), RULES) == "relevance:skills=1"
    assert pipe.decide(_p(title="Analyst", desc="Excel and PowerPoint." + _PAD), RULES) == "relevance:skills=0"
    # A tech title is never held back by the skills check.
    assert pipe.decide(_p(title="Backend Engineer", desc="Excel." + _PAD), RULES) is None


def test_the_title_counts_towards_the_skills(monkeypatch):
    monkeypatch.setattr("src.parser._pool_terms", lambda: ("Python", "SQL", "Kafka"))
    assert pipe.decide(_p(title="Partner Lead (Kafka)", desc="Python and SQL." + _PAD), RULES) is None


def test_a_description_too_short_to_judge_goes_to_the_parser(monkeypatch):
    monkeypatch.setattr("src.parser._pool_terms", lambda: ("Python", "SQL", "Airflow"))
    assert pipe.decide(_p(title="Partner Engineer", desc="Join our Bengaluru team."), RULES) is None
    rules = {**RULES, "short_description_chars": 10}
    assert pipe.decide(_p(title="Partner Engineer", desc="Join our Bengaluru team."), rules) == "relevance:skills=0"


def test_company_name_falls_back_to_a_tidied_board_id():
    assert pipe.company_name(poller.Board("lever", "acme-labs"), _p()) == "Acme Labs"
    assert pipe.company_name(poller.Board("lever", "acme", name="Acme Inc"), _p()) == "Acme Inc"


# --- collect(), end to end with the network and Neon faked --------------------------------

class _Session:
    def __init__(self):
        self.added, self.got = [], {}

    def commit(self):
        pass

    def get(self, _model, key):
        return self.got.get(key)


def test_collect_runs_the_stages_in_order(monkeypatch):
    fresh = NOW - timedelta(hours=2)
    board = poller.Board("lever", "acme", polled_at=NOW - timedelta(hours=1))
    postings = [
        ats.Posting("lever", "acme", "ok", "Backend Engineer", "Pune", posted_at=fresh, description="Python"),
        ats.Posting("lever", "acme", "dup", "Data Engineer", "Pune", posted_at=fresh, description="Python"),
        ats.Posting("lever", "acme", "nodesc", "ML Engineer", "Pune", posted_at=fresh, description=None),
        ats.Posting("lever", "acme", "sales", "Sales Manager", "Pune", posted_at=fresh, description="x"),
        ats.Posting("lever", "acme", "blank", "Data Analyst", "Pune", posted_at=fresh, description="  "),
    ]
    marked, forgotten = {}, []
    monkeypatch.setattr(poller, "due_boards", lambda *_a, **_k: [board])
    monkeypatch.setattr(pipe, "log_db_size", lambda *_a, **_k: 0.0)
    monkeypatch.setattr(poller, "fetch_lists", lambda boards, lanes, **_k: [poller.BoardResult(board, postings)])
    class _Ledger:
        known = {}

        def record(self, res, classify, **_k):
            return [p for p in res.postings if classify(p) is None]

        def schedule(self, res, stats=None):
            pass

        def flush(self, session):
            return 0

    monkeypatch.setattr(poller.Ledger, "load", classmethod(lambda cls, *_a, **_k: _Ledger()))
    monkeypatch.setattr(poller, "portal_jobs", lambda *_a: [("linkedin-li-9", "Acme", "Data Engineer")])
    monkeypatch.setattr(poller, "fetch_details", lambda ps, lanes, **_k: {p.job_id: p.description is not None for p in ps})
    monkeypatch.setattr(poller, "mark_skipped", lambda s, p, reason: marked.__setitem__(p.posting_id, reason))
    monkeypatch.setattr(poller, "detail_failed",
                        lambda s, p, **kw: forgotten.append((p.posting_id, kw)) or False)
    monkeypatch.setattr(poller, "prune", lambda *_a, **_k: 0)
    monkeypatch.setattr(poller, "requeue_pending", lambda *_a, **_k: 0)
    monkeypatch.setattr(poller, "retire_pending", lambda *_a, **_k: 0)
    cfg = SimpleNamespace(filters=SimpleNamespace(get=lambda k, d=None: {
        "job_type": "fulltime", "title_blocklist": [], "job_level_blocklist": [], "disallowed_regions": []}.get(k, d)),
        get=lambda k, d=None: {"ats_poll": {}}.get(k, d))
    stats = poller.PollStats()

    jobs = pipe.collect(_Session(), cfg, now=NOW, stats=stats, lanes={})

    assert [j.job_id for j in jobs] == ["lever-acme-ok"]
    assert jobs[0].company == "Acme" and jobs[0].site == "ats:lever"
    assert marked == {"dup": "duplicate:linkedin-li-9"}
    # Left PENDING for the next run; a real failure counts toward the limit.
    # A fetch that worked but has no description is given up on at once (#202).
    assert forgotten == [("nodesc", {"counts": True, "max_tries": 3}),
                         ("blank", {"counts": True, "max_tries": 1})]
    assert stats.duplicates == 1 and stats.no_description == 2 and stats.new == 1


def test_the_roles_aimed_at_have_a_lower_bar(monkeypatch):
    from src.config import settings
    from src.scorer.apply_decision import threshold_for

    advert = "You build data pipelines in Python with Airflow, Spark, Snowflake and dbt on AWS. " * 6
    for site in ("linkedin", "ats:greenhouse", None):
        assert threshold_for(site, "Senior Data Engineer", advert) == 0.60
        assert threshold_for(site, "Accounts Payable Executive", "You check invoices and post them in the ledger. " * 9) == 0.65
        assert threshold_for(site) == 0.65
    monkeypatch.setitem(settings.scoring.as_dict(), "target_apply_threshold", None)
    assert threshold_for("linkedin", "Senior Data Engineer", advert) == 0.65


def test_ats_jobs_have_their_own_apply_threshold(monkeypatch):
    from src.config import settings
    from src.scorer.apply_decision import threshold_for

    assert threshold_for("ats:greenhouse") == 0.65  # the LinkedIn bar, now that recency stands in for applicants
    assert threshold_for("linkedin") == float(settings.scoring.apply_threshold)
    assert threshold_for(None) == float(settings.scoring.apply_threshold)


def test_the_database_size_warns_above_the_limit():
    class _Session:
        def execute(self, _sql):
            return SimpleNamespace(one=lambda: (350_000_000, 30_000_000))

    calls = []
    log = SimpleNamespace(info=lambda e, **kw: calls.append(("info", kw)),
                          warning=lambda e, **kw: calls.append(("warning", kw)))
    assert pipe.log_db_size(_Session(), log, warn_mb=300) == 350.0
    assert calls == [("warning", {"mb": 350.0, "ats_postings_mb": 30.0, "warn_mb": 300})]
    pipe.log_db_size(_Session(), log, warn_mb=400)
    assert calls[-1][0] == "info"


def _report(monkeypatch, *, dry_run, new=3, matched=1, aborted=False, failed=0):
    """Run _report_end_of_run with Telegram replaced; return what was sent, in order."""
    import src.notifications as notif

    sent = []
    monkeypatch.setattr(notif, "send_status", lambda text: sent.append(("status", text)))
    monkeypatch.setattr(notif, "send_dry_run_summary", lambda **kw: sent.append(("summary", kw)))
    stats = SimpleNamespace(new=new, boards=5, duplicates=0, closed=0, failed=failed,
                            gone_stopped=0, atses_skipped=[])
    logged = []
    log = SimpleNamespace(info=lambda e, **kw: logged.append((e, kw)),
                          error=lambda e, **kw: logged.append((e, kw)))
    pipe._report_end_of_run(stats, new=new, backlog=0, matched=matched, skipped=new - matched,
                            aborted=aborted, outcomes={}, dry_run=dry_run, log=log)
    return sent, logged


def test_the_poll_line_and_summary_are_sent_at_the_end_in_order(monkeypatch):
    sent, _ = _report(monkeypatch, dry_run=False)
    assert [kind for kind, _ in sent] == ["status", "summary"]
    assert sent[0][1].startswith("ATS poll: 3 new jobs from 5 boards")


def test_a_dry_run_sends_nothing_to_telegram(monkeypatch):
    sent, logged = _report(monkeypatch, dry_run=True)
    assert sent == []
    assert logged[0][0] == "dry_run_telegram_suppressed"
    assert logged[0][1]["poll_line"].startswith("ATS poll:")


def test_a_quiet_run_stays_quiet(monkeypatch):
    sent, _ = _report(monkeypatch, dry_run=False, new=0, matched=0)
    assert sent == []


def test_a_failed_board_is_reported_even_without_matches(monkeypatch):
    sent, _ = _report(monkeypatch, dry_run=False, new=0, matched=0, failed=2)
    assert [kind for kind, _ in sent] == ["status"]
    assert "2 boards failed" in sent[0][1]


# --- posting age and processing order ------------------------------------------------

def test_a_posting_older_than_the_limit_is_skipped_at_classify():
    rules = {**RULES, "oldest": NOW - timedelta(days=7)}
    old = ats.Posting("lever", "acme", "o", "Backend Engineer", "Pune", posted_at=NOW - timedelta(days=9))
    new = ats.Posting("lever", "acme", "n", "Backend Engineer", "Pune", posted_at=NOW - timedelta(days=2))
    undated = ats.Posting("lever", "acme", "u", "Backend Engineer", "Pune")
    assert pipe.classify(old, rules) == "age"
    assert pipe.classify(new, rules) is None
    assert pipe.classify(undated, rules) is None, "nothing to judge an undated posting by"


def test_no_age_limit_when_unset():
    assert pipe.too_old(NOW - timedelta(days=400), None) is False


def test_rules_from_turns_the_day_limit_into_a_cutoff():
    cfg = SimpleNamespace(filters=SimpleNamespace(get=lambda k, d=None: d),
                          get=lambda k, d=None: {"ats_poll": {"max_posting_age_days": 7}}.get(k, d))
    assert pipe.rules_from(cfg, now=NOW)["oldest"] == NOW - timedelta(days=7)


def test_jobs_are_processed_newest_first_with_undated_last():
    jobs = [SimpleNamespace(job_id=n, posted_at=t) for n, t in (
        ("old", NOW - timedelta(days=5)), ("none", None), ("new", NOW - timedelta(hours=1)),
        ("mid", NOW - timedelta(days=1)))]
    assert [j.job_id for j in pipe.newest_first(jobs)] == ["new", "mid", "old", "none"]


# --- recency multiplier (ATS success_prob) ---------------------------------------------

@pytest.mark.parametrize("hours, expected", [
    (0, 1.5), (1, 1.5), (3.5, 1.4), (6, 1.3), (27, 1.15), (48, 1.0), (108, 0.75), (168, 0.5), (400, 0.5),
])
def test_the_recency_multiplier_follows_the_curve(hours, expected):
    from src.scorer.apply_decision import recency_multiplier

    assert recency_multiplier(NOW - timedelta(hours=hours), NOW) == pytest.approx(expected)


def test_an_undated_ats_posting_is_neutral():
    from src.scorer.apply_decision import recency_multiplier

    assert recency_multiplier(None, NOW) == 1.0


def test_ats_jobs_use_recency_and_others_use_applicants():
    from src.scorer.apply_decision import success_multiplier

    fresh = SimpleNamespace(site="ats:greenhouse", posted_at=NOW - timedelta(minutes=30), applicants_count=None)
    crowded = SimpleNamespace(site="linkedin", posted_at=NOW - timedelta(hours=2), applicants_count=250)
    assert success_multiplier(fresh, NOW) == 1.5
    assert success_multiplier(crowded, NOW) == 0.5, "LinkedIn keeps the applicant count"


def test_a_job_too_old_to_reach_the_bar_is_skipped_before_the_llm():
    # best = 1.0 x multiplier x 1.10 junior boost; at 0.65 the bar is out of reach
    # once the multiplier drops below ~0.59 (about 6 days old).
    assert pipe.cannot_reach_bar(NOW - timedelta(days=6, hours=12), NOW, 0.65) is True
    assert pipe.cannot_reach_bar(NOW - timedelta(days=3), NOW, 0.65) is False
    assert pipe.cannot_reach_bar(None, NOW, 0.65) is False


def test_the_match_message_shows_an_ats_postings_age():
    from src.notifications import _posted_line

    job = SimpleNamespace(site="ats:lever", posted_at=datetime.now(timezone.utc) - timedelta(hours=5))
    assert _posted_line(job, SimpleNamespace(success_prob=1.5)) == "Posted: 5 h ago (x1.50)"
    assert _posted_line(SimpleNamespace(site="linkedin", posted_at=job.posted_at), None) is None


# --- a dropped database connection mid-run (2026-11-02) ---------------------------

def test_safe_commit_survives_a_dropped_connection():
    from sqlalchemy.exc import OperationalError

    class _Session:
        def __init__(self, fail):
            self.fail, self.rolled_back = fail, False

        def commit(self):
            if self.fail:
                raise OperationalError("COMMIT", {}, Exception("server closed the connection unexpectedly"))

        def rollback(self):
            self.rolled_back = True

    logged = []
    log = SimpleNamespace(warning=lambda event, **kw: logged.append(event))
    ok = _Session(fail=False)
    assert pipe._safe_commit(ok, log) is True and not ok.rolled_back
    bad = _Session(fail=True)
    assert pipe._safe_commit(bad, log) is False and bad.rolled_back
    assert logged == ["db_commit_failed_reconnecting"]


def test_a_match_is_saved_before_its_message_is_sent():
    """The commit that records a match comes before send_match_notification,
    so a failed commit can never leave a sent-but-unrecorded match."""
    import inspect

    src = inspect.getsource(pipe.run)
    assert src.index("_safe_commit(session, log)", src.index("session.add(built.applied)")) < \
        src.index("send_match_notification(")


def test_company_name_for_workday_and_oracle_boards():
    assert pipe.company_name(poller.Board("workday", "accenture/wd103/AccentureCareers"), _p()) == "Accenture"
    assert pipe.company_name(poller.Board("workday", "warner-bros/wd5/global"), _p()) == "Warner Bros"
    assert pipe.company_name(poller.Board("oracle", "jpmc.fa.oraclecloud.com/CX_1001"), _p()) == "JPMorganChase"
    assert pipe.company_name(poller.Board("oracle", "zzzz.fa.us2.oraclecloud.com/CX_1"), _p()) == "Zzzz"
    # A name learned from a portal job's apply link wins.
    assert pipe.company_name(poller.Board("workday", "ntrs/wd1/x", name="Northern Trust"), _p()) == "Northern Trust"


# --- parallel parsing (2026-11-03) ----------------------------------------------

def test_detached_copy_is_session_free_and_complete():
    from sqlalchemy import inspect as sa_inspect

    from src.state.models import AllJobs

    row = AllJobs(job_id="ats:x-1", company="Acme", role="Data Engineer", site="ats:greenhouse",
                  jd_text="Spark and Python", location="Bengaluru")
    copy = pipe._detached(row)
    assert copy is not row and sa_inspect(copy).transient
    assert (copy.job_id, copy.role, copy.jd_text, copy.location) == (row.job_id, row.role, row.jd_text, row.location)


def test_a_worker_thread_only_sees_the_free_providers():
    """only_providers is a context variable, which a thread does not inherit:
    the worker must set it itself, as _parse_ahead does."""
    from concurrent.futures import ThreadPoolExecutor

    from src.llm import client

    def outside():
        return client._allowed.get()

    def inside():
        with client.only_providers(["groq", "gemini-free"]):
            return client._allowed.get()

    with client.only_providers(["groq", "gemini-free"]), ThreadPoolExecutor(1) as pool:
        assert pool.submit(outside).result() is None          # the trap: nothing restricted
        assert pool.submit(inside).result() == frozenset({"groq", "gemini-free"})


def test_get_strategy_is_safe_to_call_from_many_threads_at_once():
    """Two workers registering the dictionary parser together crashed the
    2026-11-03 20:00 run ("a parser is already registered for dictionary")."""
    from concurrent.futures import ThreadPoolExecutor

    from src.parsing import modes

    modes.reset_registry()
    try:
        with ThreadPoolExecutor(16) as pool:
            got = list(pool.map(lambda _i: modes.get_strategy(modes.ParseMode.DICTIONARY), range(64)))
        assert len({id(s) for s in got}) == 1
    finally:
        modes.reset_registry()


# --- date-only posting times (#180) ------------------------------------------------------

def test_a_same_day_date_only_posting_takes_the_boards_previous_check():
    """Chosen 2026-12-03 over the first-seen time: the previous check did not
    list it, so it was posted after; the earliest honest time."""
    today = ats._when("2026-10-16")            # NOW is 2026-10-16 06:00 UTC
    assert isinstance(today, ats.PostedDate) and today.hour == 0
    seen, before = NOW - timedelta(minutes=20), NOW - timedelta(hours=2)
    assert ats.effective_posted_at(today, seen, NOW, before) == before
    assert type(ats.effective_posted_at(today, seen, NOW, before)) is datetime, "a plain datetime from here on"


def test_after_a_gap_in_polling_the_date_stands():
    """A catch-up poll after weeks of downtime must not make a posting from
    early this morning look brand new: the previous check was weeks ago."""
    today = ats._when("2026-10-16")
    assert ats.effective_posted_at(today, NOW, NOW, NOW - timedelta(days=28)) == today


def test_a_boards_first_poll_keeps_the_date():
    today = ats._when("2026-10-16")
    assert ats.effective_posted_at(today, NOW, NOW, None) == today


def test_an_older_date_only_posting_keeps_its_date():
    older = ats._when("2026-10-14")
    assert ats.effective_posted_at(older, NOW, NOW, NOW - timedelta(hours=1)) == older


def test_a_posting_with_a_real_time_is_unchanged():
    timed = ats._when("2026-10-16T04:12:00Z")
    assert not isinstance(timed, ats.PostedDate)
    assert ats.effective_posted_at(timed, NOW, NOW, NOW - timedelta(hours=1)) is timed
    assert ats.effective_posted_at(None, NOW, NOW, NOW) is None


def test_the_effective_time_stays_between_the_date_and_the_first_sighting():
    # An IST date can be ahead of UTC: dated the 17th, first seen on the 16th.
    ahead = ats._when("2026-10-17")
    seen = NOW - timedelta(hours=1)
    assert ats.effective_posted_at(ahead, seen, NOW, NOW - timedelta(hours=3)) == seen
    # A requeued posting: this run's previous check is after its first sighting.
    today = ats._when("2026-10-16")
    assert ats.effective_posted_at(today, NOW - timedelta(hours=5), NOW, NOW - timedelta(hours=1)) == NOW - timedelta(hours=5)


def test_collect_scores_a_same_day_date_only_posting_as_fresh(monkeypatch):
    """The ledger saves the source's date to ats_postings; the job and every
    check from G on read the board's previous check (an hour ago)."""
    board = poller.Board("oracle", "jpmc.fa.oraclecloud.com/CX_1001", polled_at=NOW - timedelta(hours=1))
    p = ats.Posting("oracle", board.board_id, "7", "Backend Engineer", "Pune",
                    posted_at=ats._when("2026-10-16"), description="Python")
    recorded = []
    monkeypatch.setattr(poller, "due_boards", lambda *_a, **_k: [board])
    monkeypatch.setattr(pipe, "log_db_size", lambda *_a, **_k: 0.0)
    monkeypatch.setattr(poller, "fetch_lists", lambda boards, lanes, **_k: [poller.BoardResult(board, [p])])

    class _Ledger:
        known = {(p.ats, p.board_id): {"7": poller.Known(NOW, None, None, p.posted_at, poller.PENDING)}}

        def record(self, res, classify, **_k):
            recorded.extend(q.posted_at for q in res.postings)
            return list(res.postings)

        def schedule(self, res, stats=None):
            pass

        def flush(self, session):
            return 0

    monkeypatch.setattr(poller.Ledger, "load", classmethod(lambda cls, *_a, **_k: _Ledger()))
    monkeypatch.setattr(poller, "portal_jobs", lambda *_a: [])
    monkeypatch.setattr(pipe.ats_dedupe, "repeat_requisitions", lambda *_a: {})
    monkeypatch.setattr(poller, "fetch_names", lambda *_a, **_k: {})
    monkeypatch.setattr(poller, "fetch_details", lambda ps, lanes, **_k: {q.job_id: True for q in ps})
    monkeypatch.setattr(poller, "prune", lambda *_a, **_k: 0)
    monkeypatch.setattr(poller, "retire_pending", lambda *_a, **_k: 0)
    monkeypatch.setattr(poller, "requeue_pending", lambda *_a, **_k: 0)
    cfg = SimpleNamespace(filters=SimpleNamespace(get=lambda k, d=None: {
        "job_type": "fulltime", "title_blocklist": [], "job_level_blocklist": [], "disallowed_regions": []}.get(k, d)),
        get=lambda k, d=None: {"ats_poll": {}}.get(k, d))

    (job,) = pipe.collect(_Session(), cfg, now=NOW, stats=poller.PollStats(), lanes={})

    assert recorded == [datetime(2026, 10, 16, tzinfo=timezone.utc)], "ats_postings keeps the date"
    assert job.posted_at == NOW - timedelta(hours=1), "posted since the previous check, not at midnight"


# --- why a description is missing (#202) ---------------------------------------------------

def test_no_description_reasons():
    p = ats.Posting("successfactors", "wipro", "9", "Data Engineer", "Pune", url="https://x/job/9")
    assert pipe.no_description_reason(p, {}) == "deferred"
    p.detail_error = "http_404"
    assert pipe.no_description_reason(p, {p.job_id: False}) == "http_404"
    assert pipe.no_description_reason(p, {p.job_id: True}) == "empty"


def test_no_description_is_logged_once_per_ats_with_samples():
    def _post(ats_name, board, pid):
        return ats.Posting(ats_name, board, pid, "Data Engineer", "Pune", url=f"https://{board}/job/{pid}")

    missing = {
        "successfactors": [(_post("successfactors", "wipro", str(i)), "empty") for i in range(5)]
                          + [(_post("successfactors", "hcl", "x"), "http_404")],
        "avature": [(_post("avature", "siemens", "1"), "parse_error:TypeError")],
    }
    calls = []
    log = SimpleNamespace(warning=lambda event, **kw: calls.append((event, kw)))
    pipe.log_no_description(missing, log)
    assert [kw["ats"] for _e, kw in calls] == ["avature", "successfactors"]
    sf = calls[1][1]
    assert calls[1][0] == "ats_no_description"
    assert sf["postings"] == 6 and sf["boards"] == 2 and sf["reasons"] == {"empty": 5, "http_404": 1}
    assert len(sf["samples"]["empty"]) == pipe.NO_DESCRIPTION_SAMPLES
    assert sf["samples"]["http_404"][0]["url"] == "https://hcl/job/x"


def test_a_backlog_job_without_its_loaded_embedding_is_embedded_on_the_runner():
    """#201: backlog rows skip jd_embedding; asking for it would read it back
    from the database row by row, so it counts as missing instead."""
    from sqlalchemy.orm import make_transient_to_detached

    from src.state.models import AllJobs

    fresh = AllJobs(job_id="j1", jd_embedding=None)
    assert pipe._needs_embedding(fresh)
    have = AllJobs(job_id="j2", jd_embedding=[0.1, 0.2])
    assert not pipe._needs_embedding(have)
    unloaded = AllJobs(job_id="j3")
    make_transient_to_detached(unloaded)   # like a row loaded with defer(jd_embedding)
    assert pipe._needs_embedding(unloaded)


# --- focus_titles (#373) ---------------------------------------------------------

def _focus():
    from src.config import settings

    return pipe.rules_from(settings)["focus_titles"]


@pytest.mark.parametrize("title", [
    "Senior Data Engineer", "Analytics Engineer II", "ETL Developer", "DevOps Engineer",
    "Site Reliability Engineer", "SRE - Payments", "Platform Engineer", "Cloud Engineer (AWS)",
    "Azure Infrastructure Engineer", "Databricks Developer", "PySpark Developer", "Kubernetes Admin",
    "Big Data Engineer", "DataOps Engineer", "Market Data Engineer", "DevSecOps Engineer",
])
def test_focus_keeps_data_devops_cloud_titles(title):
    assert pipe.classify(_p(title=title), {**RULES, "focus_titles": _focus()}) is None


@pytest.mark.parametrize("title", [
    "Senior Backend Engineer", "React Frontend Developer", "Full Stack Developer", "Java Developer",
    "Data Scientist", "Data Analyst", "Machine Learning Engineer", "QA Automation Engineer",
    "Android Developer", "Software Engineer",
])
def test_focus_skips_other_tech_titles(title):
    assert pipe.classify(_p(title=title), {**RULES, "focus_titles": _focus()}) == "role:off-focus"


def test_focus_off_when_empty():
    assert pipe.classify(_p(title="Senior Backend Engineer"), {**RULES, "focus_titles": []}) is None
    assert pipe.classify(_p(title="Senior Backend Engineer"), RULES) is None
