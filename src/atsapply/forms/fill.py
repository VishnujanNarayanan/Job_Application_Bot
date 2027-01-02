"""A whole form: every box in turn, job entries, sign-in, Next, and the stop before Submit (#444).

``answer(question, type, options, box)`` is the only source of answers; nothing here makes one up. Submit is never
pressed: ``run`` ends on it. Every stop carries a reason: unknown, no-option, no-answer, captcha, refused, sign-in."""
from __future__ import annotations

import hashlib
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from src.documents import wanted

from .act import Hand, No, as_date, choose
from .page import Page, norm

NEXT = re.compile(r"^\W*(next( step| page)?|continue( to .{0,30})?|proceed|save (and|&) (continue|next|proceed)|review( (my |your )?application)?)\W*$", re.I)
SUBMIT = re.compile(r"^\W*(submit|send|finish|complete|apply)( (&|and) (submit|send|finish|apply|close))?( (my|your|this|the|an?|now|online|job|for this (job|position|role|opening)|application|form|details|profile|information|cv|resume))*\W*$|^\W*i'?m done\W*$", re.I)
SAVE = re.compile(r"^\W*(save|done|ok|add|save (and|&) close|save entry|update)\W*$", re.I)
SIGNIN = re.compile(r"^\W*(sign ?in|log ?in|login|submit|continue|next)\W*$", re.I)
CREATE = re.compile(r"^\W*((not (a )?registered( yet)?|new( (here|user|candidate|applicant))?|no account|(do not|don.?t) have an account)( yet)?\W+)?((please )?(create|make|set up|open)( (an|a|a new|my|your|new))?( (user|candidate|applicant))?( account| profile| login| one)?|sign ?up|register( (now|here|today|as .{3,20}))?|join now|new user\??.*|(do not|don.?t) have an account( yet)?)( (now|here|today))?\W*$", re.I)
VERIFY = re.compile(r"(verify|validate) your (e-?mail|account)|(verification|validation) (e-?mail|link|code)|check your (e-?mail|inbox)|confirm your e-?mail|(activation|confirmation) (e-?mail|link)|(sent|emailed) (you )?an? .{0,30}(link|code|e-?mail)", re.I)
AGAIN = re.compile(r"^\W*(re-?send|send (a )?(new|another)|request (a )?new)\b.{0,20}\b(validation|verification|confirmation|activation)\b", re.I)
MAIL_ME = re.compile(r"^\W*(send|e-?mail|get)\b.{0,20}\b(sign|log).?in\b.{0,8}\b(link|code)", re.I)  # a door without a password
LACKS = re.compile(r"complete all (the )?(required|mandatory)|require a valid (input|entry)|(field|this|answer)s? (is|are) (required|mandatory)", re.I)  # a form not finished, no password refused
EXISTS = re.compile(r"already (exists?|in use|registered(?!\s*\?)|taken|have an account(?!\s*\?)|been used)", re.I)
ASKS_CAPTCHA = re.compile(r"\b(perform|complete|solve|verify|invalid|missing|fill)\b.{0,25}\bcaptcha\b|\bcaptcha\b.{0,30}\b(required|failed|invalid|missing)\b", re.I)
WITH_OTHER = re.compile(r"\b(google|linked ?in|facebook|apple|microsoft|github|xing|indeed|seek|twitter|yahoo|naukri)\b", re.I)
#: What names an entry that a page made from the resume, other than a job or a degree: a certificate, a skill, an award.
LEADS = re.compile(r"\W*((certificat\w*|licen[cs]e|award|course|skill|competency|language|publication|project)s?[ /]*)*(name|title|skill|certificat\w*|licen[cs]e|award|language)?\W*", re.I)
MR = re.compile(r"\W*(mr|mrs|ms|miss|mx|dr|prof(essor)?|sir|madam|other)\W*", re.I)
KINDS = {"work": r"experience|employment|work history|career history|jobs?\b", "education": r"education|degree|school|academic|qualification"}
#: A list of one particular kind of work: the ordinary jobs do not belong there ("Government or Regulatory Entity Experience").
NOT_THE_JOBS = re.compile(r"^(?!.*\b(work|professional|employment|career|job)( experiences?| history)?\s*(and|or|&|/|,))"
                          r".*\b(government|regulat\w+|public (office|sector|service)|military|armed forces|volunt\w+|board|leadership|teaching|research|political)\b"
                          r".{0,40}\b(experiences?|employment|work|jobs?)\b", re.I | re.S)


WITH_CV = re.compile(r"^\W*(with|upload|use|using|from|by)( (a|my|your|the))? (resume|r[eé]sum[eé]|cv)( file)?\W*$", re.I)


AGREES = re.compile(r"^\W*(yes,? )?(i )?(have read and )?(accept|agree)( (to |with )?(all|the|these)? ?(terms|conditions|policy|agreement|statement|privacy).{0,30})?( (and|&) continue)?\W*$", re.I)


def role(button: dict) -> str:
    """What a button does, by its words: submit, next, save, create, add, or other. Decided here and nowhere else."""
    t = button["text"] or button["label"]
    if NEXT.match(t):
        return "next"
    if SUBMIT.match(t):
        return "submit"
    if CREATE.match(t):
        return "create"
    if re.match(r"^\W*add\b", t, re.I):
        return "add"
    if SAVE.match(t):
        return "save"
    if SIGNIN.match(t):
        return "sign-in"
    return "submit" if button["submits"] and not t else "other"


#: The most time one box gets to take its answer. Of 838 boxes on real forms 99 in 100 took less than 55 s.
BOX_S = 150
#: The language a page is shown in.
LANGUAGE = re.compile(r"^\W*((select|choose|change)( (your|the|a))? )?((site|page|display|preferred|interface|portal) )?language\W*$", re.I)
#: A notice to agree to, and the button that does.
TO_READ = re.compile(r"\b(read|re-?view|view|open|see|accept|agree)\b.{0,40}\b(privacy|data protection|terms|consent)\b", re.I)
YES_TO = re.compile(r"^\W*(i )?(have read and )?(accept|agree|consent|acknowledge)(\s*(/|and|&)\s*(accept|agree|consent|acknowledge|continue|close))?( (to )?(the )?(terms|all|privacy (policy|notice|statement)))?\W*$", re.I)
#: What a value looks like, and the words of a box it belongs in.
SHAPES = ((re.compile(r"^\W*\+?\d[\d\s().-]{8,16}\d\W*$"), re.compile(r"phone|mobile|\btel|contact|whats ?app|\bnumber\b|\bno\b|fax|\bid\b|aadha|passport|account|\bcode\b", re.I)),
          (re.compile(r"^\S+@\S+\.\w+$"), re.compile(r"mail|user|login|contact|\bid\b|account", re.I)),
          (re.compile(r"^(https?://|www\.)\S+$", re.I), re.compile(r"link|url|site|web|profile|portfolio|github|blog|page|online|social", re.I)))
#: Units a yearly pay in full cannot stand before.
BIG = re.compile(r"\b(lakhs?|lacs?|lpa|crores?|cr|k|thousands?|millions?|mn)\b", re.I)


def kind_of(b: dict) -> str:
    """The word the answer rules know a box by."""
    if b["kind"] == "tick":
        return "checkbox"
    if b["kind"] in ("choice", "checks"):
        return "radio" if b["kind"] == "choice" else "checkbox_group"
    if b.get("calendar"):
        return "date"
    if b["kind"] == "many":
        return "multiselect"
    if b["kind"] == "list":
        return "select" if b["how"] == "native" else "combobox"
    if b["kind"] in ("file", "date"):
        return b["kind"]
    return "textarea" if b.get("long") else b["input"] or "text"


#: Words a skill's name may carry or not and stay the same skill ("Spark", "Apache Spark").
EXTRAS = frozenset("apache amazon aws microsoft google programming language software".split())


def same_skill(a: str, b: str) -> bool:
    x, y = ([w for w in re.split(r"[^\w+#.]+", norm(t)) if w] for t in (a, b))
    return x == y or bool(set(x) - EXTRAS) and set(x) - EXTRAS == set(y) - EXTRAS


#: A file box that reads the resume to fill the form, and is not where the resume is handed in.
#: What people leave empty on any form.
BLANK = re.compile(r"\b(middle|preferred|nick|other|former|maiden) ?names?\b|\bif (yes|no|so|you|any|applicable|other|not)\b|\boptional\b|address (line )?[23]\b|\b(extension|prefix|suffix|fax|apartment|apt|employee id)\b|\b(facebook|twitter|instagram|portfolio|website|github|other|cover letter|additional|attachments?|comments?|photo|picture|image|referr\w+)\b", re.I)
#: The kinds of file a box takes, told in a row.
FORMATS = re.compile(r"(\b(pdf|docx?|word|rtf|txt|odt|jpe?g|png|images?|text|html?)\b(\s*\([^)]*\))?[\s,/|.&]*((or|and)\s+)?){2,}", re.I)
IMPORTS = re.compile(r"\b(import|auto-?fill|pre-?fill|parse|populate)\b|\bfill\b.{0,30}\b(from|with|using)\b", re.I)
DONE = re.compile(r"\b(is|been|now|successfully) (verified|confirmed|activated|signed in|logged in)|(verified|confirmed|activated) successfully|\bthank you for (verifying|confirming)|(verification|activation|confirmation) (is )?(complete|successful)", re.I)
LIVES = re.compile(r"\b(city|town|location|place|address|resid\w*|live|living|based)\b", re.I)
OTHER_PLACE = re.compile(r"\b(prefer\w*|desired|willing|relocat\w*|work(ing)? (location|place)|job|office|interview|birth|born|compan\w*|employer|school|universit\w*|college)\b", re.I)


#: So many options that a list may show only the first of them.
LONG = 100
#: One town, two names: lists keep the old one for years.
TOWNS = (("kochi", "cochin"), ("bengaluru", "bangalore"), ("mumbai", "bombay"), ("chennai", "madras"), ("kolkata", "calcutta"), ("pune", "poona"), ("gurugram", "gurgaon"), ("thiruvananthapuram", "trivandrum"),
         ("kozhikode", "calicut"), ("mysuru", "mysore"), ("mangaluru", "mangalore"), ("vadodara", "baroda"), ("puducherry", "pondicherry"), ("thrissur", "trichur"), ("prayagraj", "allahabad"))


