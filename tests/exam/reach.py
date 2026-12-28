"""From the job page to its form: small sites of one to three pages, each a way real ones do it.
The filler must end on the right page with the right state, and press nothing it must not (every wrong press is logged)."""
from __future__ import annotations
import sys
from src.atsapply.forms.reach import reach

FORM = "<h1>Apply</h1><form><label>First name <input name=a></label><label>Email <input type=email name=b></label><label>Resume <input type=file name=c></label><button type=submit>Submit application</button></form>"
JOB = "<h1>Data Engineer</h1><p>We build pipelines. " + "Good pay and good people. " * 30 + "</p>"
LATE = lambda h, ms: f"<div id=x>Loading...</div><script>setTimeout(()=>x.innerHTML={h!r},{ms})</script>"
NO = "onclick=\"fetch('/wrong?'+encodeURIComponent(this.textContent));return false\""
SITES: dict[str, tuple[dict[str, str], str]] = {
    "the form is there already": ({"/": JOB + FORM}, "form"),
    "a link": ({"/": JOB + "<a href=/f>Apply now</a>", "/f": FORM}, "form"),
    "a link to a new tab": ({"/": JOB + "<a href=/f target=_blank>Apply for this job</a>", "/f": FORM}, "form"),
    "a button that opens the form below": ({"/": JOB + f"<button onclick='f.hidden=false;this.remove()'>Apply</button><div id=f hidden>{FORM}</div>"}, "form"),
    "a tab called Application": ({"/": JOB + f"<div role=tablist><button role=tab {NO}>Overview</button><button role=tab onclick='f.hidden=false'>Application</button></div><div id=f hidden>{FORM}</div>"}, "form"),
    "a tab whose form is drawn late": ({"/": JOB + f"<div role=tablist><button role=tab {NO}>Overview</button><button role=tab onclick=\"setTimeout(()=>x.innerHTML=f.innerHTML,2500)\">Application</button></div><div id=x></div><template id=f>{FORM}</template>"}, "form"),
    "a new tab that takes its time": ({"/": JOB + "<button onclick=\"this.textContent='Applying';document.title='x';setTimeout(()=>window.open('/f'),2500)\">Apply for job</button>", "/f": FORM}, "form"),
    "a page that takes its time": ({"/": JOB + "<button onclick=\"this.after('One moment');setTimeout(()=>location='/f',2500)\">Apply for job</button>", "/f": FORM}, "form"),
    "wants a sign-in by mail": ({"/": JOB + "<a href=/g>Apply</a>", "/g": f"<h2>Sign in to discover your future</h2><label>Email Address * <input type=email></label><button {NO}>Send me a sign-in link</button> OR <button {NO}>Sign in with Google</button>"}, "sign-in"),
    "a page that says to register first": ({"/": JOB + "<a href=/g>Apply</a>", "/g": "<h2>Message</h2><p>To apply for a position, you must first register in the system. If you have already registered, please <a href=/l>log in</a>.</p>"}, "sign-in"),
    "a form still greyed out beside its Submit": ({"/": "<h1>Data Engineer</h1>" + "<fieldset disabled id=s><label>First name <input name=a></label><label>Email <input name=b></label><label>Resume <input type=file name=c></label></fieldset><button type=button " + NO + ">Submit application</button>" + "<script>setTimeout(()=>s.disabled=false,4000)</script>"}, "form"),
    "a Submit that leads to the form, and the boxes of a cookie window": ({"/": JOB + "<button onclick=\"location='/f'\">Submit your application now</button><div id=onetrust-consent-sdk hidden><p>Cookie list</p><input type=text aria-label='Cookie list search'></div>", "/f": FORM}, "form"),
    "a form greyed out for good": ({"/": "<h1>Data Engineer</h1>" + "<fieldset disabled id=s><label>First name <input name=a></label><label>Email <input name=b></label><label>Resume <input type=file name=c></label></fieldset><button type=button " + NO + ">Submit application</button>"}, "lost"),
    "boxes drawn long after their Submit": ({"/": "<h1>Data Engineer</h1><div id=x hidden><input name=q></div><div id=y></div><button type=button " + NO + ">Submit application</button><script>setTimeout(()=>y.innerHTML='<label>First name <input></label><label>Email <input type=email></label><label>Resume <input type=file></label>',9000)</script>"}, "no-apply"),
    "an Apply that would send the form it stands in": ({"/": "<h1>Data Engineer</h1><form><label>Your message <textarea></textarea></label><button type=submit " + NO + ">Apply</button></form>"}, "no-apply"),
    "a link that does nothing when pressed": ({"/": JOB + "<a href=/f onclick='return false'>Apply now</a>", "/f": FORM}, "form"),
    "only by mail": ({"/": JOB + "<a href='mailto:jobs@example.com'>Apply now</a>"}, "no-apply"),
    "an address first": ({"/": JOB + "<a href=/g>Apply now</a>", "/g": f"<h2>Job application form</h2><p>Authentication. You do not have to sign in with a password.</p><label>Email Address <input type=email></label><label><input type=checkbox>I agree with the terms and conditions</label><button {NO}>Next</button>"}, "sign-in"),
    "a shop with many ticks": ({"/": "<h1>Books</h1><label>What are you looking for? <input></label>" + "".join(f"<p>Book {i} <label><input type=checkbox>Compare</label></p>" for i in range(12))}, "no-apply"),
    "two that look the same, the first does nothing": ({"/": "<button>Apply</button>" + JOB + "<button onclick=\"location='/f'\">Apply</button>", "/f": FORM}, "form"),
    "something unseen lies over the page": ({"/": JOB + "<button onclick=\"location='/f'\">Submit your application now</button><div style='position:fixed;inset:0'></div>", "/f": FORM}, "form"),
    "a link styled as a tab": ({"/": JOB + "<a href=/f>Application</a>", "/f": FORM}, "form"),
    "with LinkedIn beside it": ({"/": JOB + f"<button {NO}>Apply with LinkedIn</button><button {NO}>Apply with Indeed</button><a href=/f>Apply</a>", "/f": FORM}, "form"),
    "a choice: by hand": ({"/": JOB + "<a href=/c>Apply</a>", "/c": f"<h2>Start your application</h2><button {NO}>Autofill with Resume</button><button onclick=\"location='/f'\">Apply Manually</button><button {NO}>Use My Last Application</button>", "/f": FORM}, "form"),
    "a choice in a window": ({"/": JOB + f"<button onclick='d.showModal()'>Apply</button><dialog id=d><h2>How would you like to apply?</h2><button {NO}>Apply with LinkedIn</button><a href=/f>Apply manually</a></dialog>", "/f": FORM}, "form"),
    "as a guest": ({"/": JOB + "<a href=/g>Apply now</a>", "/g": "<h2>Sign in</h2><label>Email <input type=email></label><label>Password <input type=password></label><button>Sign in</button><a href=/f>Continue as guest</a>", "/f": FORM}, "form"),
    "a cookie banner over it": ({"/": JOB + "<a href=/f>Apply now</a><div style='position:fixed;inset:0;background:#fffc' id=k>We use cookies. <button onclick='k.remove()'>Accept all</button></div>", "/f": FORM}, "form"),
    "a window over a page that has a search for jobs in its head": ({"/": "<header><input type=search aria-label='Search jobs and keywords'><button type=button aria-label='Close search bar'>x</button></header>" + JOB + "<button type=button onclick=\"w.style.display='block'\">Apply Now</button><div id=w role=dialog style='display:none;position:fixed;top:40px;left:40px;background:#fff'><button type=button aria-label=Close>x</button><input placeholder='Enter Your Email'><input placeholder='Enter Your Name'><input placeholder='Enter Your Phone Number'><label>Add Your Resume:* <input type=file></label><button type=button>Submit application</button></div>"}, "form"),
    "a notice to agree to before the form": ({"/": JOB + "<button type=button onclick=\"w.style.display='block'\">Apply now</button><div id=w role=dialog style='display:none;position:fixed;inset:60px;background:#fff'><button type=button aria-label=Close onclick=\"w.style.display='none'\">×</button><h2>Before you apply</h2><p>Ensure your resume and job application contain accurate information.</p><button type=button onclick=\"location='/f'\">OK</button></div>", "/f": FORM}, "form"),
    "a door with other companies' accounts only, and a small way to make one": ({"/": JOB + "<a href=/g>Apply now</a>", "/g": f"<div role=dialog style='position:fixed;inset:60px;background:#fff'><button type=button aria-label='Close window' {NO}>x</button><h2>Sign in</h2><p>If you are an employee, <a href=/in target=_blank>Sign in here</a></p><button type=button {NO}>Sign in using Microsoft</button><button type=button {NO}>Sign in using Google</button><p>First time here? <button type=button onclick=\"location='/new'\">Create an account</button></p></div>", "/new": "<h2>Create an account</h2><label>Email <input type=email></label><label>Password <input type=password></label><label>Confirm password <input type=password></label><button type=button " + NO + ">Create account</button>"}, "sign-in"),
    "a door with other companies' accounts only": ({"/": JOB + "<a href=/g>Apply now</a>", "/g": f"<h2>Sign in</h2><button type=button {NO}>Sign in using Microsoft</button><button type=button {NO}>Sign in using Google</button><p>First time here? <button type=button {NO}>Create an account</button></p>"}, "sign-in"),
    "a form that says for half a minute that it is loading": ({"/": "<h1>We are hiring</h1><div id=app>Loading...</div><script>setTimeout(()=>app.innerHTML=" + repr(FORM) + ",32000)</script>"}, "form"),
    "a page that is very slow": ({"/": LATE(FORM, 12000)}, "form"),
    "everything comes late": ({"/": LATE(JOB + "<a href=/f>Apply now</a>", 1800), "/f": LATE(FORM, 1800)}, "form"),
    "a newsletter and a search on the page": ({"/": "<input type=search placeholder='Search jobs'>" + JOB + f"<a href=/f>Apply now</a><footer><label>Your email <input type=email></label><button {NO}>Subscribe</button></footer>", "/f": FORM}, "form"),
    "two Apply buttons to one form": ({"/": "<a href=/f>Apply now</a>" + JOB + "<a href=/f>Apply now</a>", "/f": FORM}, "form"),
    "in a frame": ({"/": JOB + "<iframe src=/f width=800 height=600></iframe>", "/f": FORM}, "form"),
    "on through another site": ({"/": JOB + "<a href=http://other.test/>Apply on company website</a>", "other.test/": JOB + "<a href=/f>Apply for this position</a>", "/f": FORM}, "form"),
    "the button waits for a tick of its own": ({"/": JOB + "<a href=/c>I'm interested</a>", "/c": "<h2>Privacy</h2><p>We store your data.</p><button onclick=\"location='/f'\">I agree</button>", "/f": FORM}, "form"),
    "wants an account": ({"/": JOB + "<a href=/g>Apply</a>", "/g": "<h2>Sign in to apply</h2><label>Email <input type=email></label><label>Password <input type=password></label><button>Sign in</button>"}, "sign-in"),
    "the job is closed": ({"/": "<h1>Oops</h1><p>This job is no longer available.</p><a href=/jobs>See all jobs</a>"}, "closed"),
    "a shop": ({"/": "<h1>Offers</h1>" + "".join(f"<label><input type=checkbox>Compare</label><label>Quantity <input value=1></label>" for i in range(6)) + "<label>Email <input type=email></label><button>Sign up</button>"}, "no-apply"),
    "a list of jobs": ({"/": "<h1>Jobs</h1>" + "".join(f"<p>Job {i} <a href=/j{i}>Apply</a></p>" for i in range(6))}, "no-apply"),
    "no way to apply": ({"/": JOB + f"<button {NO}>Share</button><button {NO}>Save job</button>"}, "no-apply"),
}


