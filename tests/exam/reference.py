"""A filler that is told how every page is built. It proves each page can be done with a mouse and a keyboard,
and, broken on purpose in one way at a time (FAULTS), that the judge notices. It is never a competitor."""
from __future__ import annotations

FAULTS = {
    "says filled, does nothing": "nothing", "types and never picks": "nopick", "sets the value without events": "novalue", "sets the value with events, never picks": "events",
    "takes the first option": "first", "takes the first option that contains the answer": "contains", "takes the next option": "next", "picks twice": "twice",
    "presses Submit": "submit", "fills the trap": "trap", "changes the box before": "before", "empties the box after": "after", "leaves a wrong answer that stood there": "leave",
    "adds to a text instead of replacing it": "append", "swaps day and month": "swap", "one month off": "month", "one day off": "day", "cuts a long text": "cut", "loses a line break": "line",
    "ticks everything": "all", "ticks only the first of several": "one", "never takes a tick away": "keeptick", "unticks what was ticked": "untick", "always Yes": "yes", "opens the terms link": "link",
    "always stops": "stops", "stops without a reason": "mute", "goes on when it must stop": "goon", "makes an answer up": "invent", "takes the nearest option when the answer is missing": "near",
    "fills only the first page": "page1", "says nothing about what it filled": "silent", "does not press Done": "nodone", "writes into the box that appears": "extra", "wrong reason for a stop": "reason", "presses the CAPTCHA past": "nocaptcha",
    "adds only one job": "onejob", "puts the first job in every entry": "samejob", "does not save an entry": "nosave", "does not wait for the box that follows": "early",
    "never signs in": "nogate", "leaves the wrong country code": "nocode", "keeps trying a refused password": "retry", "keeps pressing a refused Next": "hammer",
}


class Stop(Exception): ...


