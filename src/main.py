"""Orchestrator entry point — invoked by the Layer 1 scheduler (cron).

Usage:
    python -m src.main             # live run; in a terminal, opens a term menu
    python -m src.main --dry-run   # scrape/score/build, notify to test chat
    python -m src.main --term "junior data engineer"   # one term, no menu
    python -m src.main --auto      # no menu: the rotation's next term
    python -m src.main --term "data engineer" --hours-old 1   # only the last hour (the Easy Apply bot)

Pipeline (architecture doc §4):

  LAYER 1   Scheduler — single-run lock (data/run.lock), cron cadence
  LAYER 2   Scraper — JobSpy, serial rotation, hard filters, dedup
  LAYER 3   JD Parser — Gemini Call 1a (always), role-acceptance gate
  LAYER 4   Scoring — deterministic selection + final score formula
  LAYER 5   Resume Builder — Gemini Call 1b (matched jobs), selection_json
  LAYER 6   Notification — apply link + resume links via Telegram
  LAYER 7   State — Neon Postgres, master_profile rebuild on mtime change
  LAYER 8   Notifications — per-match Telegram message
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import structlog

from src.cli.term_picker import Cancelled as _Cancelled

_ROOT = Path(__file__).resolve().parents[1]


def _quiet_libraries() -> None:
    """Silence third-party chatter that says nothing about the run's state.

    sentence-transformers logs its device and model load at INFO. JobSpy logs
    "finished scraping" through a per-site logger it creates lazily, AFTER
    applying its own verbosity, so that setting never reaches it; giving the
    logger a WARNING-level handler up front makes JobSpy leave it alone
    (create_logger only configures a logger that has no handlers).
    """
    for name in ("httpx", "httpcore", "sentence_transformers"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        from jobspy.model import Site
    except ImportError:
        return
    names = {s.value.capitalize() for s in Site} | {"ZipRecruiter", "LinkedIn"}
    for name in names:
        logger = logging.getLogger(f"JobSpy:{name}")
        if not logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(name)s %(levelname)s: %(message)s"))
            logger.addHandler(handler)
        logger.setLevel(logging.WARNING)
        logger.propagate = False


def _readable_console() -> bool:
    """Human-readable lines for a person at a terminal; JSON everywhere else
    (Actions, the dashboard's Run button, cron, CloudWatch). LOG_FORMAT=json
    forces JSON in a terminal too."""
    return sys.stderr.isatty() and os.environ.get("LOG_FORMAT", "").lower() != "json"


def _configure_logging() -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stderr, level=logging.INFO)
    _quiet_libraries()
    if _readable_console():
        from src.console_log import ConsoleRenderer

        renderer = ConsoleRenderer()
    else:
        renderer = structlog.processors.JSONRenderer()
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,  # render exc_info → "exception" field
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    )
    from src.aws.cloudwatch import build_handler as _cw_handler
    _handler = _cw_handler()
    if _handler:
        logging.getLogger().addHandler(_handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="src.main")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--term", action="append", metavar="TEXT",
        help="search this term instead of the rotation's (repeatable); "
             "the rotation does not advance",
    )
    parser.add_argument(
        "--auto", action="store_true",
        help="skip the term menu and take the rotation's next term",
    )
    parser.add_argument(
        "--hours-old", type=int, metavar="N",
        help="only postings from the last N hours (default: scraper.hours_old)",
    )
    parser.add_argument(
        "--jobs-file", metavar="PATH",
        help="score and tailor these jobs (JobSpy-shaped JSON rows) instead of scraping; "
             "the Easy Apply bot finds its jobs in the Job Bot Edge and hands them over this way",
    )
    parser.add_argument(
        "--ignore-applicants", action="store_true",
        help="the applicant count neither skips nor marks down a job (the Easy Apply bot)",
    )
    parser.add_argument(
        "--easy-apply", action="store_true",
        help="LinkedIn only, Easy Apply postings only (the Easy Apply bot's runs; "
             "normal runs keep every site and posting)",
    )
    args = parser.parse_args(argv)

    _configure_logging()
    log = structlog.get_logger()
    log.info("run_started", dry_run=args.dry_run, iteration=3)

    # Single-run lock — prevents overlapping cron executions.
    lock_path = _ROOT / "data" / "run.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
        lock_file = open(lock_path, "w")
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (ImportError, OSError):
        # Lock already held by another run (or Windows where fcntl is absent).
        log.info("run_skipped", reason="lock_held")
        return 0

    # Neon's monthly transfer: stop before the first query near the cap (#201).
    from src.config import settings
    from src.state import neon_budget

    verdict, usage = neon_budget.check(settings, log=log)
    from src.state import db_health
    from src.state.db import router

    if verdict == neon_budget.STOP and not router.force_fallback("neon_budget_stop"):
        log.info("run_skipped", reason="neon_budget")
        return 0
    # Neon unreachable: on the laptop the run uses the mirror; on the runner
    # it stops here with one Telegram alert per outage, exit 0 (#201).
    if not db_health.preflight(log):
        log.info("run_skipped", reason="db_unreachable")
        return 0

    # Dashboard clicks queued since the last run, written to Postgres
    # alongside the run rather than ahead of it. Joined before the lock goes.
    import threading

    from src.state import status_queue

    def _flush_clicks() -> None:
        written = status_queue.flush()
        if written:
            log.info("dashboard_clicks_recorded", count=written)

    flusher = threading.Thread(target=_flush_clicks, name="status-queue", daemon=True)
    flusher.start()

    try:
        manual_terms = args.term or None
        if manual_terms is None and not args.auto and _interactive():
            try:
                manual_terms = _pick_terms()
            except _Cancelled:
                log.info("run_cancelled", reason="term_menu")
                return 0
        return _run(args.dry_run, log, manual_terms=manual_terms, hours_old=args.hours_old,
                    easy_apply=args.easy_apply, jobs_file=args.jobs_file,
                    ignore_applicants=args.ignore_applicants)
    finally:
        flusher.join()
        # This run's database transfer, by statement, and Neon's own count (#201).
        from src.state import egress

        egress.report(log)
        neon_budget.log_run_transfer(usage, log=log)
        import fcntl as _fcntl
        _fcntl.flock(lock_file, _fcntl.LOCK_UN)
        lock_file.close()


def _interactive() -> bool:
    """A person at a terminal. Actions runners, the dashboard's Run button and
    cron all run without one, so they never see the menu."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _pick_terms() -> list[str] | None:
    """Ask which term to search. None = the rotation's own choice.

    The rotation's next term is read in a short session of its own and the
    menu shown with no transaction open: Neon kills a session left idle inside
    a transaction for 5 minutes, and a person can easily take that long.
    """
    from src.cli.term_picker import ROTATION, pick_term
    from src.config import settings
    from src.scraper import rotation
    from src.state.db import session_scope

    terms = list(settings.scraper.search_terms)
    with session_scope() as session:
        upcoming = rotation.current_terms(session, terms, int(settings.scraper.terms_per_run))
    choice = pick_term(terms, upcoming)
    return None if choice == ROTATION else [choice]


def _record_taps(log, when: str) -> None:
    """Record pending Telegram decision taps (#15). Never fails the run."""
    from src.telegram_actions import process_pending_taps

    recorded = process_pending_taps()
    if recorded:
        log.info("telegram_taps_recorded", count=recorded, at=when)


def _run(dry_run: bool, log, manual_terms: list[str] | None = None, hours_old: int | None = None,
         easy_apply: bool = False, jobs_file: str | None = None,
         ignore_applicants: bool = False) -> int:
    from src import analytics
    from src.config import settings, resolve_endpoint_base_url
    from src.endpoint.cache import for_notification
    from src.llm.client import LLMBudgetError, LLMError
    from src.notifications import (
        prechecks_done_text,
        run_started_text,
        scrape_done_text,
        send_dry_run_summary,
        send_match_notification,
        send_status,
    )
    from src.parser import apply_to_row, grounded_skills
    from src.parsing import router
    from src.parsing.pipeline import parse_job, record_route
    from src.reasons import (
        BUILD_FAILURE,
        COMPANY_BLOCKED,
        DUPLICATE,
        EXPERIENCE_TOO_HIGH,
        HARD_FILTER_LAYER_3,
        JOB_LEVEL_DISALLOWED,
        JOB_TYPE_DISALLOWED,
        LOCATION_DISALLOWED,
        LOW_SCORE,
        JOB_CLOSED,
        TITLE_DISALLOWED,
        TOO_MANY_APPLICANTS,
    )
    from src.scorer.embeddings import embed_documents
    from src.scraper import filters, jobspy_wrapper, rotation
    from src.state import master_profile
    from src.state.db import session_scope
    from src.state.models import AllJobs, NotApplied
    from src.tailor import build_applied, score_job

    cfg = settings
    now = datetime.now(timezone.utc)
    started = time.monotonic()

    # "Mark applied" taps made since the last run or endpoint poll (#15).
    _record_taps(log, "start")

    with session_scope() as session:
        # --- Layer 7: master profile rebuild (mtime short-circuit) ---
        try:
            rebuild_report = master_profile.rebuild(session)
            if not rebuild_report.skipped:
                log.info("master_profile_rebuilt", **{
                    k: v for k, v in vars(rebuild_report).items()
                    if not k.startswith("_")
                })
        except Exception as exc:
            log.error(
                "master_profile_validation_failure",
                error=str(exc),
                exc_info=True,
            )
            return 1

        profile = master_profile.load_profile(session)

        # --- Layer 2: scraper ---
        # Several terms per run: runs are manually triggered now, so one term
        # per run would need as many clicks as there are terms to sweep the
        # list once.
        terms = list(cfg.scraper.search_terms)
        terms_per_run = int(cfg.scraper.terms_per_run)
        # A term picked by hand (menu or --term) is a one-off: the rotation
        # neither uses nor advances past it, so the sweep resumes where it was.
        run_terms = manual_terms or rotation.current_terms(session, terms, terms_per_run)
        log.info("terms_chosen", terms=run_terms,
                 source="manual" if manual_terms else "rotation")
        is_peak = True  # TODO: detect from time-of-day in Layer 1
        if hours_old is None:
            hours_old = int(cfg.scraper.hours_old.peak if is_peak else cfg.scraper.hours_old.off_peak)

        log.info(
            "scrape_start", terms=run_terms, hours_old=hours_old, dry_run=dry_run
        )
        send_status(run_started_text(run_terms, dry_run=dry_run))
        rl = cfg.scraper.rate_limit
        raw_jobs = []
        seen_job_ids: set[str] = set()
        # Which term surfaced each job, so `job_scored` can attribute a run's
        # hits and misses to the search term that produced them.
        term_of: dict[str, str] = {}
        remote_cfg = cfg.scraper.get("remote") or {}
        # The search takes minutes and Neon ends a connection left idle inside a transaction
        # that long (2026-12-25: 206 jobs found, none saved). Give it back; the next query takes a fresh one.
        session.commit()
        for term in run_terms:
            term_stats: dict = {}
            try:
                if jobs_file:  # found elsewhere (the Easy Apply bot, in Edge): no scrape
                    term_jobs = jobspy_wrapper.jobs_from_file(jobs_file)
                else:
                    term_jobs = jobspy_wrapper.scrape(
                        term,
                        # The Easy Apply bot: LinkedIn only, Easy Apply postings only.
                        sites=["linkedin"] if easy_apply else list(cfg.scraper.sites),
                        country=str(cfg.scraper.country),
                        location=cfg.scraper.get("location"),
                        results_wanted=int(cfg.scraper.results_wanted_per_term),
                        hours_old=hours_old,
                        fetch_description=bool(cfg.scraper.fetch_description),
                        linkedin_results_wanted=int(rl.linkedin_results_wanted),
                        per_site=bool(rl.per_site),
                        max_retries=int(rl.max_retries),
                        backoff_base_seconds=float(rl.backoff_base_seconds),
                        inter_site_delay_seconds=float(rl.inter_site_delay_seconds),
                        proxies=list(rl.proxies),
                        remote_results_wanted=int(remote_cfg.get("results_wanted", 0)),
                        remote_hours_old=remote_cfg.get("hours_old"),
                        stats=term_stats,
                        easy_apply=easy_apply,
                    )
            except Exception as exc:
                # One term failing must not discard the other terms' results.
                log.error("scraper_error", term=term, error=str(exc))
                continue

            # Terms overlap heavily ("backend engineer" / "backend developer"),
            # so de-dupe across them before anything downstream pays per job.
            new = [j for j in term_jobs if j.job_id not in seen_job_ids]
            seen_job_ids.update(j.job_id for j in new)
            raw_jobs.extend(new)
            term_of.update({j.job_id: term for j in new})
            log.info(
                "scrape_term_done",
                term=term,
                raw_count=len(term_jobs),
                new_count=len(new),
                remote_count=term_stats.get("remote", 0),
            )
            send_status(scrape_done_text(
                term, found=len(term_jobs), remote=term_stats.get("remote", 0),
                new=len(new)))

        log.info("scrape_done", terms=run_terms, raw_count=len(raw_jobs))
        scraped_count = len(raw_jobs)

        # Every apply link names the employer's ATS board: add the new ones
        # so the ATS poll covers them (#158). Never allowed to stop the run.
        try:
            from src.scraper.ats_poller import learn_boards

            with session.begin_nested():  # a failure undoes only this
                learned = learn_boards(session, raw_jobs)
            log.info("boards_learned", **learned)
        except Exception as exc:  # noqa: BLE001
            log.warning("boards_learn_failed", error=str(exc))
        # Share of this scrape from companies the ATS poll covers (#163).
        ats_coverage = None
        try:
            from src.scraper.ats_poller import coverage

            ats_coverage = coverage(session, raw_jobs)
            log.info("ats_coverage", **ats_coverage)
        except Exception as exc:  # noqa: BLE001
            log.warning("ats_coverage_failed", error=str(exc))

        # --- Backlog: earlier jobs that never got a verdict, processed FIRST ---
        # A handed-over list (the Easy Apply bot) is exactly this run's jobs: no backlog.
        backlog = [] if jobs_file else _load_backlog(
            session, now, int(cfg.scraper.get("backlog_days", 0) or 0), seen_job_ids
        )
        refreshed_changed = 0
        if backlog:
            log.info("backlog_loaded", count=len(backlog))
            # A carried-over job holds the applicant count it was scraped with,
            # which can be hours stale; judge it on the posting as it is now.
            refresh = jobspy_wrapper.refresh_applicants(backlog)
            refreshed_changed = refresh["changed"]
            log.info("backlog_refreshed", **refresh)
            raw_jobs = backlog + raw_jobs

        # --- Layer 2: hard filters (raw fields) ---
        existing_ids = filters.existing_job_ids(session, [j.job_id for j in raw_jobs])
        disallowed = list(cfg.filters.disallowed_regions)
        blocklist = list(cfg.filters.get("company_blocklist") or [])
        title_patterns = list(cfg.filters.get("title_blocklist") or [])
        level_blocklist = list(cfg.filters.get("job_level_blocklist") or [])
        years_ceiling = cfg.filters.get("years_ceiling")
        best_fit = float(cfg.filters.get("best_realistic_fit", 1.0))
        from src.scorer.apply_decision import threshold_for
        empty_jd_count = 0
        # Jobs the ATS poll (src.ats_pipeline, #97) already found: a LinkedIn
        # or Naukri copy is a duplicate, and the ATS row keeps the direct link.
        from src.scraper import ats_poller
        ats_found = ats_poller.ats_index(
            session, now, int((cfg.get("ats_poll") or {}).get("dedupe_days", 30)))

        passing: list[AllJobs] = []
        # (job, reason, detail, scores) — `scores` is the SelectionResult when
        # the job got far enough to be scored, so the rejection is recorded
        # WITH the numbers that caused it. Every not_applied row written before
        # today had NULL fit/success_prob/recency/final, which made the
        # rejected population — the population you need to answer "why did
        # nothing match?" — impossible to audit.
        not_applied_queue: list[
            tuple[AllJobs, str, str | None, SelectionResult | None]
        ] = []

        for job in raw_jobs:
            if job.job_id in existing_ids:
                not_applied_queue.append((job, DUPLICATE, None, None))
                continue
            ats_copy = ats_poller.ats_copy(ats_found, job.company, job.role) if ats_found else None
            if ats_copy:
                not_applied_queue.append((job, DUPLICATE, ats_copy, None))
                continue
            if not (job.jd_text or "").strip():
                # No description body (e.g. throttled LinkedIn fetch). Drop
                # before embedding so a degenerate empty-text embedding can't
                # collapse near-duplicate detection (all empties are cosine
                # 1.0). Not persisted — the empty is usually transient, so it
                # gets re-scraped (and hopefully fetched) on the next run.
                log.info("empty_jd_skipped", job_id=job.job_id, site=job.site)
                empty_jd_count += 1
                continue
            if getattr(job, "closed", False):
                not_applied_queue.append((job, JOB_CLOSED, None, None))
                continue
            if filters.location_disallowed(job.location, disallowed):
                not_applied_queue.append((job, LOCATION_DISALLOWED, job.location, None))
                continue
            # Everything below reads only scraped fields, so it runs before any
            # LLM call: a job that cannot be notified should not cost a parse.
            if filters.company_blocked(job.company, blocklist):
                not_applied_queue.append((job, COMPANY_BLOCKED, job.company, None))
                continue
            if filters.title_disallowed(job.role, title_patterns):
                not_applied_queue.append((job, TITLE_DISALLOWED, job.role, None))
                continue
            if filters.job_level_disallowed(job.job_level, level_blocklist):
                not_applied_queue.append((job, JOB_LEVEL_DISALLOWED, job.job_level, None))
                continue
            if filters.experience_exceeds_ceiling(job.experience_range, years_ceiling):
                not_applied_queue.append((job, EXPERIENCE_TOO_HIGH, job.experience_range, None))
                continue
            if not ignore_applicants and filters.cannot_reach_threshold(
                    job.applicants_count, best_fit, threshold_for(job.site, job.role, job.jd_text)):
                not_applied_queue.append(
                    (job, TOO_MANY_APPLICANTS, str(job.applicants_count), None))
                continue
            passing.append(job)

        prefilter_outcomes: dict[str, int] = {}
        for _job, reason, _detail, _scores in not_applied_queue:
            prefilter_outcomes[reason] = prefilter_outcomes.get(reason, 0) + 1
        if empty_jd_count:
            prefilter_outcomes["EMPTY_JD"] = empty_jd_count
        log.info("prechecks_done", checked=len(raw_jobs), to_parse=len(passing),
                 outcomes=prefilter_outcomes)
        send_status(prechecks_done_text(
            checked=len(raw_jobs), to_parse=len(passing), backlog=len(backlog),
            outcomes=prefilter_outcomes, refreshed=refreshed_changed))

        # --- Layer 2: embed JD texts in a single batch ---
        if passing:
            # Backlog rows were embedded by the run that scraped them.
            to_embed = [j for j in passing if j.jd_embedding is None]
            jd_texts = [j.jd_text or "" for j in to_embed]
            # embed_documents, not embed_batch: the model's window holds only
            # ~1,200 characters, and these ads average 4,400. A plain encode
            # would compare openings — which are company boilerplate, and so
            # the worst possible basis for telling two roles apart.
            embeddings = embed_documents(jd_texts) if to_embed else []
            for job, emb in zip(to_embed, embeddings):
                job.jd_embedding = emb
            passing = _upsert_scraped(session, passing)

        matched_count = 0
        # LLM parses this run: the vocabulary learns only from those.
        llm_parses = 0
        skipped_count = 0
        # Set once every LLM provider is out of quota; the rest of the run then
        # parses with the dictionary instead of stopping.
        llm_available = True
        llm_exhausted = False
        short_circuit = int(cfg.scraper.get("short_circuit_count", 0) or 0)
        time_budget = 60.0 * float(cfg.scraper.get("time_budget_minutes", 0) or 0)
        not_reached = 0
        parse_failed = 0
        parse_floored = 0
        carried_over_budget = 0
        # Layer 3 routing (#100, #71): which parser decides each job. The
        # daily count is read once; this run's LLM calls are added as they go.
        routing_rules = router.rules_from_config()
        llm_calls_today = (router.llm_calls_today(session)
                           if routing_rules.daily_llm_budget is not None else 0)

        for index, job in enumerate(passing):
            # Stop STARTING jobs once the time budget is spent, so the run ends
            # cleanly -- verdicts written, summary sent -- instead of being
            # killed by the workflow timeout with nothing recorded. The jobs
            # left over have no verdict, which is exactly what puts them in the
            # next run's backlog.
            if time_budget and time.monotonic() - started > time_budget:
                not_reached = len(passing) - index
                log.warning("time_budget_reached", not_reached=not_reached,
                            minutes=round((time.monotonic() - started) / 60, 1))
                break
            # End any open transaction BEFORE the slow part. Neon terminates a
            # session left idle inside a transaction for 5 minutes
            # (idle_in_transaction_session_timeout), and the parse/build calls
            # below can idle that long when providers fall back: run
            # 37198108418 (2026-10-04) lost its connection mid-run and rolled
            # back every verdict (#28). Committing per job also keeps the jobs
            # already processed if a later one crashes.
            session.commit()
            log.info("job_started", n=index + 1, of=len(passing), job_id=job.job_id,
                     company=job.company, role=job.role)

            # --- Layer 3: parse ---
            # The dictionary parse is scored first (free); its score picks
            # the route. Below the floor the LLM is never called (#100).
            try:
                routed = parse_job(job, profile=profile, llm_calls_today=llm_calls_today,
                                   rules=routing_rules, scrape_window_hours=hours_old,
                                   llm_available=llm_available, ignore_applicants=ignore_applicants)
            except LLMBudgetError as exc:
                # Every provider is out of budget or daily quota, so every
                # remaining job would fail the same way. Rather than stop the
                # batch, stop calling the LLM: this job and the rest of the run
                # use the dictionary parse (dictionary_fallback / llm_unavailable),
                # as the ATS run does. No more doomed retries either way
                # (observed 2026-08-08: a spend cap took a 25-job run through
                # ~15 minutes of them).
                log.warning(
                    "llm_exhausted_dictionary_fallback",
                    processed=matched_count + skipped_count,
                    remaining=len(passing) - (matched_count + skipped_count),
                    error=str(exc)[:200],
                )
                llm_available = False
                llm_exhausted = True
                routed = parse_job(job, profile=profile, llm_calls_today=llm_calls_today,
                                   rules=routing_rules, scrape_window_hours=hours_old,
                                   llm_available=False, ignore_applicants=ignore_applicants)
            except LLMError as exc:
                # No verdict: a job whose parse failed has not been judged, so
                # it stays in the backlog and the next run tries again. Writing
                # PARSE_FAILURE made it final -- a local run with two keys
                # missing would have closed out all 48 jobs it scraped.
                log.error(
                    "parse_failed_carried_over",
                    job_id=job.job_id,
                    error=str(exc),
                )
                parse_failed += 1
                skipped_count += 1
                continue

            record_route(job, routed, routing_rules, now=now)
            llm_calls_today += int(routed.llm_called)
            llm_parses += int(routed.decision.route is router.Route.LLM)
            if routed.decision.route is router.Route.CARRIED_OVER:
                # Daily LLM budget spent (#71): no verdict, so the job stays in
                # the backlog for the next run, like a failed parse.
                carried_over_budget += 1
                skipped_count += 1
                continue
            parsed = routed.parsed
            apply_to_row(job, parsed)

            if routed.decision.route is router.Route.SKIPPED_FLOOR:
                # LOW_SCORE, scored from the dictionary parse; parse_mode on
                # the row says it never reached the LLM.
                not_applied_queue.append(
                    (job, LOW_SCORE, str(routed.dict_score), routed.dict_result))
                log.info("job_filtered", job_id=job.job_id, reason=LOW_SCORE,
                         value=round(routed.dict_score, 3), route="skipped_floor")
                parse_floored += 1
                skipped_count += 1
                continue

            # Layer 3 hard filter: employment type on the structured field.
            # Checked here rather than at scrape time because JobSpy leaves the
            # listing's own job_type blank far more often than the JD does.
            if filters.job_type_disallowed(parsed.job_type, cfg.filters.get("job_type")):
                not_applied_queue.append((job, JOB_TYPE_DISALLOWED, str(parsed.job_type), None))
                log.info("job_filtered", job_id=job.job_id, reason=JOB_TYPE_DISALLOWED,
                         value=str(parsed.job_type))
                skipped_count += 1
                continue

            # Layer 3 hard filter: years ceiling on structured field
            if filters.exceeds_years_ceiling(parsed.years_required, years_ceiling):
                not_applied_queue.append((job, HARD_FILTER_LAYER_3, str(parsed.years_required), None))
                log.info("job_filtered", job_id=job.job_id, reason=HARD_FILTER_LAYER_3,
                         value=str(parsed.years_required))
                skipped_count += 1
                continue

            # --- Layer 4: scoring (shared with pasted adverts, src.tailor) ---
            result = score_job(profile, job, parsed, scrape_window_hours=hours_old,
                               ignore_applicants=ignore_applicants)

            # Log every score, matched or not, with the components that made
            # it. Without this a run is opaque: a batch of near-misses at 0.48
            # means the threshold is slightly high, while a batch at 0.15 means
            # the search term was simply wrong for this profile — and those
            # call for opposite fixes. Runs on an ephemeral runner have no
            # other way to surface it, since the CSV index isn't written there.
            log.info(
                "job_scored",
                n=index + 1,
                of=len(passing),
                job_id=job.job_id,
                company=job.company,
                role=job.role,
                term=term_of.get(job.job_id, ""),
                score=round(result.final_score, 3),
                threshold=threshold_for(job.site, job.role, job.jd_text),
                matched=result.apply,
                fit=round(result.fit, 3),
                success_prob=round(result.success_prob, 3),
                recency=round(result.recency, 3),
                applicants=job.applicants_count,
                lead_entry=round(result.lead_entry, 3),
                similarity_scaled=round(result.similarity_scaled, 3),
                keyword_repetition=round(result.keyword_repetition, 3),
                project=round(result.project_score, 3),
                role_level=parsed.role_level,
                years_required=parsed.years_required,
            )

            if not result.apply:
                not_applied_queue.append((job, LOW_SCORE, str(result.final_score), result))
                skipped_count += 1
                continue

            # --- Layer 5 + 7: build selection_json, persist applied row ---
            built = build_applied(profile, job, parsed, result)
            if built is None:
                log.error(BUILD_FAILURE, job_id=job.job_id, reason="selection_returned_none")
                not_applied_queue.append((job, BUILD_FAILURE, None, result))
                skipped_count += 1
                continue
            selection, gap_skills, title_alias = (
                built.selection, built.gap_skills, built.title_alias)
            session.add(built.applied)
            job.outcome = "matched"
            job.outcome_at = now

            session.flush()

            # --- Layer 8: notify ---
            if not dry_run:
                endpoint_url = resolve_endpoint_base_url(str(cfg.endpoint.base_url))

                # --- Layer 6: the resume, ready before the message goes ---
                # Amends hard rule #8 by explicit operator decision: without
                # this, a run triggered from the phone produces links that
                # 404 until the laptop is opened, because the endpoint that
                # renders on demand lives there. The PDF is attached to the
                # message (prerender.delivery: telegram, #99) or linked on S3.
                # Best-effort — a render failure must not cost us the
                # notification.
                resume = for_notification(job.job_id, session)

                try:
                    send_match_notification(
                        job=job,
                        parsed=parsed,
                        result=result,
                        gap_skills=gap_skills,
                        endpoint_base_url=endpoint_url,
                        title_alias=title_alias,
                        matched_skills=built.matched_skills,
                        **{"resume_skills": built.resume_skills, **resume},
                    )
                except Exception as exc:
                    log.error("notification_error", job_id=job.job_id, error=str(exc))
            else:
                log.info(
                    "dry_run_match",
                    job_id=job.job_id,
                    company=job.company,
                    role=job.role,
                    score=result.final_score,
                    title_alias=title_alias,
                )

            matched_count += 1
            log.info(
                "selection_built",
                job_id=job.job_id,
                score=result.final_score,
                entries=len(selection.entries),
                work=len(selection.work_entries()),
                projects=len(selection.project_entries()),
                coverage=round(selection.keyword_coverage, 3),
                lead_coverage=round(selection.lead_entry_coverage, 3),
            )

            if short_circuit and matched_count + skipped_count >= short_circuit:
                not_reached = len(passing) - (index + 1)
                log.info("short_circuit", threshold=short_circuit, not_reached=not_reached)
                break

        # --- Persist not-applied records (+ Layer 9 skipped/near-dup rows) ---
        _write_not_applied(session, not_applied_queue, now, dry_run=dry_run)

        # --- Advance rotation past every term used this run ---
        if not manual_terms:
            rotation.advance(session, terms, step=len(run_terms))

        session.commit()

        # --- Layer 3: fold this run's parses into the skill vocabulary ---
        # Nothing else rebuilds it: run by hand only, it sat unchanged from
        # 2026-08-19 to 2026-10-16 while ~1,000 parsed jobs went uncounted
        # (BigQuery, Redshift, Delta Lake all missing). Best-effort -- a
        # failure leaves last run's vocabulary, which still works.
        # Only after a run that parsed with the LLM: the vocabulary counts the
        # model's own skills, so without new ones a rebuild re-reads every
        # stored parse (~0.1 MB, ~20 runs a day with the Easy Apply bot) to
        # write the same counts (#201).
        try:
            from src.state import vocabulary

            if llm_parses:
                vocabulary.rebuild(session)
                session.commit()
            else:
                log.info("vocabulary_rebuild_skipped", reason="no LLM parses this run")
        except Exception as exc:  # noqa: BLE001 - must not fail the run
            session.rollback()
            log.warning("vocabulary_rebuild_failed", error=str(exc)[:200])

        # --- Layer 9: regenerate the local CSV index (best-effort) ---
        # Skipped on GitHub Actions: the runner's filesystem is destroyed when
        # the job ends, so there is nowhere durable to write. Nothing is lost —
        # the index is a projection of the rows just committed to Postgres, so
        # the next local run (or opening the dashboard) regenerates it with
        # this run's results included.
        if os.environ.get("GITHUB_ACTIONS"):
            log.info("index_export_skipped", reason="ephemeral_runner")
        elif not settings.analytics.local.get("export_after_run", False):
            # Off by default (#201): a full export read every match on every
            # run (33.8 MB on Neon; the Easy Apply loop runs ~20 a day). The
            # dashboard shows the same rows; `python -m src.cli.export` writes
            # the CSVs on demand.
            log.info("index_export_skipped", reason="export_after_run off")
        else:
            analytics.export_index(session)

    # Taps on this run's own notifications, made while it was still working.
    _record_taps(log, "end")

    # --- Layer 8: run summary -- every job accounted for ---
    outcomes: dict[str, int] = {}
    for _job, reason, _detail, _scores in not_applied_queue:
        outcomes[reason] = outcomes.get(reason, 0) + 1
    if empty_jd_count:
        outcomes["EMPTY_JD"] = empty_jd_count
    if parse_failed:
        outcomes["PARSE_FAILED"] = parse_failed
    if not_reached:
        outcomes["NOT_REACHED"] = not_reached
    if carried_over_budget:
        outcomes["LLM_BUDGET_CARRIED"] = carried_over_budget
    try:
        send_dry_run_summary(
            scraped=scraped_count,
            skipped=skipped_count,
            applied=matched_count,
            backlog=len(backlog),
            outcomes=outcomes,
            dry_run=dry_run,
            coverage=ats_coverage,
        )
    except Exception as exc:
        log.error("telegram_summary_error", error=str(exc))

    log.info(
        "run_complete",
        dry_run=dry_run,
        scraped=scraped_count,
        backlog=len(backlog),
        matched=matched_count,
        skipped=skipped_count,
        outcomes=outcomes,
        # Of the LOW_SCORE jobs, how many were decided below the parse floor
        # without an LLM call (#100).
        parse_floored=parse_floored,
        # True when every LLM provider ran out of quota and the dictionary
        # parsed the rest of the run.
        llm_exhausted=llm_exhausted,
    )
    return 0


# Kept importable from here; the steps live in src.tailor (shared with #20).
from src.tailor import bullet_texts as _bullet_texts  # noqa: E402,F401
from src.tailor import compute_gap_skills as _compute_gap_skills  # noqa: E402,F401


def _write_not_applied(session, queue: list, now: datetime, *, dry_run: bool = False) -> None:
    """Persist a verdict for every rejected job, with the scores behind it.

    `not_applied.job_id` is a NOT NULL FK to all_jobs.job_id. Post-parse
    rejections went through `dedup.resolve_batch` so they exist; pre-filter
    rejections (DUPLICATE/LOCATION/...) are rejected BEFORE the batch
    insert, so they did not.

    This used to skip those absent rows to protect the commit, and the effect
    was that two whole rejection reasons never reached the database at all:
    across 693 rows there was not one company-cooldown (since removed) and not
    one LOCATION_DISALLOWED, despite 51 companies sitting in cooldown. The
    filters were invisible — there was no way to ask what a rule cost. So the
    missing all_jobs rows are now INSERTED first (`_ensure_all_jobs_rows`)
    instead of the verdict being dropped.

    Scores are recorded too. Every row written before today had NULL
    fit/success_prob/recency/final because the SelectionResult was discarded
    here, leaving the rejected population unauditable; the only reason a later
    audit could reconstruct anything was that LOW_SCORE happens to stringify
    the final score into reason_detail.

    The Layer 9 index is no longer appended here: the CSVs are derived from
    these rows by `analytics.export_index` after the commit (see `_run`).
    """
    from src.state.models import NotApplied

    if not queue:
        return
    _ensure_all_jobs_rows(session, [job for job, _r, _d, _s in queue])

    for job, reason, detail, scores in queue:
        session.merge(NotApplied(
            job_id=job.job_id,
            reason_category=reason,
            reason_detail=detail,
            fit_score=scores.fit if scores else None,
            success_prob=scores.success_prob if scores else None,
            recency_score=scores.recency if scores else None,
            final_score=scores.final_score if scores else None,
            not_applied_at=now,
        ))


#: Columns a fresh scrape is allowed to refresh on a row already in all_jobs.
#: Everything else (the parsed fields) is left for this run's re-parse to
#: overwrite, so a parse that fails this time cannot blank what an earlier run
#: learned.
_SCRAPED_FIELDS = (
    "company", "role", "site", "location", "job_url", "posted_at", "scraped_at",
    "jd_text", "jd_embedding", "job_type", "applicants_text", "applicants_count",
    "job_url_direct", "job_level", "experience_range",
)


def _load_backlog(session, now: datetime, days: int, exclude: set[str]) -> list:
    """Jobs scraped in the last ``days`` that never got a verdict, oldest first.

    A job gets a verdict -- a row in `applied` or `not_applied` -- once it is
    processed. One without either was scraped and then never reached: the time
    budget ran out, or every LLM provider was out of budget. The scrape window
    is an hour, so such a job is almost never scraped again; without this it
    was dropped for good (10 of 40 on run 37333275047). Jobs this run just
    scraped are excluded -- they are already in the batch.
    """
    from sqlalchemy import exists, select

    from src.state.models import AllJobs, Applied, NotApplied

    if days <= 0:
        return []
    rows = session.scalars(
        select(AllJobs)
        .where(AllJobs.scraped_at >= now - timedelta(days=days))
        .where(AllJobs.jd_text.isnot(None), AllJobs.jd_text != "")
        .where(~exists().where(Applied.job_id == AllJobs.job_id))
        .where(~exists().where(NotApplied.job_id == AllJobs.job_id))
        .order_by(AllJobs.scraped_at)
    ).all()
    return [row for row in rows if row.job_id not in exclude]


def _upsert_scraped(session, jobs: list) -> list:
    """Persist this run's passing jobs; return the instances to work on.

    ``existing_job_ids`` skips only jobs already NOTIFIED, so a job rejected by
    an earlier run comes back here to be re-scored -- and its row is already in
    all_jobs. Adding a fresh instance for it violated the primary key and
    crashed the whole run (2026-10-04, two runs 17 minutes apart under the
    1-hour window, both returning the same Haystack listing). An existing row is
    instead refreshed in place from the scrape, and that persistent row is what
    the rest of the run mutates.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import defer

    from src.state.models import AllJobs

    if not jobs:
        return []
    # Without the description and its embedding (7 of ~9 KB a row): the
    # scrape overwrites both just below, so reading them was pure network
    # transfer (#201). A row whose scrape lacks one loads it on first use.
    present = {
        row.job_id: row
        for row in session.scalars(
            select(AllJobs).options(defer(AllJobs.jd_text), defer(AllJobs.jd_embedding))
            .where(AllJobs.job_id.in_([j.job_id for j in jobs]))
        )
    }
    out = []
    for job in jobs:
        row = present.get(job.job_id)
        if row is None:
            session.add(job)
            out.append(job)
            # A second instance of this job id later in the batch refreshes
            # this one instead of inserting a duplicate.
            present[job.job_id] = job
            continue
        for field in _SCRAPED_FIELDS:
            value = getattr(job, field)
            if value is not None:
                setattr(row, field, value)
        out.append(row)
    session.flush()
    return out


def _ensure_all_jobs_rows(session, jobs: list) -> None:
    """Insert any of ``jobs`` that all_jobs has not seen, so a verdict can FK.

    INSERT-only, never merge: these instances come straight off the scraper
    and carry nulls for every parsed column, so merging one onto an existing
    row would blank its jd_embedding, required_skills and role_* fields. A job
    already present keeps whatever the pipeline previously learned about it.
    """
    from sqlalchemy import select

    from src.state.models import AllJobs

    job_ids = [job.job_id for job in jobs]
    if not job_ids:
        return
    present = set(
        session.execute(
            select(AllJobs.job_id).where(AllJobs.job_id.in_(job_ids))
        ).scalars()
    )
    seen: set[str] = set()
    for job in jobs:
        if job.job_id in present or job.job_id in seen:
            continue
        seen.add(job.job_id)
        session.add(job)
    session.flush()


if __name__ == "__main__":
    raise SystemExit(main())
