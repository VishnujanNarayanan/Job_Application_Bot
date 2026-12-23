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


def test_a_saved_figure_never_fills_a_question_in_another_currency_or_period() -> None:
    from src.autofill.matcher import _operator_answer
    facts = Facts(values={}, answers=[{"id": "l88", "asks": ["What are your expectations?"], "answer": "700000",
                                       "type": "text"}])
    e, _ = _operator_answer("What are your financial expectations (monthly gross)? (in USD)", [], facts, "smartrecruiters")
    assert e is None
    e, _ = _operator_answer("What are your expectations?", [], facts, "smartrecruiters")
    assert e is not None


def test_notices_to_acknowledge_are_ticked_in_any_field_kind() -> None:
    f = Facts(values={})
    def one(label, ftype, options=(), required=True):
        return match_form([{"ref": "a", "label": label, "type": ftype, "options": list(options), "required": required}],
                          f, {"company": "EarnIn"}, site="greenhouse", auto=True)[0]
    d = one("A Note on AI in the Hiring Process: EarnIn may use Artificial Intelligence (AI)-powered tools", "combobox")
    assert (d["key"], d["value"]) == ("consent_box", "Yes")
    d = one("It is unlawful in Massachusetts to require or administer a lie detector test as a condition of employment.",
            "combobox", ["I acknowledge I received this notice", "I do not reside in Massachusetts"])
    assert d["value"] == "I acknowledge I received this notice"
    assert one("Upon offer of employment, a successful candidate will need to obtain a clear background check.",
               "checkbox")["value"] is True
    # a real choice stays a question
    assert one("I agree to the background check", "select", ["I agree", "I do not agree"])["key"] != "consent_box"
    assert one("Have you ever been subject to a background check?", "radio", ["Yes", "No"])["key"] != "consent_box"


def test_an_answer_rule_matches_its_keyword_in_a_long_question_and_honours_not() -> None:
    f = Facts(values={}, answers=[{"key": "criminal_record", "asks": ["convicted"], "not": ["if yes"], "answer": "No",
                                   "source": "answers:criminal_record", "options": [], "choose": ["No"]}])
    def one(label):
        return match_form([{"ref": "a", "label": label, "type": "radio", "options": ["Yes", "No"], "required": True}],
                          f, {"company": "x"}, site="greenhouse", auto=True)[0]
    assert one("Have you ever been convicted of a crime in any country?")["value"] == "No"
    assert one("If yes, were you convicted in the last 7 years?").get("value") != "No"


def test_the_resume_goes_in_one_upload_box_never_the_cover_letters() -> None:
    fields = [{"ref": "a", "label": "Resume/CV", "type": "file", "options": [], "required": True},
              {"ref": "b", "label": "Attach", "context": "Cover Letter", "type": "file", "options": [], "required": False}]
    a, b = match_form(fields, Facts(values={}), {"company": "x"}, site="greenhouse", auto=True)
    assert a["action"] == "resume" and b["action"] == "skip"
    fields = [{"ref": "a", "label": "Attach", "type": "file", "options": [], "required": True},
              {"ref": "b", "label": "Attach", "type": "file", "options": [], "required": False}]
    a, b = match_form(fields, Facts(values={}), {"company": "x"}, site="greenhouse", auto=True)
    assert (a["action"], b["action"]) == ("resume", "skip")


def test_a_required_compliance_notice_with_an_opt_out_gets_the_consent() -> None:
    f = Facts(values={})
    def one(label, options, required=True):
        return match_form([{"ref": "a", "label": label, "type": "combobox", "options": options, "required": required}],
                          f, {"company": "EarnIn"}, site="greenhouse", auto=True)[0]
    d = one("The interview may be recorded in various formats, including audio, video, and/or transcript.",
            ["I understand and provide consent.", "I do not consent to a recorded interview."])
    assert (d["key"], d["value"]) == ("consent_box", "I understand and provide consent.")
    d = one("A Note on AI in the Hiring Process: EarnIn may use Artificial Intelligence (AI)-powered tools.",
            ["I understand and provide consent.", "I do not consent to this type of AI use."])
    assert d["value"] == "I understand and provide consent."
    assert one("I agree to the background check", ["I agree", "I do not agree"])["key"] != "consent_box"