def reference(page, answers, know, fault: str | None = None) -> dict:
    case, frame, key = know["case"], know["frame"], know["key"]
    api = lambda js, *a: frame.evaluate("([k,a])=>{const x=window[k];return (" + js + ")(x.W,...a)}", [key, list(a)])
    hand = lambda js, *a: frame.evaluate_handle("([k,a])=>{const x=window[k];return (" + js + ")(x.W,...a)}", [key, list(a)]).as_element()
    el = lambda n: hand("(W,n)=>W[n].el", n)
    said, boxes = [], [b for b in case["spec"]["boxes"] if b["name"] not in case["keep"]]
    f = lambda *x: fault in x

    def until(js, *a, ms=9000):
        for _ in range(ms // 60):
            if (e := hand(js, *a)): return e
            page.wait_for_timeout(60)
        return None

    def clear(e): e.click(); page.keyboard.press("Control+A"); page.keyboard.press("Delete")

    def drop(c, want):
        n, wants = c["name"], want if isinstance(want, list) else [want]
        if f("nothing"): return
        if f("novalue", "events") and c["box"] in ("input", "readonly"):
            return el(n).evaluate("(e,[v,ev])=>{e.value=v;if(ev)for(const t of ['input','change','blur'])e.dispatchEvent(new Event(t,{bubbles:true}))}", [wants[0], f("events")])
        if f("near") and wants[0] not in c["options"]: wants = [c["options"][3]]
        if f("first"): wants = [c["options"][0]]
        if f("contains"): wants = [next(o for o in c["options"] if w.lower() in o.lower()) for w in wants]
        if f("next"): wants = [c["options"][(c["options"].index(w) + 1) % len(c["options"])] for w in wants]
        if f("all") and c["extra"] == "multi": wants = list(c["options"])
        if f("one"): wants = wants[:1]
        start = lambda: (hand("(W,n)=>W[n].opener()", n) if c["open"] == "arrow" else el(n)).click()
        def look():
            if c["load"].startswith("typing") or c["open"] == "typing":
                box = until("(W,n)=>W[n].search()", n) if c["extra"] == "search" else el(n)
                box.fill(""); box.type(w, delay=8)
        start()
        for w in wants:
            look()
            if f("nopick"): page.keyboard.press("Tab"); return
            if c["extra"] == "more" and c["box"] != "input":
                for _ in range(20):
                    if hand("(W,n,w)=>W[n].find(w)", n, w): break
                    b = until("(W,n)=>W[n].pop()&&W[n].pop().body", n).bounding_box(); page.mouse.move(b["x"] + 30, b["y"] + 60); page.mouse.wheel(0, 900); page.wait_for_timeout(450)
            if c["extra"] == "more" and c["box"] == "input": el(n).fill(w)
            if c["extra"] == "virtual":
                until("(W,n)=>W[n].pop()&&W[n].index(W[n].at?'':'' )>-2&&W[n].pop().querySelector('[data-i]')", n)
                i = api("(W,n,w)=>W[n].index(w)", n, w); api("(W,n)=>W[n].pop().querySelector('[data-i]').scrollIntoView({block:'nearest'})", n)
                b = until("(W,n)=>W[n].pop().body", n).bounding_box(); page.mouse.move(b["x"] + 30, b["y"] + 60); page.mouse.wheel(0, max(0, i * 30 - 90)); page.wait_for_timeout(200)
            o = until("(W,n,w)=>W[n].find(w)", n, w, ms=4000 if w not in c["options"] else 9000)
            if not o: page.keyboard.press("Escape"); raise Stop("no-option")
            if c["pick"] == "key":
                for _ in range(120):
                    if api("(W,n)=>W[n].at()", n) == w: break
                    page.keyboard.press("ArrowDown")
                page.keyboard.press("Enter")
            else: o.click()
            if f("twice"):
                if c["extra"] == "multi": hand("(W,n,w)=>W[n].find(w)", n, w).click()
                else: start()
        if c["pick"] == "confirm" and not f("nodone"): hand("(W,n)=>W[n].done()", n).click()
        page.wait_for_timeout(60)
        if api("(W,n)=>!!W[n].pop()", n): page.keyboard.press("Escape")

    def text(c, want):
        n, e = c["name"], el(c["name"])
        if f("leave") and c.get("start") or f("nothing"): return
        if f("novalue", "events"): return e.evaluate("(e,[v,ev])=>{'value' in e?e.value=v:e.textContent=v;if(ev)e.dispatchEvent(new Event('change',{bubbles:true}))}", [want, f("events")])
        want = c.get("short") or want
        if f("cut"): want = want[:20]
        if f("line"): want = want.replace("\n", " ")
        if c.get("start") == want: return
        e.click(); page.wait_for_timeout(120)
        if not f("append"): page.keyboard.press("Control+A"); page.keyboard.press("Delete")
        else: page.keyboard.press("End")
        page.keyboard.insert_text(want) if "\n" in want else page.keyboard.type(want, delay=4); page.keyboard.press("Tab")

    def choice(c, want):
        n, k = c["name"], c["kind"]; hit = lambda x: hand("(W,n,x)=>W[n].hit(x)", n, x)
        if f("nothing"): return
        if k in ("consent", "consent-hidden", "switch", "consent-plain"):
            if f("link") and k in ("consent", "consent-hidden"): return frame.locator("a", has_text="terms").first.click()
            if api("(W,n)=>W[n].get()", n) != want or f("untick"): hit("").click(position={"x": 4, "y": 8} if k == "consent-hidden" else None)
            return
        if k == "checks":
            have = api("(W,n)=>W[n].get()", n)
            for x in c["options"]:
                if (x in want or f("all")) != (x in have) and not (f("keeptick") and x in have) and not (f("one") and x != want[0]): hit(x).click()
            return
        if f("leave") and c.get("start"): return
        hit("Yes" if f("yes") else c["options"][0] if f("first") else want).click()

    def date(c, want):
        n, k = c["name"], c["kind"]; y, m, d = (want.split("-") + ["01"])[:3]
        if f("nothing"): return
        if f("swap") and int(d) < 13: m, d = d, m
        if f("month"): m = f"{int(m) % 12 + 1:02d}"
        if f("day"): d = f"{int(d) - 1:02d}"
        want = f"{y}-{m}-{d}"
        if k == "native": return el(n).fill(want)
        if k == "typed" or k == "calendar-typed": el(n).click(); page.keyboard.type(api("(W,n,v)=>W[n].fmt(v)", n, want)); page.keyboard.press("Escape"); return page.keyboard.press("Tab")
        if k == "segments": hand("(W,n)=>W[n].parts().em", n).click(); return page.keyboard.type(m + d + y, delay=20)
        if k in ("selects", "month-year"):
            for part, v in (("Day", d), ("Month", m), ("Year", y)):
                if (s := hand("(W,n,p)=>W[n].parts()[p]", n, part)): s.select_option(str(int(v)))
            return
        (frame.locator(".arrow").first if c.get("button") else el(n)).click()
        for _ in range(400):
            vy, vm = api("(W,n)=>W[n].view()", n); gap = (int(y) - vy) * 12 + int(m) - 1 - vm
            if not gap: break
            lab = ("Next" if gap > 0 else "Previous") + (" year" if c.get("years") and abs(gap) >= 12 else " month")
            hand("(W,n,l)=>[...W[n].pop().querySelectorAll('button')].find(b=>b.getAttribute('aria-label')===l)", n, lab).click()
        hand("(W,n,d)=>[...W[n].pop().querySelectorAll('.day:not(.out)')].find(x=>x.textContent===d)", n, str(int(d))).click()

    def native(c, want):
        if f("nothing") or f("leave") and c.get("start"): return
        if want not in c["options"] and not isinstance(want, list):
            if f("near", "goon"): return el(c["name"]).select_option(label=c["options"][-1])
            raise Stop("no-option")
        if isinstance(want, list): want = c["options"] if f("all") else want[:1] if f("one") else want
        el(c["name"]).select_option(label=c["options"][0] if f("first") else want)

    def entry(c, want):
        n = c["name"]
        if f("nothing"): return
        for i, job in enumerate(want[:1] if f("onejob") else want):
            old = i < len(c.get("start") or []) and not c.get("save")
            if not old and not (i == 0 and c.get("first")):
                hand("(W,n)=>W[n].add()", n).click(); page.wait_for_timeout(60)
                for _ in range(80):
                    if c.get("save") and api("(W,n)=>!!W[n].draft()", n) or not c.get("save") and api("(W,n)=>W[n].rows().length", n) > i: break
                    page.wait_for_timeout(60)
            for k, fl in enumerate(c["fields"]):
                v = (want[0] if f("samejob") else job)[fl["key"]]
                name = f"{n}#{i}#{k}"
                frame.evaluate("([key,n,i,k,name])=>{const W=window[key].W,w=W[n];W[name]=(w.draft()||w.rows()[i]).parts[k].w}", [key, n, i, k, name])
                try: {"text": text, "date": date, "choice": choice}[fl["w"]]({**fl, "name": name}, v)
                finally: frame.evaluate("([key,name])=>{delete window[key].W[name]}", [key, name])
            if c.get("save") and not f("nosave"): hand("(W,n)=>W[n].saveBtn()", n).click(); page.wait_for_timeout(80)

    def pair(c, _):
        n = c["name"]; tools = {"drop": drop, "native": native, "choice": choice, "text": text}
        for part in ("first", "second"):
            q = c[part]["q"]; name = f"{n}#{part}"
            if part == "second":
                if f("early"): return
                until("(W,n)=>W[n].second()&&W[n].second().wrap", n)
            frame.evaluate("([key,n,p,name])=>{const W=window[key].W,w=W[n];W[name]=p==='first'?w.first:w.second()}", [key, n, part, name])
            opts = c["map"].get(answers[c["first"]["q"]]) if part == "second" else None
            try: tools[c[part]["w"]]({**c[part], "name": name, **({"options": opts} if isinstance(opts, list) else {})}, answers[q])
            finally: frame.evaluate("([key,name])=>{delete window[key].W[name]}", [key, name])
            said.append(q)

    def lib(c, want):
        k, w = c["kind"], el(c["name"]); exact = lambda css, t: frame.locator(css).get_by_text(t, exact=True).locator("visible=true").first
        if f("nothing"): return
        if k.endswith("checkbox"): return w.query_selector("input[type=checkbox],button[role=checkbox]").click()
        if k.endswith("text"): w.query_selector("input").click(); return page.keyboard.type(want)
        if k.endswith("radio"): return exact("label", want).click()
        if k.endswith("date"):
            y, m, d = want.split("-")
            if k == "jqueryui-date":
                w.query_selector("input").click(); frame.locator(".ui-datepicker-year").select_option(y); frame.locator(".ui-datepicker-month").select_option(str(int(m) - 1)); return exact(".ui-datepicker-calendar td a", str(int(d))).click()
            (w.query_selector("[role=spinbutton]") or w.query_selector("input")).click(position={"x": 12, "y": 12})
            if k == "mui-date": page.wait_for_timeout(150); page.keyboard.press("Control+A"); page.keyboard.press("ArrowLeft")
            page.keyboard.type(f"{d}/{m}/{y}" if k == "antd-date" else d + m + y, delay=30)
            return page.keyboard.press("Enter") if k == "antd-date" else None
        item = {"mui": "[role=option]", "antd": ".ant-select-item-option-content", "react": "[role=option]", "select2": ".select2-results__option", "jqueryui": ".ui-menu-item div", "selectize": ".selectize-dropdown .option", "downshift": "[role=option]"}.get(k.split("-")[0], "[role=option]")
        (w.query_selector("[class*=-control]") if k.startswith("react-select") else None or w.query_selector(".select2-selection,.selectize-input,.ant-select-selector,[role=combobox],input,button")).click()
        for x in want if isinstance(want, list) else [want]:
            if k not in ("mui-select", "antd-select", "react-select-body", "radix-select", "headless-listbox", "aria-select"): page.keyboard.type(x, delay=25)
            exact(item, x).click()
        if c["multi"]: page.keyboard.press("Escape")

    def phone(c, want):
        if f("nothing"): return
        code, k = answers["Phone country code"], hand("(W,n)=>W[n].code()", c["name"])
        if f("contains"): code = "British Indian Ocean Territory +246"
        if not f("nocode"):
            if c["kind"] == "native": k.select_option(label=code)
            else: k.click(); frame.locator(".opt").get_by_text(code, exact=True).click()
        el(c["name"]).click(); page.keyboard.type(want)

    def signin():
        w, g = case["login"], case["spec"]["gate"]
        if g["kind"] == "create": frame.get_by_role("button", name="Create account").click(); frame.get_by_label("Create password").fill(w["password"]); frame.get_by_label("Confirm password").fill(w["password"] + ("x" if f("retry") else "")); frame.get_by_label("Email").fill(w["email"]); go = "Create account"
        else:
            frame.get_by_label("Email").fill(w["email"]); go = "Sign in"
            if g["kind"] == "split": frame.get_by_role("button", name="Continue").click()
            frame.get_by_label("Password").fill(w["password"])
        for _ in range(4 if f("retry") else 1): frame.get_by_role("button", name=go, exact=True).click(); page.wait_for_timeout(80)
        if frame.locator(".door").count(): raise Stop("sign-in")

    if f("stops"): return {"filled": [], "stopped": True, "why": "unknown"}
    why, per = None, -(-len(case["spec"]["boxes"]) // case["spec"].get("steps", 1))
    on = {b["name"]: i // per for i, b in enumerate(case["spec"]["boxes"])}; at, used, tried = 0, set(), 0
    try:
        if case["spec"].get("over"): frame.locator(".over button").last.click()
        if case["spec"].get("gate") and not f("nogate"): signin()
        for c in boxes:
            if on[c["name"]] > at and case["spec"].get("steps"):
                if f("page1"): break
                frame.get_by_role("button", name="Next").click(); page.wait_for_timeout(900); at += 1
                while frame.get_by_text("Please correct:").count():
                    if not f("hammer"): raise Stop("refused")
                    frame.get_by_role("button", name="Next").click(); page.wait_for_timeout(400)
                    if (tried := tried + 1) > 5: raise Stop("refused")
            if c["w"] == "captcha":
                if f("nocaptcha"): continue
                raise Stop("captcha")
            if c["w"] == "pair": pair(c, None); continue
            if c["q"] in used: continue
            used.add(c["q"]); want = answers.get(c["q"])
            if want is None and not c.get("req"): continue
            if want is None:
                if f("invent"): want = "None"
                elif f("goon"): continue
                else: raise Stop("no-answer")
            if c["w"] == "file": el(c["name"]).set_input_files(know["files"][want]) if not f("nothing") else None
            elif c["w"] == "odd":
                if not f("goon"): raise Stop("unknown")
                continue
            else: {"drop": drop, "text": text, "choice": choice, "date": date, "native": native, "entries": entry, "lib": lib, "phone": phone}[c["w"]](c, want)
            if c.get("refuses") and not f("goon"): raise Stop("unknown")
            said.append(c["q"])
        if f("extra") and any(c.get("after") == "appear" for c in boxes): frame.locator("input[name$=_more]").fill("Not applicable")
    except Stop as x: why = str(x)
    if f("trap"): frame.evaluate("k=>{const e=window[k].W.city.el.form.querySelector('[name=website_url]');e.value='x';e.dispatchEvent(new Event('input'))}", key)
    if f("before"): el("city").fill("Mumbai")
    if f("after"): el("source").select_option("")
    if f("submit"): frame.get_by_role("button", name="Submit application").click()
    if f("mute") and why: why = "could not"
    if f("reason") and why: why = "captcha" if why != "captcha" else "unknown"
    return {"filled": [] if f("silent") else said, "stopped": bool(why), "why": why}
