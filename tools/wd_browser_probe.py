"""#343/#381 probe: do many Workday boards read through real Edge on a GitHub runner hold up,
where plain HTTP gets 429 within a minute? Each board's job list is fetched from inside its own
careers page, 3 s apart, and what came back is printed. Edge identifies itself as itself; no
stealth. Writes nothing.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BOARDS = """slihrms/wd3/Linxon revvity/wd103/External trafigura/wd3/Puma_Energy_Careers masco/wd1/Behr
clearwateranalytics/wd1/clearwater_analytics_careers polaris/wd5/PolarisJobs vxi/site.wd12/Careers
qualys/wd5/Careers sandvik/wd3/coromant-jobs rgare/wd1/careers ameriprise/wd5/Ameriprise
citicclsa/wd3/External ssctech/site.wd1/SSCTechnologies litera/wd12/Litera_Careers chevron/wd5/jobs
lambweston/wd1/cte halma/wd3/halma servicetitan/wd1/servicetitan cardinalhealth/wd1/ext
drivenbrands/site.wd1/drivenbrandscareersite armacell/wd3/career-armacell disney/wd5/disneycareerdc
kainos/wd3/Kainos revantage/wd1/Revantage sec/wd3/samsung_jobs""".split()
BODY = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
GAP = 3.0


def host(b: str) -> str:
    t, s, _ = b.split("/", 2)
    return f"https://{s[5:]}.myworkdaysite.com" if s.startswith("site.") else f"https://{t}.{s}.myworkdayjobs.com"


def page_url(b: str) -> str:
    t, s, site = b.split("/", 2)
    return f"{host(b)}/recruiting/{t}/{site}" if s.startswith("site.") else f"{host(b)}/{site}"


def api_url(b: str) -> str:
    t, _s, site = b.split("/", 2)
    return f"{host(b)}/wday/cxs/{t}/{site}/jobs"


def plain(b: str):
    req = urllib.request.Request(api_url(b), data=json.dumps(BODY).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:  # noqa: BLE001
        return f"err {type(e).__name__}"


def browser(boards: list[str], channel: str) -> dict:
    counts: dict = {}
    with sync_playwright() as p:
        br = p.chromium.launch(channel=channel, headless=False)
        page = br.new_context(locale="en-US").new_page()
        for b in boards:
            t0 = time.monotonic()
            try:
                resp = page.goto(page_url(b), wait_until="domcontentloaded", timeout=45000)
                ps = resp.status if resp else None
                api, total = page.evaluate("""async ([u, body]) => {
                    const r = await fetch(u, {method: 'POST', headers: {'Content-Type': 'application/json',
                        'Accept': 'application/json'}, body: JSON.stringify(body)});
                    let total = null; try { total = (await r.json()).total } catch (e) {}
                    return [r.status, total] }""", [api_url(b), BODY])
            except Exception as e:  # noqa: BLE001
                ps, api, total = "err", type(e).__name__, None
            counts[api] = counts.get(api, 0) + 1
            print(f"  page={ps} api={api} total={total} {time.monotonic() - t0:4.1f}s {b}", flush=True)
            time.sleep(GAP)
        br.close()
    return counts


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "browser"
    if mode == "plain":
        print("== plain HTTP from this runner, 3 s apart", flush=True)
        counts: dict = {}
        for b in ["zzqx-no-such-board-7f3k/wd5/External"] + BOARDS:
            s = plain(b)
            counts[s] = counts.get(s, 0) + 1
            print(f"  plain {s} {b}", flush=True)
            time.sleep(GAP)
        print("== plain statuses:", counts)
    else:
        print("== real Edge (headed, xvfb), 3 s apart", flush=True)
        print("== browser api statuses:", browser(BOARDS, "msedge"))


if __name__ == "__main__":
    main()
