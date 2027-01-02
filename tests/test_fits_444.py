"""The second look at new questions: what it asks, what it keeps, what it never tells (#444)."""
import pytest

from src.atsapply.forms.answers import Answers
from src.autofill import fits
from src.autofill.facts import Facts

FACTS = Facts(values={"notice_days": 15, "country": "India"}, answers=[])


@pytest.fixture(autouse=True)
def kept(tmp_path, monkeypatch):
    monkeypatch.setattr(fits, "KEPT", tmp_path / "fits.json")


def judge(*wrong):
    texts = []

    def ask(text):
        texts.append(text)
        items = text.split("ITEM ")[1:]
        return [fits.Verdict(n=int(t.split("\n")[0]), fits=not any(w in t for w in wrong), why="about something else") for t in items]
    ask.texts = texts
    return ask


def item(question, answer, **more):
    return {"question": question, "answer": answer, **more}


def test_one_request_for_all_new_questions_and_each_is_looked_at_once():
    ask = judge("Other Job Board")
    items = [item("Name of the Other Job Board", "Asha Rao", fact="full_name"), item("Why do you want to move?", "To work with data"), item("First Name", "Asha")]
    assert fits.second_look(items, FACTS, ask) == {0: "about something else"} and len(ask.texts) == 1
    assert fits.second_look(items, FACTS, ask) == {0: "about something else"} and len(ask.texts) == 1  # its word is kept
    assert "First Name" not in ask.texts[0] and "15 days" in ask.texts[0]


def test_private_values_never_leave():
    ask = judge()
    fits.second_look([item("Name of the Other Job Board", "Asha Rao", fact="fact:full_name"), item("What do you expect to earn as salary?", "1234567"), item("How may we reach you?", "asha@example.com or +91 90000 00001"),
                      item("Permanent address in full", "1 Test Road"), item("What is your race?", "Asian"), item("Your Aadhaar or PAN?", "ABCDE1234F")], FACTS, ask)
    for secret in ("Asha Rao", "1234567", "asha@example", "90000", "Test Road", "Asian", "1234F"):
        assert secret not in ask.texts[0]
    assert "own full name" in ask.texts[0] and "#######" in ask.texts[0]


def test_without_an_ai_the_answers_stay_and_nothing_is_kept():
    def down(text):
        raise RuntimeError("no AI")
    assert fits.second_look([item("Name of the Other Job Board", "Asha Rao")], FACTS, down) == {} and not fits.KEPT.exists()


@pytest.mark.parametrize("title, asked", [("Work Experience", 0), ("Employment History", 0), ("Education", 0), ("Work and Education History", 0), ("Government or Regulatory Entity Experience", 1), ("Publications", 1)])
def test_a_heading_out_of_the_ordinary_is_asked_about(title, asked):
    ask = judge("Government", "Publications")
    assert fits.belongs(title, "work", FACTS, ask) is (not asked) and len(ask.texts) == asked


def filler(look, ai=lambda asks: None, **rules):
    return Answers(lambda fields: [{"ref": f["ref"], "action": "fill", "value": rules[f["label"]]} if f["label"] in rules else {"ref": f["ref"], "action": "unknown"} for f in fields], ai, pause=lambda s: None, look=look)


def test_an_answer_that_does_not_fit_goes_to_the_ai_or_stays_out():
    def ai(asks):
        for a in asks:
            a["ai_answer"] = "Company website"
    look = lambda items: {i: "about something else" for i, x in enumerate(items) if x["answer"] == "Asha Rao"}
    a = filler(look, ai, **{"Name of board": "Asha Rao", "Nickname of board": "Asha Rao", "Tools": "SQL"})
    a.fetch([("Name of board", "text", [], {"must": True}), ("Nickname of board", "text", [], {"must": False}), ("Tools", "text", [], {"must": True})])
    assert [a(q, "text", [], {"must": m}) for q, m in (("Name of board", True), ("Nickname of board", False), ("Tools", True))] == ["Company website", None, "SQL"]
    assert "about something else" in a.how["Name of board"]


def test_the_ais_own_answer_is_looked_at_too_and_the_operator_told_why():
    def ai(asks):
        asks[0]["ai_answer"] = "Reject"
    a = filler(lambda items: {0: "the rules accept declarations"} if items[0]["answer"] == "Reject" else {}, ai)
    assert a("Declaration", "text", [], {"must": True}) is None and a.left[0]["why"] == "the rules accept declarations"


def test_a_look_that_fails_changes_nothing():
    assert filler(lambda items: 1 / 0, Tools="SQL")("Tools", "text", [], {"must": True}) == "SQL"


def test_an_answer_far_down_a_long_list_is_shown_as_one_of_its_options(tmp_path, monkeypatch):
    """ "Kerala" was called no option of the list, which was cut off before it (2027-01-01)."""
    monkeypatch.setattr(fits, "KEPT", tmp_path / "fits.json")
    told = []
    fits.second_look([{"question": "Region you grew up in", "answer": "Region 40", "options": [f"Region {n}" for n in range(60)]}], FACTS, lambda text: told.append(text) or [])
    assert "OPTIONS: Region 40 |" in told[0] and "more" in told[0]


def test_a_plain_box_with_two_names_is_plain():
    asked = []
    fits.second_look([{"question": "State/Province", "answer": "Kerala"}], FACTS, lambda text: asked.append(text) or [])
    assert not asked
