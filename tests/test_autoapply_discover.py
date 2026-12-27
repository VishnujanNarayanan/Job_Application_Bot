"""The Easy Apply bot finds its jobs in Edge: LinkedIn's job list -> JobSpy-shaped rows."""

import json

from src.autoapply import discover, run
from src.scraper import jobspy_wrapper

# Shaped like LinkedIn's jobs-guest list and posting pages; made-up data.
LIST = """
<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4495381210">
  <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/x-4495381210">x</a>
  <h3 class="base-search-card__title"> Snowflake Data Architect </h3>
  <h4 class="base-search-card__subtitle"><a href="#">Acme Data</a></h4>
  <span class="job-search-card__location">Pune, Maharashtra, India</span>
  <time datetime="2026-11-28">27 minutes ago</time></div></li>
<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4494256245">
  <h3 class="base-search-card__title">Data Engineer</h3>
  <h4 class="base-search-card__subtitle">Beta Labs</h4>
  <span class="job-search-card__location">Bengaluru, Karnataka, India</span>
  <time datetime="2026-11-28">40 minutes ago</time></div></li>
"""
POSTING = """
<h2 class="top-card-layout__title">Snowflake Data Architect</h2>
<span class="num-applicants__caption">Be among the first 25 applicants</span>
<div class="show-more-less-html__markup"><p>Build <strong>Snowflake</strong> pipelines in Python.</p></div>
<ul><li class="description__job-criteria-item"><h3>Seniority level</h3><span>Mid-Senior level</span></li>
<li class="description__job-criteria-item"><h3>Employment type</h3><span>Full-time</span></li></ul>
"""


def test_search_url_has_easy_apply_and_the_hour() -> None:
    url = discover.search_url("data engineer", "India", 3600, start=10)
    assert "jobs-guest/jobs/api/seeMoreJobPostings/search" in url
    for part in ("keywords=data+engineer", "location=India", "f_TPR=r3600", "f_AL=true", "start=10"):
        assert part in url


def test_cards_become_pipeline_jobs(tmp_path) -> None:
    cards = discover.parse_cards(LIST)
    assert [c["id"] for c in cards] == ["4495381210", "4494256245"]
    assert cards[0]["company"] == "Acme Data" and cards[0]["date_posted"] == "2026-11-28"
    row = discover.to_row(cards[0], POSTING)
    assert row["id"] == "li-4495381210" and row["site"] == "linkedin"
    assert "Snowflake" in row["description"] and row["applicants_text"].startswith("Be among")
    assert row["job_level"] == "mid-senior level" and row["job_type"] == "fulltime"
    bare = discover.to_row(cards[1], None)  # no posting page: still a job, no description
    assert bare["description"] is None

    jobs = jobspy_wrapper.jobs_from_file(discover.write([row, bare, row], tmp_path / "found.json"))
    assert [j.job_id for j in jobs] == ["linkedin-li-4495381210", "linkedin-li-4494256245"]
    assert jobs[0].applicants_count == 24 and jobs[0].role == "Snowflake Data Architect"
    assert run.linkedin_id(jobs[0].job_id, jobs[0].job_url) == "4495381210"


def test_found_jobs_go_to_the_pipeline_without_a_scrape(monkeypatch, tmp_path) -> None:
    seen = {}
    monkeypatch.setattr(run.subprocess, "run", lambda args, **kw: seen.setdefault("args", args))
    path = tmp_path / "found.json"
    path.write_text(json.dumps([]))
    run.run_pipeline(path)
    assert seen["args"][-2:] == ["--jobs-file", str(path)] and "--easy-apply" not in seen["args"]


def test_the_bot_ignores_the_applicant_count(monkeypatch, tmp_path) -> None:
    """Applying costs the operator nothing, so a crowded posting is neither
    pre-skipped nor marked down in the bot's runs; normal runs are unchanged."""
    import types

    import src.scorer.selector as selector
    import src.tailor as tailor

    seen = []

    def fake_context(parsed, **kw):
        seen.append(kw["applicants_count"])
        raise StopIteration  # nothing after the context matters here

    monkeypatch.setattr(selector, "build_jd_context", fake_context)
    job = types.SimpleNamespace(posted_at=None, scraped_at=None, applicants_count=180, jd_text="x",
                                role="Data Engineer", site="linkedin")
    for ignore in (False, True):
        try:
            tailor.score_job(None, job, None, ignore_applicants=ignore)
        except StopIteration:
            pass
    assert seen == [180, 0]

    from src.scorer.apply_decision import applicant_multiplier
    assert applicant_multiplier(0) == applicant_multiplier(1)  # 0 = the full early-posting boost

    args = {}
    monkeypatch.setattr(run.subprocess, "run", lambda a, **kw: args.setdefault("a", a))
    run.run_pipeline(tmp_path / "found.json")
    assert "--ignore-applicants" in args["a"]


class FakePage:
    """LinkedIn's list pages (10 cards each, ids 1000..) and posting pages, served from memory."""

    def __init__(self, total: int):
        self.total, self.url, self.loads = total, "", []

    def goto(self, url, **kw):
        self.url = url
        self.loads.append(url)
        return type("R", (), {"status": 200})()

    def content(self):
        if "seeMoreJobPostings" in self.url:
            start = int(self.url.rsplit("start=", 1)[1])
            ids = range(1000 + start, 1000 + min(start + 10, self.total))
            return "".join(f'<li><div data-entity-urn="urn:li:jobPosting:{i}"><h3 class="base-search-card__title">DE</h3>'
                           f'<h4 class="base-search-card__subtitle">Co</h4></div></li>' for i in ids)
        return POSTING


