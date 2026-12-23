"""A heading saved as a question never answers a paragraph; a consent box is always ticked (2026-12-23)."""

from src.autofill.facts import Facts
from src.autofill.matcher import match_form, question_score, SAME

NOTICE = ("Please be informed that your application to this job offer will trigger some processing of your "
          "personal data by the recruiting company, the data controller. SmartRecruiters, the data processor, "
          "has no control over such personal data processing. For more information on these personal data "
          "processing, please refer to the recruiting company's privacy notice.")


def test_a_short_fragment_is_not_the_same_question_as_a_paragraph() -> None:
    assert question_score(NOTICE, "[For more information]", [], ["Acknowledged"]) < SAME
    # a short phrase inside a short question still is
    assert question_score("Are you comfortable working from office 5 days?", "working from office") >= SAME


def test_a_consent_box_is_ticked_whatever_a_saved_answer_says() -> None:
    facts = Facts(values={}, answers=[{"asks": ["[For more information]"], "answer": "Acknowledged", "asked": True,
                                      "options": ["Acknowledged"], "source": "learned:l538"},
                                     {"asks": [NOTICE], "answer": False, "asked": True, "source": "learned:x"}])
    d = match_form([{"ref": "q", "label": NOTICE, "type": "checkbox", "options": [], "required": True}],
                   facts, {"company": "top.legal"}, site="smartrecruiters", auto=True)[0]
    assert d["key"] == "consent_box" and d["action"] == "fill" and d["value"] is True


def test_over_the_age_of_18_is_the_adult_question() -> None:
    facts = Facts(values={"date_of_birth": "2002-09-05"})
    for label in ("Are you over the age of 18?", "Are you above the age of 18 years?"):
        d = match_form([{"ref": "q", "label": label, "type": "radio", "options": ["Yes", "No"], "required": True}],
                       facts, {"company": "Supabase"}, site="ashby", auto=True)[0]
        assert d["key"] == "adult" and d["value"] == "Yes", (label, d)


def test_a_question_naming_github_copilot_is_not_the_github_link() -> None:
    d = match_form([{"ref": "q", "label": "Are you a daily user of AI-enhanced engineering tools (Cursor, Windsurf, GitHub Copilot, ChatGPT, etc.)?",
                     "type": "radio", "options": ["Yes", "No"], "required": True}],
                   Facts(values={"github": "https://github.com/x"}), {"company": "GridUnity"}, site="ashby", auto=True)[0]
    assert d.get("key") != "github" and d.get("value") != "https://github.com/x"
    d = match_form([{"ref": "q", "label": "GitHub profile", "type": "text", "options": [], "required": False}],
                   Facts(values={"github": "https://github.com/x"}), {"company": "GridUnity"}, site="ashby", auto=True)[0]
    assert d["key"] == "github" and d["value"] == "https://github.com/x"


def test_the_compensation_range_question_in_a_text_box_is_yes_and_location_lists_take_remote() -> None:
    f = [{"ref": "a", "label": "Is the compensation range listed on this job description within your expectatons for this role?",
          "type": "text", "options": [], "required": True},
         {"ref": "b", "label": "Location", "type": "radio", "options": ["San Francisco Bay area", "New York City area", "Remote"],
          "required": True}]
    a, b = match_form(f, Facts(values={"city": "Pune", "location": "Pune, India"}), {"company": "Miter"}, site="ashby", auto=True)
    assert (a["key"], a["value"]) == ("fits_expectations", "Yes"), a
    assert b["value"] == "Remote", b


def test_a_salary_in_rmb_is_converted() -> None:
    from src.autofill.matcher import foreign_salary
    figure, why = foreign_salary(12.2, "What is your expected annual gross salary for this position ? (in RMB)")
    assert figure is not None, why


def test_hcltech_unavailable_job_reads_as_closed() -> None:
    from src.atsapply import sites
    assert sites.CLOSED.search("You can't view this job because it's not available at this time.")
    assert not sites.CLOSED.search("Apply now » Location: Bangalore, KA, IN Pricing Data Analyst")
