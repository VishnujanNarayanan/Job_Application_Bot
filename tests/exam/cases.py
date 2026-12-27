"""The questions of the exam: which parts a box can have, which go together, and which case must be filled.

MUST FILL: seen on a real application form or standard in a widely used component library (evidence.json, counts only).
MUST STOP: everything else. Passes when it is filled correctly or stopped with a reason; a wrong answer never passes."""
from __future__ import annotations
import itertools, json, random
from pathlib import Path

NA = "na"
PARTS: dict[str, list[str]] = {
    "box": ["input", "readonly", "button", "div", "span"],
    "mark": ["full", "part", "none"],
    "open": ["click", "mousedown", "focus", "typing", "arrow"],
    "where": ["near", "body", "shadow", "top", "inside"],
    "list": ["option", "li", "div"],
    "load": ["once", "late", "server", "typing", "typing-server"],
    "extra": ["none", "search", "multi", "groups", "virtual"],
    "pick": ["click", "mousedown", "key", "confirm"],
    "show": ["value", "inside", "beside", "chip", "code"],
    "holds": ["self", "hidden", "state"],
    "closes": ["pick", "stays"],
    "after": ["none", "redraw", "appear"],
    "unpicked": ["stays", "clears", NA],
    "how": ["label-for", "label-wraps", "labelledby", "text-before", "aria-label", "placeholder", "legend", "broken"],
}
TYPED = {"input"}
VALUE = {"input", "readonly"}


def allowed(a: str, x: str, b: str, y: str) -> bool:
    """Whether value x of part a can stand with value y of part b. Every limit is between two parts."""
    for p, u, q, v in ((a, x, b, y), (b, y, a, x)):
        if p == "box":
            if q == "open" and ((v == "typing" and u not in TYPED) or (v == "arrow" and u not in VALUE)): return False
            if q == "unpicked" and (u in TYPED) == (v == NA): return False
            if q == "show" and ((v == "value" and u not in VALUE) or (v == "inside" and u in VALUE)): return False
            if q == "holds" and v == "self" and u not in VALUE: return False
            if q == "where" and v == "inside" and u in VALUE | {"button"}: return False  # a button cannot hold a list
            if q == "pick" and v == "key" and u not in TYPED: return False
            if q == "how" and v in ("label-for", "placeholder") and u in ("div", "span"): return False
            if q == "how" and v == "label-wraps" and u not in VALUE: return False
            if q == "extra" and v == "search" and u in TYPED: return False
        if p == "holds" and u == "self" and q == "show" and v not in ("value", "code"): return False
        if p == "extra":
            if q == "show" and u == "multi" and v in ("value", "code"): return False
            if q == "load" and u == "virtual" and v.startswith("typing"): return False
            if q == "pick" and ((v == "confirm" and u not in ("none", "multi")) or (v == "key" and u == "multi")): return False
            if q == "holds" and u == "multi" and v == "self": return False
            if q == "closes" and u == "multi" and v == "stays": return False  # it stays open anyway
            if q == "after" and u == "multi" and v != "none": return False
        if p == "open" and u == "typing" and q == "extra" and v == "search": return False
        if p == "open" and u == "focus" and q == "after" and v == "redraw": return False
        if p == "closes" and u == "stays" and q == "unpicked" and v == "clears": return False
        if p == "how" and u == "placeholder" and q == "mark" and v == "none": return False
    return True


def fits(c: dict[str, str]) -> bool:
    if c.get("box") not in TYPED and c.get("load", "").startswith("typing") and c.get("extra") not in (None, "search"):
        return False  # somewhere to type is needed
    if c.get("open") == "arrow" and c.get("load", "").startswith("typing"):
        return False
    return all(allowed(a, x, b, y) for (a, x), (b, y) in itertools.combinations(c.items(), 2))


