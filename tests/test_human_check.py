"""Questions that keep bots out are left to a person (Blue Yonder's Workday, 2026-12-24)."""
import pytest

from src.atsapply.sites import HUMAN_CHECK


@pytest.mark.parametrize("q", ["To help us prevent automated submissions, please select the word 'human' from the list below",
                               "Please confirm you are human", "Prove you are not a robot"])
def test_a_human_check_is_known(q) -> None:
    assert HUMAN_CHECK.search(q)


@pytest.mark.parametrize("q", ["Have you built automated testing pipelines?", "Do you have Human Resources experience?",
                               "Describe how you prevent data loss", "Are you a robotics engineer?"])
def test_an_ordinary_question_is_not(q) -> None:
    assert not HUMAN_CHECK.search(q)
