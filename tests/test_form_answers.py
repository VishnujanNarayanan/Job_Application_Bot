"""The filler waits for the AI where the rules have no answer, or one that does not fit (#444)."""
from src.atsapply.forms.answers import Answers

BOX = {"must": True}


def make(decisions, ai, out=lambda: 0, **more):
    seen = []

    def match(fields):
        seen.append([f["label"] for f in fields])
        return [{"ref": f["ref"], "action": "unknown", **decisions.get(f["label"], {})} for f in fields]
    waits = []
    a = Answers(match, ai, out, pause=waits.append, **more)
    a.seen, a.waits = seen, waits
    return a


def says(**known):
    def ai(asks):
        for a in asks:
            if a["question"] in known:
                a["ai_answer"] = known[a["question"]]
    return ai


def test_rules_first_then_the_ai_and_one_request_for_a_page():
    a = make({"Name": {"action": "fill", "value": "Asha"}, "Tools": {"reason": "asks for more than a yes"}}, says(Tools="Redux, for two years"))
    a.fetch([("Name", "text", [], BOX), ("Tools", "text", [], BOX), ("Note", "text", [], {"must": False})])
    assert [a(q, "text", [], BOX) for q in ("Name", "Tools", "Note")] == ["Asha", "Redux, for two years", None]
    assert len(a.seen) == 1 and a.how["Tools"] == "AI (asks for more than a yes)" and not a.left


def test_it_waits_while_the_ai_cannot_be_reached():
    calls, down = [], []

    def ai(asks):
        calls.append(1)
        if len(calls) < 3:
            down.append(1)
        else:
            asks[0]["ai_answer"] = "Yes"
    a = make({}, ai, out=lambda: len(down))
    assert a("Q", "text", [], BOX) == "Yes" and a.waits == [15, 30] and not a.left


def test_no_answer_is_not_waited_for_and_goes_to_the_operator():
    a = make({}, says())
    assert a("Q", "text", [], BOX) is None and not a.waits and [x["question"] for x in a.left] == ["Q"]


def test_the_wait_has_an_end():
    down = []
    a = make({}, lambda asks: down.append(1), out=lambda: len(down), wait=40)
    assert a("Q", "text", [], BOX) is None and sum(a.waits) <= 40 and a.left


def test_an_ai_answer_of_another_form_is_asked_for_once_more(monkeypatch):
    import structlog

    from src.atsapply import apply
    from src.autoapply import drafts, reader

    said = iter(["Yes", "I wrote reports in SQL."])
    monkeypatch.setattr(reader, "solve", lambda q, job: None)
    monkeypatch.setattr(drafts, "draft", lambda q, job: {"answer": next(said)})
    monkeypatch.setattr(drafts, "scope", lambda *a: "job")
    monkeypatch.setattr(apply, "_RUN_ANSWERS", [])
    ask = {"question": "Do you have experience with SQL? Describe it.", "type": "text", "options": []}
    apply.ai_answer([ask], {"job_id": "x", "company": "Acme"}, "http://x", structlog.get_logger("t"))
    assert ask["ai_answer"] == "I wrote reports in SQL."


def test_a_town_is_never_picked_by_the_ai():
    asked = []
    a = make({"City or Town": {"reason": "the answer is not among the options"}, "Degree": {"reason": "the answer is not among the options"}}, lambda asks: asked.extend(x["question"] for x in asks))
    a.fetch([("City or Town", "combobox", ["Adoor, Kerala", "Agra"], BOX), ("Degree", "combobox", ["BE", "BSc"], BOX)])
    assert asked == ["Degree"] and a.how.get("City or Town") is None and a("City or Town", "combobox", ["Adoor, Kerala", "Agra"], BOX) is None
    assert [x["question"] for x in a.left] == ["City or Town", "Degree"]