def within(text: str, most: int) -> str:
    """A written answer longer than its box may hold ends at the last sentence, or part of one, that fits; as it was if too little is left."""
    if len(text) <= most or len(text.split()) < 8:
        return text
    for end in (r"[.!?](?=\s)", r",(?=\s\w+ing\b)|\s(?=(?:that|which|with|for|from|to|by|using)\s)"):
        at = [m.start() for m in re.finditer(end, text) if m.start() < most]
        if at and at[-1] >= most * 0.45 and len(text[:at[-1]].split()) > (2 if "!" in end else 7):
            return text[:at[-1]].rstrip(" ,;") + "."
    return text


MADE = re.compile(r"\b(account|registration|profile)\b.{0,40}\b(created|complete[d]?|successful(ly)?|confirmed)\b|\bsuccessfully (registered|created)\b", re.I)
SECRET = re.compile(r"\b(security|secret) (question|answer)|^\W*question \d\W*(answer)?\W*$", re.I)
SKILL_LINE = re.compile(r"\W*(your |my |key |primary |main |technical |relevant |core |top )*skills?( ?set)?\W*(\(.{0,40}\))?\W*$", re.I)
ADDRESS_PART = re.compile(r"((house|flat|door|building|street|road|area|locality|landmark|address|line|city|town|district|state|province|region|country|pin|zip|postal|code|number|no|name|and|or|[1-3])( |$))+")
#: Whose address it may be instead.
SOMEBODY = re.compile(r"\b(emergency|referees?|references?|employers?|company|companies|organi[sz]ations?|schools?|universit\w+|colleges?|parents?|guardians?|spouse|father|mother|nominees?|next of kin|experience|employment|education)\b", re.I)
PERIOD = re.compile(r"\W*(start(ing)?|end(ing)?|from|to|until|joining|leaving|relieving)( date)?\W*(\((actual|expected|month|year)[^)]*\))?\W*$", re.I)
OF_JOB = re.compile(r"\W*((job|role|position|current|last|previous) )*(title|designation|company|employer|organi[sz]ation)( name)?\W*$", re.I)
OF_SCHOOL = re.compile(r"\W*((name of|the|your|highest) )*(school|university|college|institut\w*|degree|qualification|speciali[sz]ation|field of study|major)\b[\w /()&]{0,40}\W*$", re.I)


