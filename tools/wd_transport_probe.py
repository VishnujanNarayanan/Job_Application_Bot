"""Probe for the browser lane (#343/#381): the poller's canary and 30 Workday boards through
Lane + BrowserHttp in real Edge, exactly as the poll runs them. Writes nothing."""
import time

from sqlalchemy import text

from src.scraper import ats, ats_poller
from src.scraper.browser_http import BrowserHttp

BOARDS = """slihrms/wd3/Linxon revvity/wd103/External trafigura/wd3/Puma_Energy_Careers masco/wd1/Behr
clearwateranalytics/wd1/clearwater_analytics_careers polaris/wd5/PolarisJobs vxi/site.wd12/Careers
qualys/wd5/Careers sandvik/wd3/coromant-jobs rgare/wd1/careers ameriprise/wd5/Ameriprise
citicclsa/wd3/External ssctech/site.wd1/SSCTechnologies litera/wd12/Litera_Careers chevron/wd5/jobs
lambweston/wd1/cte halma/wd3/halma servicetitan/wd1/servicetitan cardinalhealth/wd1/ext
drivenbrands/site.wd1/drivenbrandscareersite armacell/wd3/career-armacell disney/wd5/disneycareerdc
kainos/wd3/Kainos revantage/wd1/Revantage sec/wd3/samsung_jobs accenture/wd103/AccentureCareers
factset/wd108/FactSetCareers crowe/wd1/External jll/wd1/jllcareers amgen/wd1/Careers""".split()

http = BrowserHttp()
lane = ats_poller.Lane("workday", 3.0, get=http.get, post=http.post)
lane.single = True
lane.browser = True
t0 = time.monotonic()
from src.scraper.browser_http import workday_page
cu = ats.list_url("workday", f"{ats_poller.CANARY}/wd5/External")
print("canary page:", workday_page(cu), flush=True)
try:
    r = http.post(cu, timeout=30, json=ats.workday_search())
    print("canary direct:", r.status_code, r.text[:200], flush=True)
except Exception as e:
    print("canary direct raised:", repr(e)[:400], flush=True)
print("canary_ok:", ats_poller.canary_ok(lane), "status:", getattr(lane, "last_status", None), flush=True)
results = ats_poller.fetch_lists([ats_poller.Board("workday", b, b.split("/")[0], b.split("/")[0]) for b in BOARDS],
                                 {"workday": lane}, budget_s=15 * 60)
ok = [r for r in results if not r.error]
print(f"boards reached {len(results)}/{len(BOARDS)}, ok {len(ok)}, postings {sum(len(r.postings) for r in ok)}, "
      f"requests {lane.requests}, throttled {lane.throttled}, {time.monotonic() - t0:.0f}s", flush=True)
for r in results:
    print("  ", r.board.board_id, "error=" + str(r.error) if r.error else f"postings={len(r.postings)}", flush=True)
first = next((p for r in ok for p in r.postings), None)
if first:
    det = ats_poller.fetch_details([first], {"workday": lane}, delay=3.0)
    print("detail:", first.posting_id, det, "description chars:", len(first.description or ""), flush=True)
http.close()