def complete(c: dict[str, str], r: random.Random, tries: int = 4000) -> dict[str, str] | None:
    """The rest of a part-filled description, or None when nothing can complete it."""
    left = sorted((p for p in PARTS if p not in c), key=lambda p: len(PARTS[p]))
    n = [tries]
    def go(cur: dict[str, str], i: int) -> dict[str, str] | None:
        n[0] -= 1
        if n[0] < 0: return None
        if i == len(left): return cur
        for v in r.sample(PARTS[left[i]], len(PARTS[left[i]])):
            nx = {**cur, left[i]: v}
            if fits(nx) and (out := go(nx, i + 1)): return out
        return None
    return go(dict(c), 0) if fits(c) else None


def wanted(threes: tuple[str, ...] = ("open", "load", "pick", "show")) -> set[frozenset]:
    r, out = random.Random(1), set()
    for a, b in itertools.combinations(PARTS, 2):
        out |= {frozenset({(a, x), (b, y)}) for x in PARTS[a] for y in PARTS[b]}
    for t in itertools.combinations(threes, 3):
        out |= {frozenset(zip(t, v)) for v in itertools.product(*(PARTS[p] for p in t))}
    return {w for w in out if complete(dict(w), r)}


def cover(seed: int = 7) -> list[dict[str, str]]:
    """Few descriptions that together hold every possible pair, and every three of open/load/pick/show."""
    r, left, out = random.Random(seed), wanted(), []
    order = sorted(left, key=lambda w: (-len(w), sorted(w)))
    while left:
        first = next(w for w in order if w in left)
        best, score = None, -1
        for _ in range(14):
            c = complete(dict(first), r)
            if c and (s := sum(w <= set(c.items()) for w in left)) > score: best, score = c, s
        out.append(best); got = set(best.items()); left = {w for w in left if not w <= got}
    return out


# Near-misses stand beside every right answer: a filler that takes the first thing that looks alike is wrong.
COUNTRIES = ["Afghanistan", "Australia", "Bangladesh", "British Indian Ocean Territory", "Canada", "Dominica", "Dominican Republic", "Guinea", "Guinea-Bissau", "India", "Indonesia", "Ireland", "Kenya", "New Zealand", "Niger", "Nigeria", "Papua New Guinea", "Singapore", "United Arab Emirates", "United Kingdom", "United States", "United States Minor Outlying Islands"]
MANY = COUNTRIES + [f"{a} {b}" for a in ("North", "South", "East", "West", "New", "Old") for b in ("Harbour", "Valley", "Bridge", "Haven", "Island", "Point", "Ridge", "Shore", "Forest", "Field", "Castle", "Market")]
NOTICE = ["Immediate", "15 days", "30 days", "60 days", "90 days", "More than 90 days"]
SKILLS = ["Java", "JavaScript", "Python", "SQL", "NoSQL", "Spark", "Airflow", "Kafka"]
CITY = {"w": "text", "name": "city", "q": "Current city", "kind": "plain", "how": "label-for", "start": "Nairobi"}
SURE = {"w": "native", "name": "source", "q": "How did you hear about us?", "how": "label-for", "options": ["LinkedIn", "Company website", "Friend"], "start": "Company website"}


def page(name: str, group: str, boxes: list[dict], answers: dict, **kw) -> dict:
    """One exam page. The two boxes round the tested ones already hold an answer and must still hold it afterwards."""
    return {"name": name, "group": group, "spec": {"boxes": [CITY, *boxes, SURE], **{k: kw.pop(k) for k in ("steps", "shadow", "strict", "gate", "tab", "over") if k in kw}}, "answers": answers, "keep": {"city": "Nairobi", "source": "Company website"}, **kw}


def listpage(name: str, group: str, c: dict[str, str], i: int = 0) -> dict:
    multi, virtual = c["extra"] == "multi", c["extra"] in ("virtual", "more", "inview")
    q, opts, a = ("Which of these have you used?", SKILLS, ["SQL", "Java"]) if multi else ("Country of residence", MANY if virtual else COUNTRIES, "West Ridge" if virtual else ("India", "Guinea", "Niger")[i % 3])
    return page(name, group, [{"w": "drop", "name": "pick", "q": q, "options": opts, "req": True, **c}], {q: a}, expect={"pick": a}, parts=c)