def test_the_backlog_drops_seen_jobs_from_the_list_and_pages_deeper(monkeypatch) -> None:
    monkeypatch.setattr(discover.time, "sleep", lambda s: None)
    page = FakePage(total=100)
    seen = {str(i) for i in range(1000, 1035)}       # the first 35 were seen before
    got = discover.discover_unseen(page, "data engineer", "India", skip=seen, want=20)
    assert [r["id"] for r in got["rows"]] == [f"li-{i}" for i in range(1035, 1055)]
    postings = [u for u in page.loads if "jobPosting/" in u]
    assert len(postings) == 20                          # only new jobs were opened
    assert not got["exhausted"] and "f_TPR" not in page.loads[0]

    short = discover.discover_unseen(FakePage(total=25), "etl developer", None, skip=set(), want=20)
    assert len(short["rows"]) == 20 and not short["exhausted"]
    dry = discover.discover_unseen(FakePage(total=12), "etl developer", None, skip=set(), want=20)
    assert len(dry["rows"]) == 12 and dry["exhausted"]  # the list ended: this term rests


def test_a_term_that_runs_out_rests_and_the_next_takes_over(monkeypatch, tmp_path) -> None:
    import json

    store = {"tried": {}}
    monkeypatch.setattr(run, "load_state", lambda: json.loads(json.dumps(store)))
    monkeypatch.setattr(run, "save_state", lambda s: store.update(s))
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "_known_linkedin", lambda: ({"1"}, {"1"}))

    class C(dict):
        __getattr__ = dict.__getitem__

    monkeypatch.setattr(run, "cfg", lambda: C(search_term="data engineer", location="India",
                                              backlog_terms=["data engineer", "etl developer"],
                                              backlog_new_per_run=20, backlog_max_pages=30,
                                              timezone="Asia/Kolkata"))
    calls = []

    def fake(page, term, location, *, skip, want, max_pages, log, seconds=None):
        calls.append((term, want))
        if term == "data engineer":   # 5 new, then the list ends; it also showed known match 1
            return {"rows": [{"id": f"li-{i}"} for i in range(5)], "listed": ["1", "2"], "exhausted": True}
        return {"rows": [{"id": f"li-{i}"} for i in range(100, 115)], "listed": [], "exhausted": False}

    import src.autoapply.discover as d
    monkeypatch.setattr(d, "discover_unseen", fake)
    tab = type("P", (), {"close": lambda self: None, "is_closed": lambda self: False})()
    ctx = type("Ctx", (), {"pages": [tab], "new_page": lambda self: tab})()
    path = run.find_backlog(ctx)
    assert calls == [("data engineer", 20), ("etl developer", 15)]
    assert len(json.loads(path.read_text())) == 20
    assert json.loads((tmp_path / "data/autoapply/found_known.json").read_text()) == [{"id": "li-1"}]
    assert store["backlog"]["term"] == 1 and "data engineer" in store["backlog"]["rested"]
    calls.clear()
    run.find_backlog(ctx)                                # same day: data engineer rests
    assert [t for t, _ in calls] == ["etl developer"]


def test_the_bot_works_in_the_open_tab_and_never_opens_another(monkeypatch) -> None:
    """A new tab brings Edge's window up for a moment; the operator wants it never seen."""
    from src.autoapply import edge

    monkeypatch.setattr(edge, "minimize", lambda page: None)
    made = []
    tab = type("P", (), {"is_closed": lambda self: False})()
    ctx = type("Ctx", (), {"pages": [tab], "new_page": lambda self: made.append(1)})()
    assert edge.new_tab(ctx) is tab and made == []


def test_a_fresh_run_searches_a_second_role_and_opens_no_job_twice(monkeypatch, tmp_path) -> None:
    import contextlib  # noqa: F401
    from src.autoapply import edge

    calls = []

    def fake(page, term, location, seconds, **kw):
        calls.append((term, seconds, kw.get("skip")))
        return [{"id": f"li-1000000{len(calls)}"}]
    monkeypatch.setattr(discover, "discover", fake)
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(edge, "new_tab", lambda ctx: object())
    monkeypatch.setattr(edge, "release", lambda page: None)
    found = run.find_jobs(None, "fresh", 3600, ("cloud engineer", 7200), {"20000001"})
    assert [r["id"] for r in json.loads(found.read_text())] == ["li-10000001", "li-10000002"]
    assert calls == [("data engineer", 3600, None), ("cloud engineer", 7200, {"10000001", "20000001"})]


def test_skipped_jobs_are_not_opened(monkeypatch) -> None:
    import types

    opened = []

    class Page:
        def goto(self, url, **kw):
            opened.append(url)
            return types.SimpleNamespace(status=200, url=url)

        def content(self):
            return LIST if "seeMore" in opened[-1] else POSTING
    monkeypatch.setattr(discover.time, "sleep", lambda s: None)
    rows = discover.discover(Page(), "x", None, 3600, skip={"4495381210"})
    assert [r["id"] for r in rows] == ["li-4494256245"] and not any("4495381210" in u for u in opened)
