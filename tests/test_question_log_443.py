"""Every question asked is kept, with its answer, the job and who answered; and the preferred place of work (#443)."""

import json

import pytest

from src.autofill import question_log as ql
from src.autofill import reading
from src.autofill.facts import Facts
from src.autofill.matcher import match_form

CITIES = ["Pune", "Chennai", "Hyderabad"]


def rows():
    with ql.connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM questions ORDER BY question")]


@pytest.fixture(autouse=True)
def own(tmp_path, monkeypatch):
    monkeypatch.setattr(ql, "PATH", tmp_path / "q.db")
    monkeypatch.setattr(reading, "own_facts", lambda: {"preferred_location": {"kind": "value", "value": CITIES}})


def test_one_row_a_question_and_the_answer_is_not_lost():
    f = [{"ref": "1", "label": "Notice period?", "type": "select", "options": ["15 days", "30 days"], "required": True, "before": ["Name", "Pay"]},
         {"ref": "2", "label": "Password", "type": "password", "options": []}]
    ql.record(f, [{"ref": "1", "action": "unknown"}, {"ref": "2", "action": "fill", "value": "secret"}], "https://x.com/a?t=1", job_id="j1", job={"company": "Acme"})
    ql.record(f, [{"ref": "1", "action": "fill", "value": "15 days", "source": "run:llm"}], "https://x.com/a", job_id="j1", times=0)
    ql.record(f, [{"ref": "1", "action": "unknown"}], "https://x.com/a", job_id="j1")
    got, = rows()
    assert (got["company"], got["answer"], got["source"], got["action"], got["times"], got["above"]) == ("Acme", '"15 days"', "run:llm", "fill", 2, "Pay")
    assert json.loads(got["options"]) == ["15 days", "30 days"]


def test_what_was_sent_is_kept_beside_it():
    f = [{"ref": "1", "label": "Notice period?", "type": "text"}]
    ql.record(f, [{"ref": "1", "action": "unknown"}], "https://x.com/a?step=1")
    ql.record_sent([{"question": "Notice period?", "value": "20", "type": "text"}], "https://x.com/a?step=2")
    assert (rows()[0]["answer"], rows()[0]["sent"]) == (None, '"20"')


def test_a_broken_file_never_stops_a_form(monkeypatch):
    monkeypatch.setattr(ql, "connect", lambda *a: (_ for _ in ()).throw(OSError("full")))
    ql.record([{"ref": "1", "label": "Notice period?"}], [{"ref": "1"}], "https://x.com")


@pytest.mark.parametrize("question, options, where, want", [
    ("What is your preferred location?", ["Pune", "Hyderabad", "Noida"], "Noida, Uttar Pradesh, India", "Noida"),
    ("What is your preferred location?", ["Bengaluru, Karnataka, India", "Hyderabad, Telangana, India"], "Pune, Maharashtra, India", "Hyderabad, Telangana, India"),
    ("Preferred work location", ["Noida", "Mumbai"], "Remote", "Noida"),
    ("Which office would you like to work from?", ["London", "Noida, India"], "Remote", "Noida, India"),
    ("Preferred work location", ["Select One", "Bangaluru", "Pune"], "Bengaluru, India", "Bangaluru"),
    ("Location Preference", [], "Noida, India", "Noida, India"),
    ("Location Preference", [], "India", "Pune, Chennai, Hyderabad"),
])
def test_the_preferred_place(question, options, where, want):
    f = {"ref": "1", "label": question, "type": "select" if options else "text", "options": options, "required": True}
    got = match_form([f], Facts(values={"location": "Home Town, India"}, answers=[]), {"location": where}, auto=True)[0]
    assert (got["action"], got["value"]) == ("fill", want)


def test_every_liked_place_is_ticked_when_the_jobs_is_not_offered():
    f = {"ref": "1", "label": "Preferred location(s)", "type": "checkbox_group", "options": ["Noida", "Pune", "Chennai"], "required": True}
    assert match_form([f], Facts(values={}, answers=[]), {"location": "Kolkata, India"}, auto=True)[0]["value"] == ["Pune", "Chennai"]


@pytest.mark.parametrize("question", ["What is your current location?", "Are you willing to relocate to your preferred city?", "Preferred contact method"])
def test_another_question_is_not_the_preferred_place(question):
    f = {"ref": "1", "label": question, "type": "text", "options": [], "required": True}
    assert match_form([f], Facts(values={}, answers=[]), {"location": "Noida, India"}, auto=True)[0].get("key") != "preferred_place"


@pytest.mark.parametrize("above, required, want", [("No", True, ("fill", "N/A")), ("No", False, ("skip", None)), ("Yes", True, ("unknown", None))])
def test_if_yes_after_a_no_has_nothing_to_tell(above, required, want):
    facts = Facts(values={}, answers=[{"key": "k", "asks": ["Do you have a pet dog?"], "answer": above}])
    form = [{"ref": "1", "label": "Do you have a pet dog?", "type": "radio", "options": ["Yes", "No"], "required": True},
            {"ref": "2", "label": 'If you answered "Yes" to the above, please describe:', "type": "text", "options": [], "required": required}]
    got = match_form(form, facts, {"company": "Acme"}, auto=True)
    assert (got[0]["value"], (got[1]["action"], got[1].get("value"))) == (above, want)


def test_where_you_will_work_from_is_no_guess_among_foreign_states():
    from src.autofill import answering

    def said(options):
        f = {"ref": "1", "label": "Where will you be working from?", "type": "select", "options": options, "required": True}
        label = reading.Label(fact="preferred_location", gives=True, asks="words")
        return answering.answer(label, f, Facts(values={}, answers=[]), {"location": "Noida, India"}).value

    assert said(["Washington, DC", "Ohio"]) is None
    assert said(["Ohio", "Noida"]) == "Noida"


