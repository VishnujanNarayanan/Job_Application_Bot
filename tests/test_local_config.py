"""config.local.yaml over config.yaml, and how it travels to a GitHub run."""
import yaml

import src.config as C


def _files(tmp_path, monkeypatch, shared, local=None):
    p, q = tmp_path / "config.yaml", tmp_path / "config.local.yaml"
    p.write_text(yaml.safe_dump(shared))
    if local is not None:
        q.write_text(yaml.safe_dump(local))
    monkeypatch.setattr(C, "_CONFIG_PATH", p)
    monkeypatch.setattr(C, "LOCAL_CONFIG_PATH", q)
    monkeypatch.delenv("JOBBOT_NO_LOCAL_CONFIG", raising=False)
    return p


SHARED = {"operator": {"full_name": "Your Name", "years_experience": 0}, "aws": {"region": "r", "s3_bucket": ""},
          "scraper": {"terms": ["a", "b"]}}


def test_the_local_file_wins_key_by_key_and_replaces_lists(tmp_path, monkeypatch):
    p = _files(tmp_path, monkeypatch, SHARED, {"operator": {"full_name": "Asha Rao"}, "scraper": {"terms": ["c"]}})
    got = C.read_config(p)
    assert got["operator"] == {"full_name": "Asha Rao", "years_experience": 0}
    assert got["scraper"]["terms"] == ["c"] and got["aws"]["region"] == "r"


def test_without_a_local_file_the_shared_settings_stand(tmp_path, monkeypatch):
    assert C.read_config(_files(tmp_path, monkeypatch, SHARED)) == SHARED


def test_an_empty_bucket_is_read_from_the_environment(tmp_path, monkeypatch):
    p = _files(tmp_path, monkeypatch, SHARED)
    monkeypatch.setenv("AWS_S3_BUCKET", "from-env")
    assert C.Settings(p).aws.s3_bucket == "from-env"
    p = _files(tmp_path, monkeypatch, SHARED, {"aws": {"s3_bucket": "mine"}})
    assert C.Settings(p).aws.s3_bucket == "mine"


def test_the_shared_settings_never_apply_to_a_job():
    shared = yaml.safe_load((C.Path(C.__file__).parents[1] / "config" / "config.yaml").read_text(encoding="utf-8"))
    for bot in ("autoapply", "atsapply"):
        assert shared[bot]["enabled"] is False and shared[bot]["dry_run"] is True


def test_the_example_local_file_only_names_settings_that_exist():
    root = C.Path(C.__file__).parents[1] / "config"
    shared = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    local = yaml.safe_load((root / "config.local.example.yaml").read_text(encoding="utf-8"))

    def walk(a, b, path=""):
        for k, v in b.items():
            assert k in a, path + k
            if isinstance(v, dict) and isinstance(a[k], dict):
                walk(a[k], v, f"{path}{k}.")
    walk(shared, local)


def test_a_pull_keeps_the_local_settings_that_are_here(tmp_path, monkeypatch):
    from src.aws import iam_session
    from src.cli import assets

    got = []

    class S3:
        def download_file(self, bucket, key, path):
            got.append(key)
            C.Path(path).write_text("pulled")

    monkeypatch.setattr(iam_session, "get_session", lambda: type("S", (), {"client": lambda self, n: S3()})())
    monkeypatch.setattr(assets, "_ROOT", tmp_path)
    assert assets.pull() == 0
    assert "assets/config.local.yaml" in got
    (tmp_path / "config" / "config.local.yaml").write_text("mine")
    got.clear()
    assert assets.pull() == 0
    assert "assets/config.local.yaml" not in got
    assert (tmp_path / "config" / "config.local.yaml").read_text() == "mine"
