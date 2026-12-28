"""The order under test for step 2 of #443: own exact answer, the reading, then a rule that is about the question."""

import pytest

from tools.question_order import in_order


@pytest.mark.parametrize("own, rule, source, fact, read, want", [
    (True, "Yes", "learned:l1", "relatives", "No", ("Yes", "own")),          # the operator's own words beat a broad fact
    (False, "Yes", "fact:based_in_place", "lives_in", "No", ("No", "read")),
    (False, "a@b.c", "fact:email", "skill", None, (None, "stopped")),         # "Which email platforms have you used?"
    (False, "a@b.c", "fact:email", "email", None, ("a@b.c", "rule")),
    (False, "Pune", "fact:city", "location", None, ("Pune", "rule")),
    (False, None, None, "other", None, (None, "nobody")),
])
def test_the_order(own, rule, source, fact, read, want):
    assert in_order(own, rule, source, "text", fact, read) == want
