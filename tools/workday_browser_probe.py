"""One Workday board opened in real Edge (not a bare request): what does Workday answer?

Run on GitHub Actions to tell an IP block from a client block (#313). Edge identifies itself
as itself; no stealth, no spoofing. One board at a time.
"""
import sys
import time

from playwright.sync_api import sync_playwright

BOARDS = sys.argv[1:] or ["https://workday.wd5.myworkdayjobs.com/Workday"]

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=False)
    pg = b.new_page()
    for board in BOARDS:
        seen = []
        pg.on("response", lambda r: seen.append((r.status, r.request.method, r.url[:110]))
              if "/wday/cxs/" in r.url or r.url.rstrip("/") == board.rstrip("/") else None)
        pg.goto(board, wait_until="domcontentloaded", timeout=60000)
        time.sleep(12)
        print("BOARD", board, "UA", pg.evaluate("navigator.userAgent"))
        for s in seen:
            print("  ", *s)
        jobs = [s for s in seen if s[2].endswith("/jobs")]
        print("RESULT", board, "jobs list:", jobs[0][0] if jobs else "never requested")
        print("  page:", pg.inner_text("body")[:200].replace("\n", " | "))
        pg.remove_listener("response", pg.listeners("response")[0]) if hasattr(pg, "listeners") else None
        time.sleep(5)
    b.close()
