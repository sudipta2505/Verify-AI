import os

import envfile


def test_env_file_sets_missing_values_only(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text('# keys\nBRAVE_API_KEY="abc 123"\nexport WIKIPEDIA_CONTACT=me@example.org\n'
                    "FACTCHECK_KEY=from-file\nnot a setting\n\n")
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("WIKIPEDIA_CONTACT", raising=False)
    monkeypatch.setenv("FACTCHECK_KEY", "from-shell")
    loaded = envfile.load(path)
    assert os.environ["BRAVE_API_KEY"] == "abc 123"
    assert os.environ["WIKIPEDIA_CONTACT"] == "me@example.org"
    assert os.environ["FACTCHECK_KEY"] == "from-shell"   # the real environment wins
    assert set(loaded) == {"BRAVE_API_KEY", "WIKIPEDIA_CONTACT"}


def test_missing_env_file_is_fine(tmp_path):
    assert envfile.load(tmp_path / "nope.env") == {}
