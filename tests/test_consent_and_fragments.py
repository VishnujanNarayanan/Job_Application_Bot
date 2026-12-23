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
