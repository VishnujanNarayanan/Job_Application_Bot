def test_the_adverts_skills_the_bullets_name_never_a_comparable_one(monkeypatch):
    from src.autoapply import drafts
    from src.scorer.keywords import canonical_key

    monkeypatch.setattr(drafts, "advert", lambda ids: "advert")
    monkeypatch.setattr(drafts, "_tools", lambda text, company="": ["Python", "GCS", "Docker", "python"])
    monkeypatch.setattr(drafts, "_bullet_keys", lambda: (frozenset({canonical_key("Python"), canonical_key("S3")}),
                                                         frozenset({canonical_key("Docker")})))
    assert drafts.proven_skills("j") == ["Python", "Docker"]