class Form:
    def __init__(self, page, answer, upload: str | None = None, home: tuple[str, ...] = (), jobs: dict[str, int] | None = None, password: str = "", skills: list[str] | None = None):
        """``jobs``: how many entries of each kind there are to give ({"work": 2, "education": 1}); their boxes
        are asked with box["section"] = "Work Experience 1" and so on. ``upload``: the path of the resume."""
        self.asked_secrets: set = set()  # the security questions chosen for a new account
        self.skills = skills or []  # for a needed list of skills that is searched: the best first
        self.secret = password  # for an application that makes the account as well; never in a row
        self.p = Page(page)
        self.hand, self.answer, self.upload, self.jobs = Hand(self.p, home), answer, upload, jobs or {}
        self.hand.clear_way, self.cleared = self.clear_way, 0
        self.rows: list[dict] = []
        self.stuck: dict = {}  # boxes that hold what was meant for another, by key
        self.began: dict = {}  # what each box held when it was first seen
        self.asked: dict = {}
        self.saved = None  # (question, box) -> the saved answer, asked for without AI: long lists are searched for it first
        self.papers = None  # (kind: "letter" | "portfolio") -> path of its PDF, or None
        self.records = None  # (what an entry is called, question) -> what the facts say of it: who gave a certificate, and when
        self.told: list = []  # what the page at hand asked before its first box was filled
        self.agreed: dict = {}  # notices with a window of their own -> how that went: asked once
        self.entered: dict = {}  # (frame, id) -> the kind of entry a box was filled for: a job's box is never a degree's as well
        self.belongs = None  # (title, "work" | "education") -> whether those entries go under that heading; asked before any is added
        self.ahead = None  # ([(question, type, options, box)]) -> None: all a page asks, told once before its boxes are filled, so that the answers can be fetched together
        self.lists: dict = {}  # the options of the boxes told ahead
        self.marks = False  # the form says of some box that it is needed; of one that never does, every box is
        self.passed = ""  # an upload box that was left, as it only reads the resume to guess at the boxes

    def close(self) -> None:
        self.p.close()

    # -- one box
    def elsewhere(self, question: str, option: str) -> bool:
        """Where the applicant lives is asked, and the option says of its town that it lies in none of their own places: one of the same name."""
        own, parts = {norm(h) for h in self.hand.home}, [norm(x) for x in re.split(r"\s*[,()\[\]/|;·>]\s*|\s+[-–—]+\s+", option) if x.strip()]
        return bool(own) and 1 < len(parts) < 6 and not own & set(parts) and bool(LIVES.search(question)) and not OTHER_PLACE.search(question)

    def whose(self, b: dict) -> str:
        """"Start Date" and "End Date" without a heading: of the job or the school whose boxes stand right before them."""
        if not PERIOD.match(b["question"]):
            return ""
        all_ = [x for x in self.p.boxes() if x["frame"] == b["frame"]]
        i = next((n for n, x in enumerate(all_) if x["key"] == b["key"]), -1)
        if i < 0 or not any(PERIOD.match(x["question"]) and norm(x["question"]) != norm(b["question"]) for x in all_[max(0, i - 2):i + 3]) \
                and sum(norm(x["question"]) == norm(b["question"]) for x in all_) < 2:  # asked twice, it is the start of a job or a school each time
            return ""  # alone, it may be the day to start here
        for x in reversed(all_[max(0, i - 6):i]):
            for name, words in (("Education", OF_SCHOOL), ("Work Experience", OF_JOB)):
                if words.match(x["question"]):
                    return f"{name} {1 + sum(norm(y['question']) == norm(x['question']) for y in all_[:all_.index(x)])}"
        return ""

    def entry_of(self, b: dict) -> str:
        """What the page read from the resume for the entry this box belongs to ("Azure AI Fundamentals"), or nothing.
        Such entries stand one after another with the same questions. Their "Name" is never the applicant's: eight
        certificates were renamed after them (2027-01-01)."""
        all_ = [x for x in self.p.boxes() if x["frame"] == b["frame"]]
        i = next((n for n, x in enumerate(all_) if x["key"] == b["key"]), -1)
        if i < 0:
            return ""
        lead = lambda x: bool(norm(x["question"]) and LEADS.fullmatch(x["question"]) and x["held"] and self.began.get(x["key"]))
        again = sum(norm(x["question"]) == norm(b["question"]) for x in all_) > 1
        if lead(b):
            named = norm(b["question"]) in ("name", "title")  # alone, it is another's only where the applicant's own name is asked as well
            return str(b["held"]) if again or not named or any(re.match(r"\W*(first|full|last) name", x["question"], re.I) for x in all_) else ""
        found = []
        for way in (all_[max(0, i - 4):i][::-1], all_[i + 1:i + 5]):
            for far, x in enumerate(way):
                if norm(x["question"]) == norm(b["question"]):
                    break  # the next entry begins
                if lead(x):
                    found.append((self.p.js(b["frame"], "(S, i, j) => S.together(i, j)", b["id"], x["id"]), far, x))
                    break
        # Of the one before and the one after, it belongs to the one it shares the smaller part of the page with. A box
        # that stands there once may be the form's own: then that part must be small.
        size, _, x = min(found, key=lambda t: t[:2], default=(99, 0, None))
        if len(found) == 2 and found[0][0] == found[1][0]:
            return ""  # as near to both: a guess
        return str(x["held"]) if x and size <= (20 if again else 6) else ""

    def own_address(self, b: dict, boxes: list[dict]) -> bool:
        """A part of an address asked twice, for where one lives now and for good: the applicant has one. Not where the heading over either names somebody else."""
        return bool(ADDRESS_PART.fullmatch(re.sub(r"[^a-z0-9]+", " ", b["question"].lower()).strip())) and not any(
            SOMEBODY.search(self.p.js(x["frame"], "(S, i) => S.above(i)", x["id"]) or "") for x in boxes if x["kind"] == "text" and norm(x["question"]) == norm(b["question"]))

    def one(self, b: dict, section: str = "") -> dict:
        section = section or self.whose(b)
        b["section"] = section
        row = {"question": b["question"], "section": section, "kind": b["kind"], "type": kind_of(b), "required": b["must"], "held": b["held"], "options": [o["text"] for o in b.get("options") or []], "answer": None, "filled": False, "why": "", "key": b["key"], "page": 0}
        self.rows.append(row)
        early = None
        try:
            if b["input"] == "password":
                if self.secret and not b["held"]:
                    row["why"] = self.hand.put(b, self.secret)
                elif not b["held"]:
                    row["why"] = "no-answer"
                row["held"], row["filled"], row["answer"] = "", not row["why"], None
                row["why"] = row["why"] if b["must"] else ""
                return row
            about = "" if section or b["kind"] not in ("text", "list", "date") else self.entry_of(b)
            if about and b["held"] and not b["invalid"]:
                row["left"] = "the page read it from the resume"
                return row
            if b["kind"] == "file":
                row["answer"] = self.answer(b["question"], "file", [], b) if self.upload is None else self.upload if self.is_resume(b) else None
                if row["answer"] is None and b["must"] and self.papers and (kind := wanted(b["question"])):
                    row["answer"] = self.papers(kind)  # a cover letter or a portfolio the form insists on
            else:
                if b["kind"] == "list" and not section and LANGUAGE.match(b["question"]) and re.search(r"\benglish\b", str(b["held"] or ""), re.I):
                    row["left"] = "the page is in English"  # US for UK English drew a whole form anew, and empty
                    return row
                if b["kind"] == "list" and b["must"] and b["how"] != "native" and TO_READ.search(str(b["held"] or "")) and (said := self.agreed.get(b["key"]) or self.agree_in_window(b)):
                    # before its options are looked for: shutting its window again may decline it
                    row["answer"], row["filled"], row["why"] = "accepted", said == "accepted", "" if said == "accepted" else "unknown"
                    return row
                if (b["kind"] == "list" or b.get("readonly") and b["kind"] == "text") and b["how"] != "native":
                    if b["question"] == "Phone country code" and b["held"]:  # a list of 200: opened only when it is wrong
                        row["answer"] = self.answer(b["question"], "combobox", [], b)
                        if row["answer"] and self.hand.holds(b, row["answer"]):
                            row["filled"] = True
                            return row
                    if b["kind"] == "list" and b["held"] and self.saved and b["question"] and not section and not about and not b["invalid"]:
                        known = self.saved(b["question"], b)  # the page filled it from another box: opened again it may be lost
                        if isinstance(known, str) and known and self.hand.holds(b, known):
                            row["answer"], row["filled"] = known, True
                            return row
                    early = self.lists.pop(b["key"], None)
                    row["options"] = early or self.options(b)
                    b = self.hand.again(b)
                    if b.get("many"):
                        row["kind"] = b["kind"] = "many"
                if b["kind"] == "list" and sum(bool(re.search(r"\b(USD|EUR|INR|GBP|AUD|CAD)\b", o)) for o in row["options"]) > max(1, len(row["options"]) / 4) and not re.search("currency", b["question"], re.I):
                    b["question"] = row["question"] = f"{b['question']} (currency)"  # the small list beside an amount
                row["options"] = [o for o in row["options"] if not re.fullmatch(r"\W*[-–—]\s*none\s*[-–—]\W*", o, re.I)]  # "-None-": nothing chosen yet
                real = [o for o in row["options"] if re.search(r"\w", o)]
                if b.get("leads") and real and all(MR.fullmatch(o) for o in real):
                    b["question"] = row["question"] = "Title (Mr. / Ms.)"  # it stands under the name's own label
                if b["kind"] == "list" and len(real) > 3 and sum(bool(re.search(r"\+\s?\d{1,4}\b", o)) for o in real) > .8 * len(real):
                    b["question"] = row["question"] = "Phone country code"  # whatever it is called: the countries with what is dialled for them
                row["type"] = kind_of(b)
                if b["kind"] == "list" and not b["held"] and len(real) >= LONG and self.by_name(b, row):
                    return row
                known = about and self.records and self.records(about, b["question"])
                row["answer"] = known or self.answer(f"{b['question']} ({about[:80]})" if about else b["question"], row["type"], row["options"], b)
            if row["answer"] in (None, "", []) and b["kind"] == "list" and not b["held"] and b["question"] and self.saved and 0 < len(row["options"]) < 6 and self.hand.typed_into(b):
                # a few groups ("Partial list", "All") in place of the options themselves: looked for by name
                known = self.saved(b["question"], b)
                if isinstance(known, str) and re.search(r"[A-Za-z]{3}", known) and norm(known) not in map(norm, row["options"]):
                    was = self.hand.facts(self.hand.again(b)) or {}
                    if not self.hand.put(self.hand.again(b), known):
                        row["answer"], row["filled"] = known, True
                        return row
                    self.hand.wipe(b, was)
            if row["answer"] in (None, "", []):
                row["why"] = "no-answer" if b["must"] and not b["held"] else ""
                return row
            if not b["question"] and b["kind"] != "file":
                row["why"] = "unknown"
                return row
            if b["kind"] == "list" and not section and isinstance(row["answer"], str) and row["answer"] in row["options"] and self.elsewhere(b["question"], row["answer"]):
                here = choose([{"text": o} for o in row["options"]], row["answer"].split(",")[0].strip(), self.hand.home)
                if not here or self.elsewhere(b["question"], here["text"]):
                    row["why"] = "no-option"
                    return self.renamed(b, row)
                row["answer"] = here["text"]  # the town of that name at home is in the list as well
            if b["kind"] == "list" and isinstance(row["answer"], str) and self.short_for(row["held"], row["options"]) == row["answer"]:
                row["filled"] = True  # it came with the right answer, written shorter than in its list
                return row
            if b["kind"] == "text" and b.get("max") and isinstance(row["answer"], str) and (b.get("long") or "AI" in str(getattr(self.answer, "how", {}).get(b["question"], ""))):
                row["answer"] = within(row["answer"], b["max"])
            alone = row["answer"]
            self.p.until = time.time() + BOX_S  # from here on it is only given: the wait for an answer is not counted
            if b["kind"] == "text" and len(self.skills) > 1 and SKILL_LINE.match(b["question"]) and isinstance(alone, str) and len(alone) < 30 and "," not in alone:
                row["answer"] = ", ".join(self.skills[:10])  # one skill is a pick from some list; a line to write in takes all that the advert asks and the bullets prove
                while b.get("max") and len(row["answer"]) > b["max"] and "," in row["answer"]:
                    row["answer"] = row["answer"].rpartition(",")[0]
            self.hand.took = ""
            row["why"] = self.give(b, row)
            if not row["why"] and self.hand.took:
                row["answer"] = self.hand.took  # their own address, as this list names the town
            if row["why"] and row["answer"] != alone:  # it is a list to pick from after all
                row["answer"] = alone
                row["why"] = self.give(self.hand.again(b), row)
            if row["why"] == "unknown" and str(row["answer"]).strip() == "0" and not b["must"]:
                now = self.hand.facts(self.hand.again(b)) or {}
                if not now.get("value") and not now.get("invalid"):  # a page that takes a zero for nothing and wipes it
                    row["why"], row["left"] = "", "the page keeps no zero"
                    return row
            if row["why"] in ("no-option", "unknown") and self.skills and b["kind"] in ("list", "many") and not row["options"] and re.search(r"\bskills?\b", b["question"], re.I):
                row["answer"] = self.add_skills(b)
                row["why"] = "" if row["answer"] else "no-option"
            if row["why"] == "no-option" and early:  # its list has changed since, with another answer
                b = self.hand.again(b)
                row["options"] = self.options(b)
                row["answer"] = self.answer(b["question"], row["type"], row["options"], b)
                row["why"] = "no-answer" if row["answer"] in (None, "", []) else self.hand.put(self.hand.again(b), row["answer"])
            self.renamed(b, row)
            if row["why"] == "deeper":  # the option is a group: asked again with all that the groups hold
                was, group = self.hand.facts(self.hand.again(b)) or {}, str(row["answer"])
                all_ = self.hand.tree(b, group, was)
                was = self.hand.facts(self.hand.again(b)) or was
                row["options"] = list(all_)
                row["answer"] = self.answer(b["question"], row["type"], row["options"], b) if all_ else None
                leaf = next((x for x in all_ if norm(x) == norm(str(row["answer"]))), None)
                if leaf is None:
                    row["why"] = "no-answer" if row["answer"] in (None, "", []) else "no-option"
                elif self.hand.stands(b, leaf):
                    row["why"] = ""  # from a draft: pressed again it might go
                elif all_[leaf] is None:
                    row["why"] = self.hand.put(b, leaf)
                elif not self.hand.into(b, all_[leaf], was):
                    row["why"] = "unknown"
                else:
                    row["why"] = ""
                    self.hand.pick_below(b, leaf, was)
        except No as x:
            row["why"] = str(x)
        except Exception as x:  # noqa: BLE001 - one box never ends the page
            row["why"], row["error"] = "unknown", (str(x).splitlines() or [type(x).__name__])[0][:160]
        finally:
            self.p.until = 0.0
        row["filled"] = not row["why"]
        return row

    def options(self, b: dict) -> list[str]:
        return self.hand.options(b, (lambda: self.saved(b["question"], b)) if self.saved else None)

    def tell_ahead(self, boxes: list[dict]) -> None:
        """Every question of the page with all its options, before the first is answered."""
        asks = []
        for b in boxes:
            if b["kind"] == "file" or b["input"] == "password" or not b["question"] or b["held"] and b["kind"] != "choice":
                continue
            b = dict(b)
            got = [o["text"] for o in b.get("options") or []]
            try:
                if (b["kind"] == "list" or b.get("readonly") and b["kind"] == "text") and b["how"] != "native":
                    got = self.lists[b["key"]] = self.options(b)
                    b = self.hand.again(b)
                    if b.get("many"):
                        b["kind"] = "many"
            except Exception:  # noqa: BLE001 - it is looked at again when its turn comes
                continue
            about = self.entry_of(b) if b["kind"] in ("text", "list", "date") else ""
            if about and self.records and self.records(about, b["question"]):
                continue  # the facts have it
            asks.append((f"{b['question']} ({about[:80]})" if about else b["question"], kind_of(b), got, b))
        if asks:
            self.ahead(asks)

    def give(self, b: dict, row: dict) -> str:
        """The answer goes in, and what the page makes of it is looked at. Where it writes a unit behind the number, the
        question was about that unit: it is asked again with it, and that answer goes in; without one the box is left empty."""
        meant = str(row["answer"])
        if b["kind"] == "text" and self.hand.unit_added(b["held"], meant) and not self.hand.same_text(b, b["held"], meant):
            why, self.hand.extra = "added", b["held"]  # it came a while after the box was left: the same number would get it again
        else:
            why = self.hand.put(b, row["answer"])
        if why == "refused" and b["kind"] == "text":  # "15 days, and it is negotiable." where the page says "Invalid number."
            said, numbers = (self.hand.facts(self.hand.again(b)) or {}).get("said") or "", re.findall(r"\d+(?:\.\d+)?", meant)
            if re.search(r"\b(numbers?|numeric|digits?|integer)\b", said, re.I) and len(numbers) == 1 and numbers[0] != meant.strip():
                if not (why := self.hand.put(self.hand.again(b), numbers[0])):
                    row["answer"] = numbers[0]
        if why and why != "added" and b["kind"] in ("text", "date") and (m := re.fullmatch(r"(\d{1,3}) days?", meant.strip(), re.I)) and re.search(r"\bdate\b", b["question"], re.I):
            day = (date.today() + timedelta(days=int(m[1]))).isoformat()  # it takes a day, and how long it is until then is none
            if not (why := self.hand.put(self.hand.again(b), day)):
                row["answer"] = day
        if why and why != "added" and b["kind"] in ("text", "date") and re.fullmatch(r"(19|20)\d\d", meant.strip()):
            said = (self.hand.facts(self.hand.again(b)) or {}).get("said") or self.hand.told
            if (shape := re.search(r"\b(mm?\s*[/.-]\s*yyyy|yyyy\s*[/.-]\s*mm?)\b", said, re.I)) and self.hand.order(said) in ("my", "ym"):
                more = self.answer(f"{b['question']} ({shape[0]})", row["type"], row["options"], b)  # the year was too little: asked again with what the page wants
                if re.fullmatch(r"\W*(\d{1,2}\W+(19|20)\d\d|(19|20)\d\d\W+\d{1,2})\W*", str(more or "")) and not (why := self.hand.put(self.hand.again(b), str(more))):
                    row["answer"] = str(more)
        if why != "added":
            return why
        b, held = self.hand.again(b), self.hand.extra
        unit = self.hand.unit_added(held, meant)
        better = self.answer(f"{b['question']} ({unit})", row["type"], row["options"], b)
        number = re.fullmatch(r"\W*(\d[\d,]*(?:\.\d+)?)\W*", str(better or ""))
        if number and not (BIG.search(unit) and float(number[1].replace(",", "")) >= 1000):  # 360000 lakhs: the unit was not understood
            self.hand.units.setdefault(tuple(b["key"]), set()).add(norm(unit))
            row["answer"], row["unit"] = str(better), unit
            if not (why := self.hand.put(b, row["answer"])):
                return ""
        row["changed"] = held
        self.hand.wipe(self.hand.again(b), {})
        return "unknown"

    def look_back(self, row: dict, boxes: list[dict]) -> bool:
        """Before the next box: does the last one still hold what was meant? If the page has changed it, it is given once more."""
        b = next((x for x in boxes if x["key"] == row["key"]), None)
        if not b or b["kind"] not in ("text", "list") or not b["held"] or not self.moved(row, b):
            return False
        row["changed"] = b["held"]
        row["why"] = self.give(b, row)
        row["filled"] = not row["why"]
        now = next((x for x in self.p.boxes() if x["key"] == row["key"]), None)
        row["stood"] = now["held"] if now else None
        if row["filled"]:
            row.pop("changed", None)
        return True

    def by_name(self, b: dict, row: dict) -> bool:
        """A long list shows its first names only ("Aali ... Azamgarh"): what is saved is looked for by typing it, before
        anything near it is taken from those."""
        known = self.saved(b["question"], b) if self.saved and b["question"] else None
        if not isinstance(known, str) or not re.search(r"[A-Za-z]{3}|^\d{5,}$", known) or norm(known) in map(norm, row["options"]) or not self.hand.typed_into(b):
            return False
        words = known.split(",")[0].strip() if LIVES.search(b["question"]) else known
        if choose([{"text": o} for o in row["options"]], words, self.hand.home):
            return False  # it is among those shown
        was = self.hand.facts(self.hand.again(b)) or {}
        try:
            why = self.hand.put(self.hand.again(b), words)
        except No as x:
            why = str(x)
        got = self.renamed(b, {**row, "answer": words, "why": why, "filled": not why})
        if got["why"]:
            self.hand.wipe(b, was)
            return False
        row.update(answer=got["answer"], why="", filled=True)
        return True

    def renamed(self, b: dict, row: dict) -> dict:
        """A town that is not in the list by its name may be there by the other one it is known by."""
        town = norm(str(row["answer"])).split(",")[0].strip()
        if row["why"] == "no-option" and b["kind"] == "list" and b["how"] != "native":
            for name in next((g for g in TOWNS if town in g), ()):
                if name != town and not (why := self.hand.put(self.hand.again(b), name.title())):
                    row["answer"], row["why"], row["filled"] = name.title(), why, True
                    break
        return row

    def add_skills(self, b: dict, most: int = 8) -> list[str]:
        """A list of skills that is searched: each of ours it knows, up to ``most``."""
        there = (self.hand.facts(self.hand.again(b)) or {}).get("kept") or []
        added, end = [x for x in there if any(same_skill(x, w) for w in self.skills)], time.monotonic() + 60
        if added:
            return added  # from before, or from the first time round
        for word in self.skills:
            if len(added) >= most or time.monotonic() > end:
                break
            got = self.hand.add_like(b, word, same_skill)
            if got:
                added.append(got)
        return added

    @staticmethod
    def short_for(held: str, options: list[str]) -> str | None:
        """The one option that what stands in the box is the beginning of, or the code in brackets: "INR" of "India Rupee (INR)"."""
        h = norm(held)
        if len(code := {o for o in options if re.fullmatch(r"[A-Z]{2,4}", held.strip()) and o.rstrip().endswith(f"({held.strip()})")}) == 1:
            return code.pop()
        hits = {o for o in options if len(h) > 2 and norm(o).startswith(h) and not norm(o)[len(h):len(h) + 1].isalnum()}
        return hits.pop() if len(hits) == 1 else None

    def is_resume(self, b: dict) -> bool:
        """The resume goes into the box that asks for it; into an unnamed one only when no other asks."""
        files = [x for x in self.p.boxes() if x["kind"] == "file"]
        cv = re.compile(r"resume|résumé|\bc\.?v\b|curriculum|lebenslauf", re.I)
        if IMPORTS.search(b["question"]) and not b["must"] and (any(cv.search(x["question"]) for x in files if x["key"] != b["key"]) or any(role(x) == "next" for x in self.p.gather("buttons"))):
            self.passed = b["question"]  # it only lets the site guess at the boxes; the resume itself is asked for elsewhere, or on a later page
            return False
        put = [Path(str(r["answer"])).stem[:9] for r in self.rows if r["kind"] == "file" and r["filled"]]
        if put:  # it is in: once more only where a box of its own insists on it, not where the first one is drawn anew under the file's name
            return bool(cv.search(b["question"])) and b["must"] and not any(p in b["question"] for p in put)
        if cv.search(b["question"]):
            return True
        asks = FORMATS.sub(" ", b["question"])  # "PDF, image, or Word" says what it takes, not what it is for
        if re.search(r"cover|letter|photo|picture|image|certificate|transcript|portfolio|passport|other|additional|supporting", asks, re.I):
            return False
        return not any(cv.search(x["question"]) for x in files) and files[0]["key"] == b["key"]

    def of_the_person(self, b: dict, boxes: list[dict]) -> bool:
        """Asked twice, but both times about the one who applies: the same answer is right in both."""
        if not re.fullmatch(r"((first|last|full|middle|given|family|legal|your)\s+)*(name|surname)|e-?mail( address| id)?|((mobile|phone|contact|cell)\s*)+(number|no)?|city|town|state|province|country|(zip|postal|pin)\s*(code)?|postcode|(home |street |current )?address( line)?( 1)?", norm(b["question"])):
            return False
        same = [x for x in boxes if x["frame"] == b["frame"] and norm(x["question"]) == norm(b["question"])]
        over = [self.p.js(x["frame"], "(S, i) => S.above(i)", x["id"]) or "" for x in same]
        other = r"\b(employ|compan|organi[sz]ation|school|universit|college|educat|experience|work history|referen|referr|referee|emergency|relative|spouse|partner|parent|guardian|manager|supervisor|friend|family|next of kin)"
        return not any(re.search(other, t, re.I) for t in over)

    # -- the boxes of a page
    def page(self, most: int = 120) -> list[dict]:
        """Every box now on the page, one at a time; what an answer brings up is taken in as well."""
        start, done, waited, row, told = len(self.rows), set(), 0, None, False
        self.p.aside = False
        self.p.aside = self.p.beside_login()  # the sign-in for others next to it is not part of this form
        self.drawn()
        for w in self.p.gather("cover"):  # numbers, one per frame: closed below
            self.uncover()
            break
        self.unfold()
        if self.jobs:
            if self.p.gather("entries") and (cv := next((x for x in self.p.boxes() if x["kind"] == "file" and not x["held"] and self.is_resume(x)), None)):
                self.one(cv)  # first: some sites read it and draw the jobs anew
                done.add(cv["key"])
                self.p.quiet(8000)
            done |= self.entries()
        for _ in range(most):
            if not self.p.awake():
                self.rows.append({"question": "(the form is greyed out)", "section": "", "kind": "text", "type": "text", "required": True, "held": "", "options": [], "answer": None, "filled": False, "why": "greyed", "key": ("greyed",), "page": 0})
                break
            boxes = self.p.boxes()
            if row and not row["filled"]:  # the page adds why it refuses to the name of the box: still the same one
                done |= {x["key"] for x in boxes if x["frame"] == last["frame"] and x["id"] == last["id"] and norm(x["question"]).startswith(norm(row["question"])) and row["question"]}
            if row and row["filled"]:  # what it looked like right after it was filled
                if row["key"] not in [x["key"] for x in boxes]:  # the same box under another name, now that it holds an answer
                    same = next((x for x in boxes if x["frame"] == last["frame"] and x["id"] == last["id"] and x["held"] and x["key"] not in done), None)
                    if same:
                        row["key"] = same["key"]
                        done.add(same["key"])
                row["stood"] = next((x["held"] for x in boxes if x["key"] == row["key"]), None)
                if self.look_back(row, boxes):
                    boxes = self.p.boxes()
            row = None
            for x in boxes:
                self.began.setdefault(x["key"], x["held"])
            b = next((x for x in boxes if x["key"] not in done), None)
            if b is None:
                if waited >= 2:
                    break
                waited += 1
                self.p.nap(350)
                self.p.quiet()
                continue
            waited = 0
            if not self.told and b["kind"] != "file":
                self.told = [norm(x["question"]) for x in boxes if x["key"] not in done and x["question"] and x["kind"] != "file"]
            if self.ahead and not told and b["kind"] != "file":
                told = True
                self.tell_ahead([x for x in boxes if x["key"] not in done])
                boxes = self.p.boxes()
                b = next((x for x in boxes if x["key"] == b["key"]), b)
            done.add(b["key"])
            if b["kind"] == "file" and any(r["kind"] == "file" and r["filled"] and Path(str(r["answer"])).name in (b["held"], b["question"]) for r in self.rows):
                continue  # the box that was just filled, drawn anew under the file's name
            same = (norm(b["question"]),)
            if b["question"] and b["kind"] == "text" and [norm(x["question"]) for x in boxes if x["kind"] == "text" and x["frame"] == b["frame"]].count(same[0]) > 1 and self.answer(b["question"], kind_of(b), [], b) not in (None, "", []) and not b["held"] and not self.of_the_person(b, boxes) and not self.entry_of(b) and not self.own_address(b, boxes):
                # asked twice, one answer: which of them it belongs to is a guess
                self.rows.append({"question": b["question"], "section": "", "kind": b["kind"], "type": kind_of(b), "required": b["must"], "held": "", "options": [], "answer": None, "filled": False, "why": "unknown", "key": b["key"], "page": 0, "twice": True})
                continue
            if self.clear_way():  # a notice that came up since: nothing under it can be reached
                b = next((x for x in self.p.boxes() if x["key"] == b["key"]), b)
            row, last = self.one(b), b
            if row["why"] in ("unknown", "no-option", "refused") and self.clear_way():  # it came while this box was filled
                self.rows.remove(row)
                b = next((x for x in self.p.boxes() if x["key"] == b["key"]), b)
                row, last = self.one(b), b
            if row["why"]:
                self.spilled(row, boxes)
            self.mend(boxes, b)
        self.last_look(start)
        self.account(start)
        return self.rows[start:]

    def shut(self) -> list[tuple]:
        """(frame, part) for each part of the form that is folded shut with boxes inside."""
        return [(f, x) for f in self.p.frames() for x in self.p.ask(f, "S => S.shut()") or []]

    def unfold(self) -> None:
        """Opens what is folded shut, one by one: questions nobody sees would be questions nobody answers."""
        pressed: set = set()
        for _ in range(25):
            part = next(((f, x) for f, x in self.shut() if (f, x["id"]) not in pressed), None)
            if not part:
                return
            pressed.add((part[0], part[1]["id"]))
            self.p.click(part[0], part[1]["id"])
            self.p.nap(250)
            self.p.quiet(4000)

    def unproven(self) -> str:
        """Why it may not be said that the form is finished; "" only on proof. Seeing nothing wrong proves nothing: a form
        whose questions are out of sight has nothing wrong to see (an emptied form was called finished, 2027-01-01)."""
        for _ in range(8):  # what is being drawn anew gets its time
            hidden = [x for _f, x in self.shut() if x["must"]]
            there = self.p.boxes()
            if not hidden and there:
                break
            self.p.nap(250)
        given = [r for r in self.rows if r["filled"] or r["held"] and not r["why"]]
        words = [r for r in given if r["kind"] not in ("tick", "file")]
        why = f"{hidden[0]['text']}: folded shut, with questions inside" if hidden else \
            "nothing was filled in" if not given else \
            "hardly anything was filled in" if len(given) < 2 and not any(r["kind"] == "file" for r in given) and not words else ""
        empty = next((b for b in there if b["must"] and not b["held"] and b["kind"] not in ("tick", "file") and not any(r["key"] == b["key"] for r in self.rows)), None)
        why = why or (f"{empty['question']}: came up and was never answered" if empty else "")
        if why:
            self.rows.append({"question": f"({why})", "section": "", "kind": "text", "type": "text", "required": True, "held": "", "options": [], "answer": None, "filled": False, "why": "missed", "key": ("unproven", why)})
        return "missed" if why else ""

    def account(self, start: int) -> None:
        """No box is left without a word. What a second count finds and the first did not is "missed"; an empty box whose
        form marks nothing as needed counts as needed; every other empty one says why it was left (``left``)."""
        here = self.p.boxes()
        self.marks = self.marks or any(b["must"] for b in here) or any(r["required"] for r in self.rows)
        for r in self.rows[start:]:
            if r["filled"] or r["why"] or r.get("left") or r["kind"] == "entry" or r["held"] and r["answer"] in (None, "", []):
                continue
            b = next((b for b in here if b["key"] == r["key"]), None)
            if b and b["held"]:
                continue
            if not self.marks and b and b["kind"] != "tick" and not BLANK.search(r["question"]):
                r["why"] = "no-answer"
            else:
                r.setdefault("left", "not marked as needed" if self.marks else "usually left blank")
        for r in self.rows[start:]:  # what landed there from another box and would not go
            if r["key"] in self.stuck and not r["filled"] and any(b["key"] == r["key"] and b["held"] == self.stuck[r["key"]] for b in here):
                r["why"], r["changed"] = "unknown", self.stuck[r["key"]]
        self.unmeant(start, here)
        old = {r["key"] for r in self.rows}
        # A page that was drawn anew without its boxes: what it asked at first was never answered, whatever it shows now.
        names = {norm(r["question"]) for r in self.rows}
        gone = [q for q in self.told if q not in names]
        if len(gone) >= 3 and len(gone) > len(self.told) / 2:
            self.rows.append({"question": f"({len(gone)} questions went away before they were answered)", "section": "", "kind": "text", "type": "text", "required": True, "held": "", "options": [], "answer": None, "filled": False, "why": "missed", "key": ("gone", str(start), len(gone))})
        self.told = []
        for f in self.p.frames():
            for x in self.p.ask(f, "S => S.tally()") or []:
                key = ("missed", norm(x["text"])[:80], x["tag"])
                if key not in old:
                    old.add(key)
                    self.rows.append({"question": x["text"], "section": "", "kind": x["what"], "type": x["tag"], "required": True, "held": "", "options": [], "answer": None, "filled": False, "why": "missed", "key": key})

    def spilled(self, row: dict, before: list[dict]) -> None:
        """An answer that did not go into its own box may stand in another, which was empty: it is taken out there, or that box is told of."""
        said, was = norm(str(row["answer"])), {b["key"]: b["held"] for b in before}
        if not said or not isinstance(row["answer"], str):
            return
        for b in self.p.boxes():
            if b["kind"] != "text" or b["key"] == row["key"] or not b["held"] or was.get(b["key"], b["held"]) or said not in norm(b["held"]):
                continue
            self.hand.wipe(self.hand.again(b), {})
            now = next((x for x in self.p.boxes() if x["key"] == b["key"]), None)
            if now and now["held"]:
                self.stuck[b["key"]] = now["held"]

    def unmeant(self, start: int, here: list[dict]) -> None:
        """Every box once more, by what it asks: one that was empty and holds something nobody gave it. A phone number,
        an address of the web or of mail where none is asked for is taken out, or stops the form; the rest the page put
        there itself (a town from a postcode), and that is said."""
        for b in here:
            row = next((r for r in self.rows[start:] if r["key"] == b["key"]), None)
            if b["kind"] != "text" or not b["held"] or self.began.get(b["key"], b["held"]) or not row or row["filled"] or row["why"] or row["answer"] not in (None, "", []):
                continue
            row["held"] = b["held"]
            if any(looks.search(b["held"]) and not asks.search(f"{b['question']} {b['input']} {b['hint']}") for looks, asks in SHAPES):
                self.hand.wipe(self.hand.again(b), {})
                now = next((x for x in self.p.boxes() if x["key"] == b["key"]), None)
                if now and now["held"]:
                    row["why"], row["changed"] = "unknown", now["held"]
                    continue
                row["held"] = ""
            else:
                row["left"] = "the page filled it itself"

    def clear_way(self) -> bool:
        if self.cleared >= 8 or not self.p.gather("cover"):
            return False
        self.cleared += 1
        self.uncover()
        return not self.p.gather("cover")

    def uncover(self, door: bool = False) -> None:
        """``door``: Apply was pressed, so a window with ways to sign in is the way on, and stays."""
        pressed: set = set()
        for _ in range(4):
            hit = False
            for f in self.p.frames():
                over = self.p.ask(f, "(S, d) => S.cover(d)", door) or []
                if door and any((f, i) in pressed for i in over):
                    over = self.p.ask(f, "S => S.cover()") or []  # pressed, and the window is still there: that was not the way on
                for i in over:
                    pressed.add((f, i))
                    hit = self.p.click(f, i) or hit
                    self.p.nap(350)
                    break
            if not hit:
                return

    def mend(self, before: list[dict], b: dict) -> None:
        """An answer given earlier that this one changed is given again (once)."""
        now = {x["key"]: x for x in self.p.boxes()}
        for x in before:
            n = now.get(x["key"])
            if x["key"] == b["key"] or not n or n["held"] == x["held"] or not x["held"]:
                continue
            row = next((r for r in self.rows if r["key"] == x["key"] and r["filled"]), None)
            if row and not row.get("again"):
                row["again"] = True
                row["why"] = self.give(n, row)
                row["filled"] = not row["why"]

    def last_look(self, start: int) -> None:
        """What was filled still stands at the end of the page, else once more, else it is not filled."""
        self.p.nap(200)
        now, again = {x["key"]: x for x in self.p.boxes()}, False
        for r in self.rows[start:]:
            b = now.get(r["key"])
            if r["filled"] and b and b["kind"] != "file" and not b["held"] and r["answer"] not in (False, "no", "No") and b["how" if "how" in b else "kind"] != "press" and not (b["kind"] == "tick" and not r["answer"]):
                r["why"] = self.give(b, r)
                r["filled"] = not r["why"]
            elif r["filled"] and b and b["kind"] not in ("file", "tick") and r.get("stood") is not None and self.moved(r, b):  # something later changed it
                again = True
                r["why"] = self.give(b, r)
                r["filled"] = not r["why"]
            elif r["why"] in ("no-answer",) and b and b["held"]:
                r["why"] = ""
            elif r["why"] == "refused" and b and b["kind"] == "text" and b["held"] and not b["invalid"] and self.hand.holds(b, r["answer"]):
                r["filled"], r["why"] = True, ""  # the site has looked at it by now and takes it
        if again:  # what changed it once may do so again
            self.p.nap(1300)
        self.settle(start)

    def moved(self, r: dict, b: dict) -> bool:
        """It holds something else than the answer. A list may show its pick in other words: there, than right after the pick."""
        if self.hand.holds(b, r["answer"]):
            return False
        exact = b["kind"] == "text" and tuple(b["key"]) not in self.hand.listed and isinstance(r["answer"], str) and not as_date(r["answer"])  # a day is written in the page's own way
        return exact or b["held"] != r.get("stood", b["held"])

    def settle(self, start: int) -> None:
        """Only looks: what no longer stands is not filled, whatever was seen before."""
        now = {x["key"]: x for x in self.p.boxes()}
        said = [r for r in self.rows[start:] if r["filled"] and r["kind"] in ("text", "list", "date", "choice") and not r["section"]]
        for r in said:
            b = now.get(r["key"])
            gone = b is None and len(said) > 1 and not any(x["key"] in now for x in said)  # the whole form went away
            if b is None and not gone:  # taken away again by a later answer: nothing is asked there any more
                r["filled"], r["why"] = False, "gone"
            elif gone or b and b["kind"] == r["kind"] and not b["held"] and r.get("stood") or b and b["kind"] in ("text", "list") and self.moved(r, b):
                r["filled"], r["why"] = False, "unknown"
                r["changed"] = b["held"] if b else ""  # what the page made of it: for whoever is asked

    # -- jobs and degrees
    def entries(self) -> set:
        out: set = set()
        for area in self.p.gather("entries"):
            kind = next((k for k, w in KINDS.items() if re.search(w, area["title"] + " " + area["says"], re.I)), None)
            if kind == "work" and any(NOT_THE_JOBS.search(area[x]) for x in ("title", "says")):
                continue
            n = self.jobs.get(kind or "", 0)
            if not n or self.belongs and not self.belongs(area["title"] or area["says"], kind):
                continue
            f, name = area["frame"], "Work Experience" if kind == "work" else "Education"
            mine = lambda: [b for b in self.p.boxes() if b["frame"] == f and self.p.js(f, "(S, a, i) => S.inside(a, i)", area["area"], b["id"]) and b["key"] not in area.get("not", ())
                            and self.entered.get((f, b["id"]), kind) == kind]  # "Work and Education History" holds both: the job's dates became the degree's (2027-01-01)
            if not mine() and not area.get("cards") and (at := self.p.js(f, "(S, a) => S.beside(a)", area["add"])):
                area["area"] = at  # it stands open already: after a resume was read, or from a draft
            for i in range(min(n, area.get("cards") or 0), n):  # those that stand there already are not given twice
                was = mine()
                groups = self.split(was)
                if i >= len(groups):
                    if not self.p.js(f, "(S, i) => !!S.el(i)", area["add"]) or not self.press_add(f, area, len(was), mine):
                        self.rows.append({"question": f"{name} {i + 1}", "section": "", "kind": "entry", "type": "", "required": True, "held": "", "options": [], "answer": "", "filled": False, "why": "unknown", "key": ("entry", kind, i), "page": 0})
                        break
                    groups = self.split(mine())
                k = min(i, len(groups) - 1)
                start, done = len(self.rows), set()
                for _ in range(40):
                    g = self.split(mine())
                    b = next((x for x in (g[k] if k < len(g) else []) if x["key"] not in done), None)
                    if not b:
                        break
                    done.add(b["key"])
                    self.entered[(f, b["id"])] = kind
                    self.one(b, f"{name} {i + 1}")
                save = [x for x in self.p.gather("buttons") if x["frame"] == f and role(x) == "save" and self.p.js(f, "(S, a, i) => S.inside(a, i)", area["area"], x["id"])]
                if len(save) == 1 and not any(r["why"] for r in self.rows[start:]):
                    n0 = len(mine())
                    self.p.click(f, save[0]["id"])
                    for _ in range(30):
                        self.p.nap(100)
                        if len(mine()) < n0:
                            break
                    else:
                        for r in self.rows[start:]:
                            r["filled"], r["why"] = False, "refused"
            self.too_many(f, n, mine)
            asked = {tuple(r["key"]) for r in self.rows if isinstance(r["key"], tuple)}
            out |= {b["key"] for b in mine() if b["held"] or not b["must"] or b["key"] in asked}  # one that is needed and was passed over is asked with the rest of the page
        return out

    def too_many(self, f, n: int, mine) -> None:
        """More jobs than there are, made by the page out of the resume (a project taken for a job), and one of them lacks
        what the page insists on: there is no such employer to name. It goes by its own "Delete" (2027-01-01)."""
        for _ in range(6):
            groups = self.split(mine())
            bad = next((k for k in range(len(groups) - 1, n - 1, -1) if any(b["must"] and not b["held"] for b in groups[k])), None)
            if bad is None:
                return
            last = groups[bad][-1]
            btn = [x["id"] for x in self.p.gather("buttons") if x["frame"] == f and not x["off"] and re.match(r"\W*(delete|remove)\b(?!.*\ball\b)", x["text"] or x["label"] or "", re.I)]
            # the one after this entry's last box, with no other box between: the next entry has its own
            go = self.p.js(f, """(S, [i, ids, all]) => { const e = S.el(i), after = (a, b) => !!(a.compareDocumentPosition(b) & 4), next = all.map(S.el).find(x => x && after(e, x) && !e.contains(x));
                return ids.find(j => { const b = S.el(j); return b && after(e, b) && (!next || after(b, next)); }) || null; }""", [last["id"], btn, [b["id"] for b in self.p.boxes() if b["frame"] == f]])
            if not go or not self.p.click(f, go):
                return
            for _ in range(20):
                self.p.nap(100)
                if len(self.split(mine())) < len(groups):
                    break
            else:
                return

    def press_add(self, f, area: dict, n: int, mine) -> bool:
        add = next((x["add"] for x in self.p.gather("entries") if x["frame"] == f and x["title"] == area["title"] and x["says"] == area["says"]), area["add"])
        area["before"] = self.p.boxes()
        if not self.p.click(f, add):
            return False
        stood = {b["key"] for b in area["before"]}
        for turn in range(50):
            self.p.nap(100)
            if turn in (8, 24) and len(mine()) <= n:
                self.uncover(door=True)  # something is said first, over the page: it is answered, as after Apply
            if turn > 5 and len(mine()) <= n and str(area["area"]).count("|") == 2 and not str(area["area"]).endswith("|") and any(b["frame"] == f and b["key"] not in stood for b in self.p.boxes()):
                area["area"], area["not"] = area["area"].rsplit("|", 1)[0] + "|", stood - {b["key"] for b in mine()}  # it drew them below its button
            if turn > 7 and len(mine()) <= n and (new := [b for b in self.p.boxes() if b["frame"] == f and b["key"] not in stood]) and (at := self.p.js(f, "(S, a, n) => S.around(a, n)", add, [b["id"] for b in new])):
                area["area"], area["not"] = at, stood  # it drew them beside its own part
            if len(mine()) > n:
                self.p.still(f, 1500)
                return True
        return False

    @staticmethod
    def split(boxes: list[dict]) -> list[list[dict]]:
        """One group per entry: it starts anew where the first question comes again."""
        out: list[list[dict]] = []
        for b in boxes:
            if not out or norm(b["question"]) == norm(out[0][0]["question"]):
                out.append([])
            out[-1].append(b)
        return out

    # -- sign-in
    def newcomer(self) -> bool:
        """Beside the sign-in, a part for those who are new here that begins with the resume: it is opened, and its file
        box stands outside the form with the password."""
        if self.p.beside_login():
            return True
        way = [x for x in self.p.gather("buttons") if WITH_CV.search(x["text"] or x["label"]) and not x["off"] and not WITH_OTHER.search(x["text"] + " " + x["label"])]
        if len(way) != 1 or not re.search(r"\b(first time|new (here|user|candidate|applicant)|not (yet )?registered|no account)\b", self.said(), re.I):
            return False
        try:
            with self.p.page.expect_file_chooser(timeout=1500) as asks:
                self.p.click(way[0]["frame"], way[0]["id"])
            if self.upload and self.upload.lower().endswith((".pdf", ".doc", ".docx")):  # it asks for the file at once, and shows the box only once it has it
                asks.value.set_files(self.upload)
        except Exception:  # noqa: BLE001 - it only showed the box
            pass
        self.p.nap(300)
        self.p.quiet(3000)
        return self.p.beside_login()

    def gate(self) -> list[dict]:
        return [b for b in self.p.boxes() if b["input"] == "password"]

    def is_door(self) -> bool:
        b = self.p.boxes()
        b = [x for x in b if x["kind"] != "tick"]  # "I agree with the terms" beside the address
        words = [x for x in b if x["kind"] in ("text", "list") and x["input"] != "password"]
        if any(x["input"] == "password" for x in b):
            return True
        go = [x for x in self.p.gather("buttons") if (role(x) in ("sign-in", "next") or MAIL_ME.search(x["text"])) and not x["link"]]
        return len(b) == len(words) == 1 and bool(re.search(r"e-?mail|user ?name|user id", words[0]["question"], re.I)) and bool(go) and bool(re.search(r"sign ?in|log ?in|authenticat|verify (your|it)|one.?time|do(n.t| not) (need|have) .{0,20}account", self.p.page.inner_text("body"), re.I))

    def sign_in(self, email: str, password: str, known: bool = True, may_create: bool = False, post=None) -> str:
        """"in" (``self.made``: with a new account), or why not: "verify" (the site emailed something to confirm), "exists"
        (it knows the address, with another password), "refused", "captcha", "no-answer" (its form asks what nobody
        answered), "sign-in" (no way in), "joined" (sign-up and application
        are one form: it is filled and sent like any application, by whoever may send). One password a page and two in all: accounts get locked.
        ``post(host, since)``: ("link", address) or ("code", digits) the site emailed since then, or None."""
        asked, door = datetime.now(timezone.utc), self.p.page.url
        sent, self.made, making, first, turned, mailed, terms, settled = 0, False, False, None, False, False, 0, False
        for _ in range(8):
            self.whole()
            said = self.said()
            if making and VERIFY.search(said):
                self.made = True
                got = post(urlsplit(self.p.page.url).netloc, asked) if post else None
                if not got or not self.confirm(got):
                    return "verify"
                post = None  # one email, one try
                if got[0] == "link":  # confirmed on a page of its own: back to the door, as one who has an account
                    self.p.page.goto(door, wait_until="domcontentloaded")
                    self.p.quiet(8000)
                    known, making, first, turned = True, False, None, False
                continue
            if self.p.captcha():
                return "captcha"
            ticks = self.p.boxes()
            on = [x for x in self.p.gather("buttons") if role(x) == "next" and not x["off"]]
            if making and not sent and ticks and on and all(b["kind"] == "tick" for b in ticks) and terms < 2:  # its terms come first, on a page of their own
                terms += 1
                for b in ticks:
                    row = self.one(b)
                    if not row["filled"] and len(ticks) == 1 and re.search(r"\b(accept|agree|consent|acknowledge)", b["question"], re.I):
                        self.hand.put(b, True)
                self.press(on[0])
                continue
            if not sent and terms < 3 and all(b["kind"] == "list" and re.search(r"\blanguage\b", b["question"], re.I) for b in self.p.boxes()):
                yes = [x for x in self.p.gather("buttons") if AGREES.match(x["text"] or x["label"]) and not x["off"]]
                if yes:  # the terms before the sign-in or the form for a new account, with a button to accept them: not in yet
                    terms += 1
                    self.press(yes[0])
                    continue
            secret = self.gate()
            if not self.is_door() and not (making and not sent and any(re.search(r"e-?mail|user", b["question"] + " " + b["input"], re.I) for b in self.p.boxes())):
                self.made = self.made or making and bool(sent)
                if self.made and not settled:  # the note that an email has to be confirmed can come after the page
                    settled = True
                    self.p.nap(1500)
                    self.p.quiet(4000)
                    continue
                fine = [x for x in self.p.gather("buttons") if re.match(r"\W*(ok(ay)?|continue|proceed|next)\W*$", x["text"] or x["label"], re.I) and not x["off"]]
                if making and sent and len(fine) == 1 and MADE.search(said) and not self.p.boxes():  # "An account has been created for you. OK": left without it, nobody is signed in
                    self.press(fine[0])
                    self.p.quiet(8000)
                    known, making, first, turned = True, False, None, True
                    continue
                again = [x for x in self.p.gather("buttons") if AGAIN.search(x["text"] or x["label"]) and not x["off"]]
                if sent and again and VERIFY.search(said):  # known here, never confirmed: asked for once more
                    if mailed or not post:
                        return "verify"
                    mailed, asked = True, datetime.now(timezone.utc)
                    self.press(again[0])
                    got = post(urlsplit(self.p.page.url).netloc, asked)
                    if not got or not self.confirm(got):
                        return "verify"
                    if got[0] == "link":
                        self.p.page.goto(door, wait_until="domcontentloaded")
                        self.p.quiet(8000)
                        known, making, sent, first, turned = True, False, sent, None, False
                    continue
                return "in"
            if making and sent and EXISTS.search(said) and not turned and self.to_sign_in():  # it knows the address: signed in there, once
                known, making, first, turned = True, False, None, True
                continue
            if known and len(secret) > 1 and not turned and self.to_sign_in():  # it opened on the form for new accounts
                turned = True
                continue
            if sent and first is not None and (len(secret) > 1) == first:  # the same page again: not taken
                return "exists" if EXISTS.search(said) else "captcha" if ASKS_CAPTCHA.search(said) else "no-answer" if making and LACKS.search(said) else "refused"
            if not known and may_create and not making and len(secret) < 2:
                mk = [x for x in self.p.gather("buttons") if role(x) == "create" and not WITH_OTHER.search(x["text"] + " " + x["label"])]
                if mk:
                    self.press(mk[0])
                    making = True
                    continue
            mail = [x for x in self.p.gather("buttons") if MAIL_ME.search(x["text"] or x["label"]) and not x["off"]]
            if mail and not secret and not making:  # no password here: the site emails a way in, to new and old alike
                if not post or mailed:
                    return "verify"
                left, mailed, asked = self.enter(email, password), True, datetime.now(timezone.utc)
                if left:
                    return left
                self.press(mail[0])
                got = post(urlsplit(self.p.page.url).netloc, asked)
                if not got or not self.confirm(got):
                    return "captcha" if self.p.captcha() else "verify"
                self.made = not known
                if got[0] == "link" and not self.is_door():
                    return "in"
                continue
            if not known and len(secret) < 2 and not making:
                return "joined" if self.newcomer() else "sign-in"  # no account, and no way to make one
            if known and len(secret) > 1:
                return "sign-in"  # there is an account already: never a second one
            making = making or len(secret) > 1
            left = self.register(email, password) if making else self.enter(email, password)
            if left:
                return left
            if secret:
                sent, first = sent + 1, len(secret) > 1
                if sent > 2:
                    return "refused"
            btn = [x for x in self.p.gather("buttons") if not x["off"] and not WITH_OTHER.search(x["text"] + " " + x["label"]) and role(x) in (("create", "next", "submit") if making else ("sign-in", "next", "submit"))]
            btn.sort(key=lambda x: (x["link"], not x["submits"]))
            if not btn:
                return "sign-in"
            if role(btn[0]) == "submit" and self.sends_application(btn[0]):
                return "joined"  # the account is made by sending the application itself: never pressed here
            self.press(btn[0])
        return "sign-in"

    def sends_application(self, b: dict) -> bool:
        """The last button of a page that is sign-up and application in one: it says so, or a resume goes with it."""
        t = b["text"] or b["label"]
        return bool(re.search(r"\b(apply|application|cv|resume|job|position|role)\b", t, re.I)) or any(x["kind"] == "file" for x in self.p.boxes())

    def confirm(self, got: tuple[str, str]) -> bool:
        """What the site emailed is given back to it: its link opened, or its code typed where it asks for one."""
        kind, what = got
        if kind == "link":
            self.p.page.goto(what, wait_until="domcontentloaded")
            self.p.quiet(8000)
            self.p.nap(1500)
            keys = [k for k in re.split(r"[/?&#=]", what.split("://", 1)[-1]) if len(k) > 11 and re.search(r"\d", k) and re.search(r"[A-Za-z]", k)]  # whatever the site calls it: the long word nobody could guess
            for _ in range(24):  # it stands in the address until the site has used it: left before that, nobody is signed in
                if not any(k in self.p.page.url for k in keys) or self.p.boxes() or DONE.search(self.said()):
                    break
                self.p.nap(500)
            self.p.quiet(4000)
            return not re.search(r"(link|token|code).{0,40}(expired|invalid|not valid|no longer)|(expired|invalid) (link|token)", self.said(), re.I)
        boxes = [b for b in self.p.boxes() if b["kind"] == "text" and not b["held"]]
        want = [b for b in boxes if re.search(r"code|passcode|otp|one.?time|\bpin\b", b["question"] + " " + b["hint"], re.I)] or (boxes if len(boxes) == 1 else [])
        one = [b for b in boxes if b["max"] == 1]  # a box for each figure
        if len(one) == len(what):
            if any(self.hand.put(b, c) for b, c in zip(one, what)):
                return False
        elif len(want) != 1 or self.hand.put(want[0], what):
            return False
        go = [x for x in self.p.gather("buttons") if not x["off"] and not WITH_OTHER.search(x["text"] + " " + x["label"]) and re.search(r"^\W*(verify|confirm|continue|next|submit|activate|validate|sign.?in|create)\b", x["text"] or x["label"], re.I) and not re.search(r"resend|again|new code", x["text"], re.I)]
        go.sort(key=lambda x: (x["link"], not x["submits"]))
        if go:
            self.press(go[0])
        return True

    def to_sign_in(self) -> bool:
        """From the form for a new account to the one for those who have one: the control nearest to its password."""
        way = re.compile(r"^\W*((already|have|existing|returning|registered)\b.{0,45}\W+)?(sign|log).?in( (here|now|instead|to your account))?\W*$|^\W*(i )?(already )?have an account\W*$|^\W*(existing|returning|registered) (user|candidate|applicant)s?\W*$", re.I)
        found = [x for x in self.p.gather("buttons") if not x["off"] and way.search(x["text"] or x["label"]) and not WITH_OTHER.search(x["text"] + " " + x["label"])]
        if not found:
            return False
        at = next((b for b in self.gate()), None)
        y = lambda f, i: ((self.p.handle(f, i).bounding_box() or {}).get("y") or 0)
        if at:
            found.sort(key=lambda x: abs(y(x["frame"], x["id"]) - y(at["frame"], at["id"])))
        self.press(found[0])
        return True

    def said(self) -> str:
        out = []
        for f in self.p.frames():
            try:
                out.append(f.evaluate("() => (document.body.innerText || '').slice(0, 8000)"))
            except Exception:  # noqa: BLE001 - on its way to another page
                continue
        return " ".join(out)

    def press(self, b: dict) -> None:
        f = b["frame"]
        was, at = self.p.js(f, "S => { S.read(); return S.sign(); }"), self.p.page.url
        self.p.click(f, b["id"])
        for _ in range(80):
            self.p.nap(100)
            try:
                if (self.p.page.url != at or self.p.js(self.p.page.main_frame if f.is_detached() else f, "S => { S.read(); return S.sign(); }") != was) and not self.p.busy:
                    break
            except Exception:  # noqa: BLE001 - going to another page
                continue
        self.p.nap(400)
        self.whole()
        self.p.quiet(8000)

    def whole(self) -> None:
        """Half a page has no boxes, and would pass for the way in (Taleo: a slow script at its top)."""
        try:
            self.p.page.wait_for_load_state("domcontentloaded", timeout=20000)
        except Exception:  # noqa: BLE001 - it is looked at as it stands
            pass

    def enter(self, email: str, password: str) -> str:
        boxes = self.p.boxes()
        name = next((b for b in boxes if b["kind"] in ("text", "list") and b["input"] != "password" and re.search(r"e-?mail|user|login|account", b["question"], re.I)), None)
        for b, v in [(name, email)] * bool(name) + [(s, password) for s in self.gate()]:
            if self.hand.put(b, v):
                return "sign-in"
        return ""

    def secret_question(self, b: dict, password: str) -> str:
        """"Security question 1" and its answer: any question will do, each another one, and a word nobody can guess that
        can always be worked out again from the password. No matter for the rules or the AI."""
        if b["kind"] == "text":
            word = hashlib.sha256(f"{password}|{norm(b['question'])}".encode()).hexdigest()
            return self.hand.put(b, "".join(chr(97 + int(c, 16)) for c in word[:12]))
        if b["held"] and b["held"] not in self.asked_secrets:
            self.asked_secrets.add(b["held"])
            return ""
        free = [o for o in self.hand.options(b) if re.search(r"\w{3}", o) and not re.match(r"\W*(please )?(select|choose)\b", o, re.I) and o not in self.asked_secrets]
        if not free:
            return "no-option"
        self.asked_secrets.add(free[0])
        return self.hand.put(self.hand.again(b), free[0])

    def register(self, email: str, password: str) -> str:
        """The form for a new account: the address and the password, everything else answered like any other form."""
        done, late = set(), []
        if self.ahead:  # one request for them all: asked box by box, one new account took eleven (2027-01-01)
            self.tell_ahead([b for b in self.p.boxes() if b["key"] not in done and not SECRET.search(b["question"]) and not re.search(r"e-?mail|user ?(name|id)", b["question"], re.I)])
        for _ in range(60):
            b = next((x for x in self.p.boxes() if x["key"] not in done), None)
            if b is None:
                break
            done.add(b["key"])
            if b["input"] == "password":
                why = self.hand.put(b, password)
            elif b["kind"] == "text" and re.search(r"e-?mail|user ?(name|id)", b["question"], re.I):
                why = self.hand.put(b, email)
            elif SECRET.search(b["question"]) and b["kind"] in ("list", "text"):
                why = self.secret_question(b, password)
            else:
                row = self.one(b)
                why = row["why"] if b["must"] else ""
            if why:
                late.append((b, why))
        self.terms()
        self.p.quiet(8000)
        self.p.nap(600)
        for go in range(2):  # a site that reads the resume meanwhile may have wiped what was typed: given again
            for b in [x for x in self.p.boxes() if x["must"] and not x["held"] and x["kind"] != "tick"]:
                mail = b["kind"] == "text" and re.search(r"e-?mail|user ?(name|id)", b["question"], re.I)
                why = self.hand.put(b, password if b["input"] == "password" else email) if b["input"] == "password" or mail else self.one(b)["why"]
                late = [x for x in late if x[0]["key"] != b["key"]] + ([(b, why)] if why else [])
            self.p.nap(500)
        if late:
            self.missing = late[0][0]["question"]
            return "no-answer" if late[0][1] == "no-answer" else "sign-in"
        return ""

    def agree_in_window(self, b: dict) -> str:
        """A notice that looks like a list and opens a window to accept it in: "accepted", "stays" when the window does not go, "" when none came."""
        shown = lambda: [x for x in self.p.gather("buttons") if YES_TO.search(x["text"] or x["label"]) and not x["off"]]
        b = self.hand.again(b)
        before = {x["id"] for x in shown()}
        if not self.p.click(b["frame"], b["id"]):
            return ""
        for _ in range(40):
            self.p.nap(150)
            new = [x for x in shown() if x["id"] not in before]
            if new:
                self.p.click(new[0]["frame"], new[0]["id"])
                self.p.nap(300)
                self.p.quiet(5000)
                self.agreed[b["key"]] = "stays" if [x for x in shown() if x["id"] == new[0]["id"]] else "accepted"
                return self.agreed[b["key"]]
        return ""

    def terms(self) -> None:
        """Terms that are not a tick but a link: it opens them, and they are accepted in the window that comes up."""
        ask = re.compile(r"^\W*((please )?(read|review|open|view)\b.{0,20}\b)?(accept|agree|acknowledge)\b.{0,40}\b(terms|privacy|notice|policy|statement|conditions|agreement|consent)\b", re.I)
        yes = YES_TO
        shown = lambda: {(b["id"]) for b in self.p.gather("buttons") if yes.search(b["text"] or b["label"])}
        for x in [b for b in self.p.gather("buttons") if ask.search(b["text"] or b["label"]) and not yes.search(b["text"] or b["label"]) and not b["submits"]][:3]:
            if x["link"] and x["href"].startswith("http") and x["href"].split("#")[0] != self.p.page.url.split("#")[0]:
                continue  # a page to read, nothing to accept on it
            before = shown()
            if not self.p.click(x["frame"], x["id"]):  # something lies on it, or it runs over two lines
                self.p.js(x["frame"], "(S, i) => { const e = S.el(i); if (e) e.click(); }", x["id"])
            for _ in range(40):
                self.p.nap(150)
                new = [b for b in self.p.gather("buttons") if yes.search(b["text"] or b["label"]) and b["id"] not in before and not b["off"]]
                if new:
                    self.p.click(new[0]["frame"], new[0]["id"])
                    self.p.nap(300)
                    self.p.quiet(5000)
                    break

    # -- on to the last page
    def run(self, login: dict | None = None, pages: int = 15) -> dict:
        """Fills page after page and ends before Submit. {"filled", "stopped", "why", "rows", "at"}."""
        why, n = "", 0
        self.uncover()
        if login and self.is_door():
            got = self.sign_in(**login)
            if got not in ("in", "joined"):
                return self.report("sign-in")
        for n in range(pages):
            rows = self.page()
            for r in rows:
                r["page"] = n
            if self.p.captcha():
                return self.report("captcha")
            why = next((r["why"] for r in rows if r["why"]), "")
            if not why and self.p.gather("orphans"):
                why = "unknown"
            if why:
                break
            go = [x for x in self.p.gather("buttons") if role(x) == "next" and not x["link"] and not x["window"]] or [x for x in self.p.gather("buttons") if role(x) == "next"]
            if not go:
                if not self.passed and any(self.p.js(x, "S => S.noResume()") for x in self.p.frames()):
                    self.passed = "Resume"  # the last page itself says that none is attached
                if self.passed and self.upload and not any(r["kind"] == "file" and r["filled"] for r in self.rows):
                    why = "unknown"  # no page asked for the resume after all
                    self.rows.append({"question": self.passed, "section": "", "kind": "file", "type": "", "required": True, "held": "", "options": [], "answer": "", "filled": False, "why": why, "key": ("file", "passed", 0), "page": n})
                why = why or self.unproven()
                break
            why = self.onward(go[-1])
            if why:
                break
        return self.report(why)

    def drawn(self) -> None:
        """The boxes can be there before their questions are: looked at only when their names no longer change."""
        was, t0 = None, time.time()
        while time.time() - t0 < 4:
            now = [b["key"] for b in self.p.boxes()]
            if now == was and (time.time() - t0 > 2.5 or not any(self.p.ask(f, "S => S.nameless()") for f in self.p.frames())):
                return
            was = now
            self.p.nap(250)

    def arrive(self) -> None:
        """A page that shows no box yet is still on its way: waited for, longest where it says that it loads."""
        t0 = time.time()
        while time.time() - t0 < 25 and not self.p.boxes() and not any(role(x) == "submit" for x in self.p.gather("buttons")):
            if time.time() - t0 > 3 and not self.p.busy and not re.search(r"\bloading\b", self.said()[:6000], re.I):
                return
            self.p.nap(250)

    def onward(self, go: dict) -> str:
        self.arrive()
        was, words = {b["key"] for b in self.p.boxes()}, self.said()
        for turn in range(2):
            go = next((x for x in self.p.gather("buttons") if x["text"] == go["text"]), go)
            if go["off"]:
                return "refused"
            self.p.click(go["frame"], go["id"])
            for turn_ in range(150):
                self.p.nap(100)
                text = self.said() if turn_ >= 29 or not was else ""  # read before the boxes: the page may go on between the two
                there = self.p.boxes()
                now = {b["key"] for b in there}
                if (now != was or not was and text != words) and not self.p.busy:
                    self.p.nap(250)
                    self.arrive()
                    return ""
                if turn_ >= 29 and not self.p.busy and (self.complains(words, text) or any(b["invalid"] or b["must"] and not b["held"] for b in there)):
                    break  # it says something is wrong; while it says nothing it may still be saving
            wrong = [b for b in self.p.boxes() if b["invalid"] or b["must"] and not b["held"]]
            if turn or not wrong:
                break
            for b in wrong:  # once: the boxes it names are answered again
                r = next((r for r in self.rows if r["key"] == b["key"] and r["answer"] not in (None, "", [])), None)
                if r:
                    r["why"] = self.give(b, r)
                    r["filled"] = not r["why"]
        return "refused"

    @staticmethod
    def complains(before: str, now: str) -> bool:
        """Words that came up since say that something is wrong ("Saving..." does not)."""
        old = {x.strip() for x in before.splitlines()}
        return any(re.search(r"\b(errors?|required|invalid|incorrect|missing|must|please|cannot|can't|could not|failed|went wrong|try again)\b", x, re.I) for x in now.splitlines() if x.strip() not in old)

    def report(self, why: str) -> dict:
        return {"filled": [r for r in self.rows if r["filled"]], "stopped": bool(why), "why": why or None, "rows": self.rows}