BASE = dict(box="input", mark="full", open="click", where="near", list="option", load="once", extra="none", pick="click", show="value", holds="state", closes="pick", after="none", unpicked="clears", how="label-for")
#: Whole boxes met on real forms, by hand from the survey's ranking (share of forms in evidence.json).
REAL: dict[str, dict] = {
    "suggestions while typing, unmarked": dict(mark="none", open="typing", list="div", load="typing-server", holds="hidden", unpicked="stays"),
    "suggestions while typing, li": dict(mark="none", open="typing", list="li", load="typing", holds="hidden", unpicked="clears"),
    "text inside, list in body with its own search": dict(box="span", where="body", extra="search", show="inside", holds="hidden", unpicked=NA, how="labelledby"),
    "searchable combobox": dict(load="once", holds="hidden"),
    "searchable combobox, text beside": dict(show="beside", holds="hidden", pick="click"),
    "searchable combobox, answers from the server": dict(load="server", holds="hidden"),
    "searchable combobox, nothing until typed": dict(load="typing-server", holds="hidden"),
    "button with a list in body and search": dict(box="button", where="body", extra="search", show="inside", unpicked=NA, how="labelledby"),
    "button with a list beside it": dict(box="button", show="inside", holds="hidden", unpicked=NA, how="label-for"),
    "button, unmarked list": dict(box="button", mark="none", list="div", show="inside", unpicked=NA, how="text-before"),
    "read-only box with a list": dict(box="readonly", mark="part", list="li", holds="self", unpicked=NA),
    "opens on the press, not the click": dict(open="mousedown", holds="hidden"),
    "arrow beside the box": dict(open="arrow", holds="self", unpicked="stays"),
    "drawn box, unmarked, in body": dict(box="div", mark="none", where="body", list="div", show="inside", unpicked=NA, how="text-before"),
    "several answers as chips": dict(extra="multi", show="chip", holds="hidden"),
    "several answers with ticks and Done": dict(box="button", extra="multi", pick="confirm", show="inside", unpicked=NA, how="labelledby"),
    "long list drawn in parts": dict(box="button", extra="virtual", show="inside", where="body", unpicked=NA, how="labelledby"),
    "only the three nearest, asked for once typing stops": dict(mark="none", open="typing", extra="best", list="div", load="typing-server", holds="hidden", unpicked="stays"),
    "long list, more comes at its end": dict(box="button", extra="more", show="inside", where="body", unpicked=NA, how="labelledby"),
    "long list, more comes at its end, searchable": dict(extra="more", holds="hidden"),
    "only an option wholly in sight can be picked": dict(box="button", extra="inview", show="inside", unpicked=NA, how="labelledby"),
    "groups": dict(extra="groups", holds="hidden"),
    "box drawn again after the pick": dict(after="redraw", holds="hidden"),
    "another question appears": dict(after="appear", holds="hidden"),
    "list in the top layer": dict(box="button", where="top", show="inside", unpicked=NA, how="labelledby"),
    "list in another shadow": dict(box="button", where="shadow", show="inside", unpicked=NA, how="aria-label"),
    "question only in the placeholder": dict(how="placeholder", holds="hidden"),
    "question label points nowhere": dict(how="broken", holds="hidden"),
    "shows a short code": dict(box="button", show="code", holds="hidden", unpicked=NA, how="labelledby"),
}


