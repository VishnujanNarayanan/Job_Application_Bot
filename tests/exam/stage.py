"""Puts an exam page before a filler and hands the result to the judge."""
from __future__ import annotations
import json, os, secrets, signal, time, traceback
from pathlib import Path
from .judge import judge

HERE = Path(__file__).parent
CSS = """body{font:15px sans-serif;margin:20px;max-width:760px}.w{margin:14px 0;position:relative}.box,.arrow,input[type=text],select{min-height:24px}.box{border:1px solid #888;padding:4px;width:300px;cursor:pointer;display:block}
.pop{position:absolute;z-index:9;background:#fff;border:1px solid #555;min-width:260px;margin:0;inset:auto}.w>.pop,.box>.pop{top:100%;left:0}.rows{max-height:220px;overflow:auto}.opt{padding:5px 8px;cursor:pointer;box-sizing:border-box}.opt.hl{background:#def}ul{margin:0;padding:0;list-style:none}
.grp{font-weight:bold;padding:5px 8px}.note{padding:6px;color:#666}.gone{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}.opt1{display:block}.opt1:has(.gone){border:1px solid #aaa;padding:4px;margin:3px}.pick{display:inline-block;border:1px solid #999;padding:4px 14px;margin:3px;cursor:pointer}.on{background:#cde}
.day{cursor:pointer;padding:5px;text-align:center}.out{color:#aaa}.seg{padding:2px 4px}.sw{width:44px;height:22px}.dial{border:1px solid #000;display:block}.chip{background:#eee;margin:2px;padding:2px 6px}.err{color:#b00}.over{position:fixed;left:0;right:0;bottom:0;height:260px;background:#eee;border-top:2px solid;z-index:50;padding:12px}.over.mid{top:120px;left:20%;right:20%;height:300px}"""
VARIANTS = {"plain": {}, "slow": {"slow": 2.5}, "small": {"size": (1024, 600), "turn": True}}


def launch(p):
    try: return p.chromium.launch(headless=True)
    except Exception:  # the browser this Playwright asks for is not here: the newest one that is
        found = sorted(Path("~/.cache/ms-playwright").expanduser().glob("chromium_headless_shell-*/*/chrome-headless-shell"))
        return p.chromium.launch(headless=True, executable_path=str(found[-1]))


def html(spec: dict, key: str) -> str:
    js = (HERE / "widgets.js").read_text().replace("__KEY__", key).replace("__SPEC__", json.dumps(spec).replace("</", "<\\/"))
    real = "<link rel=stylesheet href=/libs.css><script src=/libs.js></script>" if any(b["w"] == "lib" for b in spec["boxes"]) else ""
    return f"<!doctype html><html lang=en><head><meta charset=utf-8><title>Apply</title><style>{CSS}</style>{real}</head><body><script>{js}</script></body></html>"


def sit(browser, case: dict, filler, variant: str = "plain", limit: int = 60) -> dict:
    v, key, t0 = VARIANTS[variant], "k" + secrets.token_hex(8), time.time()
    spec = {**case["spec"], "slow": v.get("slow", 1)}
    if v.get("turn") and not spec.get("steps"): spec["boxes"] = spec["boxes"][::-1]
    w, h = v.get("size", (1366, 900))
    ctx = browser.new_context(viewport={"width": w, "height": h})
    doc = html(spec, key)
    def serve(route):
        u, inner = route.request.url, "http://forms.other.test/inner" if case.get("frame") == "other" else "/inner"
        if u.endswith(("/libs.js", "/libs.css")):
            return route.fulfill(status=200, content_type="text/css" if u.endswith("css") else "text/javascript", body=(HERE / "libs/dist" / u.rsplit("/", 1)[1]).read_text().replace("__KEY__", key))
        if u.endswith("/apply") and case.get("frame"): body = f"<!doctype html><title>Apply</title><h1>Careers</h1><iframe src='{inner}' style='width:900px;height:1100px'></iframe>"
        elif u.endswith(("/apply", "/inner")): body = doc
        else: body = "[]" if "/options" in u else "<p>-</p>"
        route.fulfill(status=200, content_type="text/html", body=body)
    ctx.route("**/*", serve)
    page = ctx.new_page(); page.set_default_timeout(6000)
    page.goto("http://exam.test/apply")
    frame = next(f for f in page.frames if f.url.endswith("/inner")) if case.get("frame") else page.main_frame
    if case.get("frame"): frame.wait_for_function("k=>!!window[k]", arg=key)
    def late(*_): raise TimeoutError("too long")
    old = signal.signal(signal.SIGALRM, late); signal.alarm(limit)
    crash = None
    try: report = filler(page, dict(case["answers"]), {"case": case, "frame": frame, "key": key, "files": {"resume.pdf": str(resume())}})
    except Exception as x: report, crash = {"filled": [], "stopped": False}, f"{type(x).__name__}: {str(x).splitlines()[0][:160]}" + ("\n" + traceback.format_exc() if os.environ.get("EXAM_TRACE") else "")
    finally: signal.alarm(0); signal.signal(signal.SIGALRM, old)
    page.wait_for_timeout(350)  # what a box does after it is left
    state = frame.evaluate("k=>window[k].state()", key)
    out = {"name": case["name"], "group": case["group"], "variant": variant, **judge(case, state, report), "report": report, "held": state["held"], "sec": round(time.time() - t0, 1)}
    if crash: out.update(result="fail", what=f"crashed: {crash}; {out['what']}")
    ctx.close()
    return out


def resume() -> Path:
    p = Path("/tmp/exam-resume/resume.pdf"); p.parent.mkdir(exist_ok=True)
    if not p.exists(): p.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return p
