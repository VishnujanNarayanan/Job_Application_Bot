from src.ats_pipeline import in_focus


def test_an_underscore_does_not_hide_a_title() -> None:
    assert in_focus("IN_Senior Associate_Databricks Senior Data Engineer_GCC_Advisory", [r"\bdata engineer\b"])
    assert not in_focus("Relationship_Manager", [r"\bdata engineer\b"])