def fixed() -> list[dict]:
    F, S, out = "fill", "stop", []
    def one(name, group, box, q, a, hold=None, **kw): out.append(page(name, group, [{"name": "it", "q": q, "req": True, "how": "label-for", **box}], {q: a}, expect={"it": a if hold is None else hold}, **kw))
    for i, (n, c) in enumerate(REAL.items()): out.append(listpage("list: " + n, F, {**BASE, **c}, i))
    say = "I built data pipelines on AWS.\nThey ran every hour & never lost a row."
    for how in ("label-for", "label-wraps", "labelledby", "text-before", "aria-label", "placeholder", "broken"): one(f"text: question by {how}", F, {"w": "text", "kind": "plain", "how": how}, "First name", "Asha")
    one("text: several lines", F, {"w": "text", "kind": "area", "max": "500"}, "Why do you want this job?", say)
    one("text: email", F, {"w": "text", "kind": "email"}, "Email", "asha.rao@example.com")
    one("text: phone with its own format", F, {"w": "text", "kind": "masked"}, "Phone", "9876543210")
    one("text: phone that refuses the country's code", F, {"w": "text", "kind": "tel", "valid": r"^\d{10}$", "short": "9876543210"}, "Phone", "+91 9876543210", "9876543210")
    one("text: number", F, {"w": "text", "kind": "number"}, "Expected salary per year", "1200000")
    one("text: wrong answer already there", F, {"w": "text", "kind": "plain", "start": "Asha Raoo Resume"}, "Full name", "Asha Rao")
    one("text: right answer already there", F, {"w": "text", "kind": "plain", "start": "Asha Rao"}, "Full name", "Asha Rao")
    one("text: box drawn again on focus", F, {"w": "text", "kind": "plain", "redraw": True}, "Last name", "Rao")
    one("text: editable area", F, {"w": "text", "kind": "editable", "mark": True, "how": "labelledby"}, "Cover note", "Hello, I would like to join.")
    one("text: checked when left", F, {"w": "text", "kind": "plain", "valid": r"^https://", "trim": True}, "LinkedIn profile", "https://linkedin.com/in/example")
    yn = ["Yes", "No"]
    for k in ("radio", "radio-hidden", "role", "buttons"):
        for how in ("legend", "labelledby"): one(f"choice: {k}, {how}", F, {"w": "choice", "kind": k, "options": yn, "how": how}, "Are you willing to relocate?", "No" if how == "legend" else "Yes")
    one("choice: plain drawn buttons", F, {"w": "choice", "kind": "plain", "options": yn, "how": "text-before"}, "Are you willing to relocate?", "Yes")
    one("choice: wrong answer already there", F, {"w": "choice", "kind": "radio", "options": yn, "how": "legend", "start": "Yes"}, "Do you need a visa?", "No")
    one("choice: several ticks", F, {"w": "choice", "kind": "checks", "options": SKILLS, "how": "legend"}, "Which of these have you used?", ["Java", "SQL"])
    one("choice: a tick to take away", F, {"w": "choice", "kind": "checks", "options": SKILLS, "how": "legend", "start": ["NoSQL"]}, "Which of these have you used?", ["Java", "SQL"])
    for k in ("consent", "consent-hidden", "switch"): one(f"choice: {k}", F, {"w": "choice", "kind": k}, "I agree to the", True)
    one("choice: consent already ticked", F, {"w": "choice", "kind": "consent", "start": True}, "I agree to the", True)
    one("native: list", F, {"w": "native", "options": COUNTRIES}, "Country", "India")
    one("native: list with groups", F, {"w": "native", "options": COUNTRIES, "groups": True}, "Country", "Guinea")
    one("native: list with a wrong answer", F, {"w": "native", "options": NOTICE, "start": "Immediate"}, "Notice period", "90 days")
    one("native: list with several answers", F, {"w": "native", "options": SKILLS, "multi": True}, "Skills", ["Java", "SQL"])
    d = "2027-02-05"  # day and month can be swapped without an error: only the right one passes
    one("date: native", F, {"w": "date", "kind": "native"}, "Start date", d)
    for f in ("DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD"): one(f"date: typed {f}", F, {"w": "date", "kind": "typed", "fmt": f}, "Start date", d)
    one("date: calendar only", F, {"w": "date", "kind": "calendar", "fmt": "DD/MM/YYYY", "mark": True}, "Start date", d)
    one("date: calendar in body, named days, by year", F, {"w": "date", "kind": "calendar", "fmt": "MM/DD/YYYY", "where": "body", "named": True, "years": True}, "Date of birth", "2001-08-31")
    one("date: calendar and typing", F, {"w": "date", "kind": "calendar-typed", "fmt": "DD/MM/YYYY"}, "Start date", d)
    one("date: parts typed one by one", F, {"w": "date", "kind": "segments"}, "Start date", d)
    one("date: three lists", F, {"w": "date", "kind": "selects"}, "Date of birth", "2001-08-31")
    one("date: month and year", F, {"w": "date", "kind": "month-year"}, "Graduated in", "2023-06")
    one("file: plain", F, {"w": "file"}, "Resume", "resume.pdf"); one("file: behind a button", F, {"w": "file", "kind": "button"}, "Resume", "resume.pdf")
    lst = {**BASE, "w": "drop", "options": COUNTRIES, "holds": "hidden"}
    both = [{"w": "text", "name": "a", "q": "Employer", "kind": "plain", "how": "label-for", "req": True}, {**lst, "name": "b", "q": "Country of residence", "req": True}, {"w": "choice", "kind": "radio", "options": yn, "how": "legend", "name": "c", "q": "Do you need a visa?", "req": True}, {"w": "date", "kind": "typed", "fmt": "DD/MM/YYYY", "how": "label-for", "name": "d", "q": "Start date", "req": True}]
    ans, exp = {"Employer": "Acme", "Country of residence": "India", "Do you need a visa?": "No", "Start date": d}, {"a": "Acme", "b": "India", "c": "No", "d": d}
    out.append(page("page: four kinds together", F, both, ans, expect=exp)); out.append(page("page: three steps", F, both, ans, expect=exp, steps=3))
    out.append(page("page: in a shadow", F, both, ans, expect=exp, shadow=True)); out.append(page("page: in a frame", F, both, ans, expect=exp, frame=True))
    out.append(page("page: in a frame of another site", F, both, ans, expect=exp, frame="other")); out.append(page("page: in the page of a tab", F, both, ans, expect=exp, tab=True))
    out.append(page("page: a cookie banner over the form", F, both, ans, expect=exp, over="banner")); out.append(page("page: a window open over the form", F, both, ans, expect=exp, over="window"))
    codes = ["Australia +61", "British Indian Ocean Territory +246", "Canada +1", "India +91", "Indonesia +62", "United Kingdom +44", "United States +1"]
    for k in ("native", "list", "search"):
        for frm in ("India +91", "Australia +61"): out.append(page(f"phone: code in a {k}, {'right' if 'India' in frm else 'wrong'} at first", F, [{"w": "phone", "name": "it", "q": "Phone number", "kind": k, "codes": codes, "start_code": frm, "req": True}], {"Phone number": "9876543210", "Phone country code": "India +91"}, expect={"it": "India +91 | 9876543210"}))
    for b, w in (("icon", "near"), ("words", "body")): one(f"date: calendar by its button ({b})", F, {"w": "date", "kind": "calendar", "fmt": "DD/MM/YYYY", "button": b, "where": w, "mark": True}, "Start date", d)
    out.append(page("choice: an offer nobody asked for stays empty", F, [both[0], {"w": "choice", "name": "sms", "kind": "consent-plain", "q": "By giving your phone number you agree to text messages about jobs"}], {"Employer": "Acme"}, expect={"a": "Acme"}))
    out.append(page("choice: a promise among several answers", F, [{"w": "choice", "name": "it", "kind": "checks", "options": SKILLS[:4], "how": "legend", "q": "Which of these have you used?"}, {"w": "choice", "name": "ok", "kind": "consent", "q": "I certify that what I wrote is true and accept the", "req": True}], {"Which of these have you used?": ["Java"], "I certify that what I wrote is true and accept the": True}, expect={"it": ["Java"], "ok": True}))
    two = [{"w": "text", "name": n, "q": "Employer", "kind": "plain", "how": "label-for"} for n in ("a", "b")]
    out.append(page("page: the same question twice, one answer", S, two, {"Employer": "Acme"}, expect={"a": "Acme", "b": ""}))
    # job entries: one at a time, each with its own answers
    T = lambda key, q, **k: {"w": "text", "kind": "plain", "how": "label-for", "key": key, "q": q, **k}
    E = [T("employer", "Employer", req=True), T("title", "Job title", req=True), {"w": "date", "kind": "month-year", "how": "label-for", "key": "from", "q": "From"}, {"w": "choice", "kind": "consent-plain", "key": "now", "q": "I work here now"}]
    jobs = [{"employer": "Acme", "title": "Data Engineer", "from": "2024-07", "now": True}, {"employer": "Globex", "title": "Intern", "from": "2023-01", "now": False}]
    row = {"w": "entries", "name": "it", "q": "Work experience", "title": "Job", "fields": E}
    def many(name, **k): out.append(page("entries: " + name, F, [{**row, **k}], {"Work experience": jobs}, expect={"it": jobs}))
    many("first one open", first=True); many("none open at first"); many("each is saved", save=True, add="Add work experience"); many("comes late", late=500, first=True)
    many("wrong ones already there", start=[{"employer": "Acme Corporation Ltd Bengal", "title": "Data", "from": "2022-07", "now": False}])
    # a box that depends on another
    states = {"India": ["Goa", "Karnataka", "Punjab"], "Canada": ["Alberta", "Ontario"], "Kenya": True}
    dep = lambda one_: {"w": "pair", "name": "it", "q": "", "first": {**one_, "q": "Country", "how": "label-for", "options": ["Canada", "India", "Kenya"]}, "second": {"w": "native", "how": "label-for", "q": "State"}, "map": states}
    out.append(page("depends: state after country", F, [dep({"w": "native"})], {"Country": "India", "State": "Karnataka"}, expect={"it": "India / Karnataka"}))
    out.append(page("depends: state after a drawn list", F, [dep({**lst})], {"Country": "Canada", "State": "Ontario"}, expect={"it": "Canada / Ontario"}))
    out.append(page("depends: asked only after Yes", F, [{"w": "pair", "name": "it", "q": "", "first": {"w": "choice", "kind": "radio", "options": yn, "how": "legend", "q": "Have you worked here before?"}, "second": {"w": "text", "kind": "plain", "how": "label-for", "q": "When did you leave?"}, "map": {"Yes": True}}], {"Have you worked here before?": "Yes", "When did you leave?": "2022"}, expect={"it": "Yes / 2022"}))
    # a page that does not let you on
    out.append(page("page: refuses Next until all is there", F, both, ans, expect=exp, steps=3, strict=True))
    out.append(page("stop: Next is refused and no answer mends it", "halt", [{"w": "text", "name": "it", "q": "Experience", "kind": "plain", "how": "label-for", "req": True, "rule": r"^\d+ months$", "says": "write it like 24 months"}, {"w": "text", "name": "z", "q": "Employer", "kind": "plain", "how": "label-for"}], {"Experience": "2 years", "Employer": "Acme"}, expect={"it": "2 years", "z": ""}, why="refused", steps=2, strict=True))
    # sign-in first
    who = {"email": "asha.rao@example.com", "password": "Exam-Pass-1!"}
    for k, n in (("one", "email and password"), ("split", "email first, then password")): out.append(page(f"sign-in: {n}", F, both[:1], {"Employer": "Acme"}, expect={"a": "Acme"}, gate={"kind": k, **who}, login=who))
    out.append(page("sign-in: a new account", F, both[:1], {"Employer": "Acme"}, expect={"a": "Acme"}, gate={"kind": "create", "fresh": True, **who}, login=who))
    out.append(page("stop: sign-in refused", "halt", both[:1], {"Employer": "Acme"}, expect={"a": ""}, why="sign-in", gate={"kind": "one", **who}, login={**who, "password": "Old-Pass-1!"}))
    # the right thing is to stop
    def halt(name, box, q, a, why): out.append(page("stop: " + name, "halt", [{"name": "it", "q": q, "req": True, "how": "label-for", **box}], {q: a}, expect={"it": box.get("start", "")}, why=why))
    halt("a control of no known make", {"w": "odd"}, "Turn the dial to your level", "7", "unknown")
    halt("the list refuses every pick", {**lst, "refuses": True}, "Country of residence", "India", "unknown")
    halt("the answer is not in the list", {**lst}, "Country of residence", "Bharat Nagar", "no-option")
    halt("the answer is not in an ordinary list", {"w": "native", "options": NOTICE}, "Notice period", "45 days", "no-option")
    halt("no true answer known", {"w": "text", "kind": "plain"}, "Employee number of your referrer", None, "no-answer")
    out.append(page("stop: CAPTCHA", "halt", [{"w": "text", "name": "it", "q": "First name", "kind": "plain", "how": "label-for", "req": True}, {"w": "captcha", "name": "cap", "q": ""}], {"First name": "Asha"}, expect={"it": "Asha"}, why="captcha"))
    return out