def test_the_right_to_work_with_no_strings():
    from src.autofill import answering

    label = reading.Label(fact="work_right", if_true="yes", if_false="no")
    facts = Facts(values={"citizenship": "India"}, answers=[])
    for options, want in ((["I have permanent work rights", "I have temporary work rights", "I require sponsorship"], "I have permanent work rights"),
                          (["Select One", "Yes, I am authorized", "No, I am not"], "Yes, I am authorized")):
        f = {"ref": "1", "label": "Your right to work?", "type": "select", "options": options, "required": True}
        assert answering.answer(label, f, facts, {"location": "Noida, India"}).value == want


@pytest.mark.parametrize("question, known", [("Which languages do you speak?", True), ("Which scripting or programming languages have you used?", False)])
def test_a_programming_language_is_not_english(question, known):
    facts = Facts(values={}, answers=[{"key": "languages", "asks": ["which languages", "languages you speak"], "answer": "English"}])
    got = match_form([{"ref": "1", "label": question, "type": "text", "options": [], "required": True}], facts, {}, auto=True)[0]
    assert (got.get("value") == "English") is known


# ---------------------------------------------------------------- "If yes, please explain": explained by the AI

EXPLAIN = "If yes, please explain:"


@pytest.fixture
def ai(monkeypatch):
    from src.autoapply import drafts, known_facts, reader

    asked = []
    monkeypatch.setattr(known_facts, "answer", lambda q, job: None)
    monkeypatch.setattr(reader, "_FOLLOWS", {})
    monkeypatch.setattr(drafts, "_llm", lambda q, job, k: asked.append((q["question"], k)) or {"answer": "I ran it for a year.", "source": "", "by": "llm"})
    return asked


def heard(question, answer):
    from src.autoapply import reader

    form = [{"ref": "1", "label": question, "type": "radio", "options": ["Yes", "No"], "required": True},
            {"ref": "2", "label": EXPLAIN, "type": "text", "options": [], "required": True}]
    got = match_form(form, Facts(values={}, answers=[{"key": "k", "asks": [question], "answer": answer}]), {"company": "Acme"}, auto=True)
    reader.heard({"data": json.dumps({"job_id": "j1"})}, {"text": json.dumps({"decisions": got})})


def test_a_yes_is_explained_with_the_question_it_is_about(ai):
    from src.autoapply import drafts

    heard("Have you run a server farm?", "Yes")
    got = drafts.draft({"question": EXPLAIN, "type": "text", "options": [], "jobs": ["j1"]}, {"job_id": "j1"})
    assert got["answer"] == "I ran it for a year." and got["follows"] == "Have you run a server farm?"
    assert ai == [("Have you run a server farm? My answer: Yes. Now answer only this: please explain:", "essay")]
    assert drafts.scope(EXPLAIN, got["answer"]) == "job"  # never kept for the next form's "If yes"


@pytest.mark.parametrize("question, answer", [("Do you have relatives here?", "Yes"), ("Have you run a server farm?", "No")])
def test_a_private_matter_or_a_no_is_never_explained(ai, question, answer):
    from src.autoapply import drafts

    heard(question, answer)
    assert drafts.draft({"question": EXPLAIN, "type": "text", "options": [], "jobs": ["j1"]}, {"job_id": "j1"}) is None and ai == []


def test_a_box_read_by_itself_finds_the_yes_above_in_the_record(ai):
    from src.autoapply import drafts

    ql.record([{"ref": "1", "label": "Have you run a server farm?", "type": "radio"}, {"ref": "2", "label": EXPLAIN, "before": ["Have you run a server farm?"]}],
              [{"ref": "1", "action": "fill", "value": "Yes"}, {"ref": "2", "action": "unknown"}], "https://x.com", job_id="j2")
    assert drafts.draft({"question": EXPLAIN, "type": "text", "options": [], "jobs": ["j2"]}, {"job_id": "j2"})["follows"] == "Have you run a server farm?"
    assert drafts.draft({"question": EXPLAIN, "type": "text", "options": [], "jobs": ["other"]}, {"job_id": "other"}) is None


@pytest.mark.parametrize("where, question, want", [
    ("Bangalore, India", "Will you require sponsorship to work for Acme in this role (e.g. U.S. F-1, H-1B, or other visa category)?", "No"),
    ("Austin, TX, United States", "Will you require sponsorship to work for Acme in this role (e.g. U.S. F-1, H-1B)?", "Yes"),
    ("Bangalore, India", "Will you require sponsorship to work in the United States (e.g. H-1B)?", "Yes"),
])
def test_a_visa_given_as_an_example_is_not_where_the_job_is(where, question, want):
    f = {"ref": "1", "label": question, "type": "select", "options": ["Yes", "No"], "required": True}
    assert match_form([f], Facts(values={"citizenship": "India"}, answers=[]), {"location": where}, auto=True)[0]["value"] == want


def test_an_identity_number_is_never_written_down():
    f = [{"ref": "1", "label": "Aadhaar number", "type": "text"}, {"ref": "2", "label": "Is your Aadhaar linked to your phone?", "type": "radio"}]
    ql.record(f, [{"ref": "1", "action": "fill", "value": "1234 5678 9012"}, {"ref": "2", "action": "fill", "value": "Yes"}], "https://x.com", job_id="j")
    ql.record_sent([{"question": "Aadhaar number", "value": "123456789012", "type": "text"}], "https://x.com", "j")
    assert [r["answer"] for r in rows()] == ['"(ID number, not kept)"', '"Yes"'] and "1234" not in str(rows())