def test_na_is_no_answer_to_a_why():
    from src.atsapply.apply import says_nothing
    assert says_nothing("Why are you looking for a new opportunity?", "NA", []) and says_nothing("Describe one problem you solved.", "None", [])
    assert not says_nothing("If yes, please explain", "N/A", []) and not says_nothing("Why us?", "I like data work.", [])
    assert not says_nothing("What is your disability, if any?", "None", []) and not says_nothing("Why did you leave?", "N/A", ["N/A", "Pay"])


def test_a_saved_na_is_not_the_answer_to_a_why(monkeypatch):
    """Tylsemi: the reader gave the "NA" kept for "Reason for leaving" of each past job, and nobody was asked again."""
    import structlog

    from src.atsapply import apply
    from src.autoapply import drafts, reader
    monkeypatch.setattr(reader, "solve", lambda q, job: {"answer": "NA", "ask": None})
    monkeypatch.setattr(drafts, "draft", lambda q, job: {"answer": "I want to work on larger data systems."})
    monkeypatch.setattr(drafts, "scope", lambda *a: "job")
    ask = {"question": "Why are you looking for a new opportunity?", "type": "textarea"}
    apply.ai_answer([ask], {"job_id": "x", "company": "Acme"}, "http://x", structlog.get_logger("t"))
    assert ask["ai_answer"] == "I want to work on larger data systems."


def test_a_bare_yes_from_a_fact_is_written_out(monkeypatch):
    """Atlas Copco: "Have you worked with Azure? Which services have you used?"; the fact says Yes, and the box stayed empty."""
    import structlog

    from src.atsapply import apply
    from src.autoapply import drafts, reader
    monkeypatch.setattr(reader, "solve", lambda q, job: {"answer": "Yes", "ask": None})
    monkeypatch.setattr(drafts, "draft", lambda q, job: {"answer": "Yes. I have used Azure Functions in a project."})
    monkeypatch.setattr(drafts, "scope", lambda *a: "job")
    ask = {"question": "Have you worked with Microsoft Azure? Which Azure services have you used?", "type": "textarea"}
    apply.ai_answer([ask], {"job_id": "x", "company": "Acme"}, "http://x", structlog.get_logger("t"))
    assert ask["ai_answer"].startswith("Yes. I have used")


def test_silent_rules_are_asked_again_and_the_ai_never_stands_in_for_them():
    """Dassault: the rules' server refused the page, and the AI was asked for the name, the phone code and the PAN."""
    asked, tries = [], []

    def match(fields):
        tries.append(1)
        return [{"ref": "u0", "action": "fill", "value": "Asha"}] if len(tries) == good else []
    for good, value, how in ((2, "Asha", "saved"), (99, None, "the rules did not answer")):
        tries.clear()
        a = Answers(match, asked.extend, pause=lambda s: None)
        assert a("First Name", "text", [], BOX) == value and a.how["First Name"] == how
        assert [q["question"] for q in a.left] == ([] if value else ["First Name"])
    assert not asked


def test_a_long_heading_does_not_get_the_page_refused():
    from src.endpoint.autofill import MatchRequest
    r = MatchRequest(url="https://x.test", fields=[{"ref": "u0", "label": "First Name", "group": "The privacy text. " * 40, "id": "a" * 900}])
    assert len(r.fields[0].group) == 200 and len(r.fields[0].id) == 300 and r.fields[0].label == "First Name"


def test_nobody_waits_for_an_ai_that_has_given_its_share_of_the_day():
    down = []
    a = make({}, lambda asks: down.append(1), out=lambda: len(down), spent=lambda: True)
    assert a("Q", "text", [], BOX) is None and not a.waits and a.dry and a.left


def test_an_answer_is_looked_at_once_whatever_its_list_showed_by_then():
    looks = []
    a = make({"Color": {"action": "fill", "value": "Red"}}, says(), look=lambda items: looks.append(len(items)) or {})
    assert a("Color", "select", [], BOX) == "Red" == a("Color", "select", ["Red", "Blue"], BOX) and looks == [1]