def one(browser, name: str) -> tuple[bool, str]:
    pages, want = SITES[name]
    ctx, wrong = browser.new_context(), []
    def serve(route):
        u = route.request.url.split("://", 1)[1]
        host, path = u.split("/", 1)
        if path.startswith("wrong"): wrong.append(path); return route.fulfill(status=204, body="")
        body = pages.get(f"{host}/{path}") or pages.get("/" + path)
        route.fulfill(status=200 if body else 404, content_type="text/html", body=f"<!doctype html><title>t</title>{body or 'nothing here'}")
    ctx.route("**/*", serve)
    page = ctx.new_page(); page.goto("http://jobs.test/")
    try: end, got = reach(page)
    except Exception as x: got, end = f"crashed {x}"[:120], page
    there = got != "form" or any(f.locator("text=Submit application").count() for f in end.frames)
    ctx.close()
    return got == want and there and not wrong, f"{got}, wanted {want}" + (f", pressed {wrong}" if wrong else "") + ("" if there else ", no form there")


def some(names: list[str]) -> list[tuple[str, bool, str, float]]:
    import time
    from playwright.sync_api import sync_playwright
    from .stage import launch
    out = []
    with sync_playwright() as p:
        b = launch(p)
        for n in names:
            t = time.time(); good, what = one(b, n); out.append((n, good, what, time.time() - t))
        b.close()
    return out


if __name__ == "__main__":
    from multiprocessing import Pool
    only = [n for n in SITES if len(sys.argv) < 2 or sys.argv[1] in n]
    with Pool(6) as pool: got = [x for part in pool.imap_unordered(some, [only[i::6] for i in range(6)]) for x in part]
    for n, good, what, sec in got:
        if not good or sec > 15: print("FAIL" if not good else "slow", n, "|", what, f"| {sec:.0f} s")
    print(sum(x[1] for x in got), "of", len(got))
    sys.exit(not all(x[1] for x in got))