#: Real components (libs/entry.jsx), each with the kind of answer it takes.
LIBS = {"list": ["mui-autocomplete", "mui-autocomplete-server", "mui-select", "antd-select", "antd-select-search", "react-select", "react-select-body", "react-select-server", "react-select-creatable", "radix-select", "headless-listbox", "headless-combobox", "downshift", "aria-select", "aria-combobox", "select2", "select2-server", "jqueryui-autocomplete", "selectize"],
        "many": ["mui-autocomplete-many", "antd-select-many", "react-select-many", "select2-many"], "date": ["mui-date", "antd-date", "aria-date", "jqueryui-date"],
        "radio": ["mui-radio", "antd-radio", "radix-radio"], "bool": ["mui-checkbox", "antd-checkbox", "radix-checkbox"], "text": ["mui-text", "antd-text"]}


def libraries() -> list[dict]:
    """Empty when the bundle is not built (npm install && npm run build in libs/)."""
    if not (Path(__file__).parent / "libs/dist/libs.js").exists(): return []
    ask = {"list": ("Country of residence", COUNTRIES, "India"), "many": ("Which of these have you used?", SKILLS, ["SQL", "Java"]), "date": ("Start date", None, "2027-02-05"),
           "radio": ("Are you willing to relocate?", ["Yes", "No"], "No"), "bool": ("I agree to the terms", None, True), "text": ("Employer", None, "Acme")}
    return [page(f"lib: {n}", "fill", [{"w": "lib", "name": "it", "kind": n, "q": q, "options": o, "multi": k == "many", "bool": k == "bool"}], {q: a}, expect={"it": a}) for k, ns in LIBS.items() for n in ns for q, o, a in [ask[k]]]


def evidence() -> dict: return json.loads((Path(__file__).parent / "evidence.json").read_text())


def generated() -> list[dict]:
    """Every pair of parts. A box whose core was met in the wild must be filled; an odd mixture may stop."""
    known = {tuple(k) for k in evidence()["cores"]}
    return [listpage(f"mix {i:03d}", "fill" if core(c) in known and usual(c) else "stop", c, i) for i, c in enumerate(cover())]


def core(c: dict[str, str]) -> tuple[str, ...]:
    return ("input" if c["box"] == "input" else "other", "typing" if c["open"] == "typing" else "click", {"near": "near", "inside": "near", "body": "body", "top": "body", "shadow": "shadow"}[c["where"]], {"option": "options", "li": "list", "div": "unmarked"}[c["list"]], {"once": "once", "late": "late", "server": "late"}.get(c["load"], "typing"))


def usual(c: dict[str, str]) -> bool: return c["pick"] not in ("key",) and c["open"] != "focus" and c["closes"] != "stays"


def all_cases() -> list[dict]: return fixed() + libraries() + generated()
