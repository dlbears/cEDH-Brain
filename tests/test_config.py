import pytest

from cedh_brain import config


@pytest.fixture(autouse=True)
def no_key_in_the_environment(monkeypatch):
    monkeypatch.delenv("TOPDECK_API_KEY", raising=False)


def test_load_secret_reads_the_value(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("# comment\nTOPDECK_API_KEY=abc123\n")
    monkeypatch.setattr(config, "SECRETS_FILE", secrets)
    assert config.load_secret("TOPDECK_API_KEY") == "abc123"


def test_a_missing_secret_names_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "secrets.env")
    with pytest.raises(RuntimeError, match="secrets.env"):
        config.load_secret("TOPDECK_API_KEY")


def test_a_missing_secrets_file_says_what_is_missing_and_how_to_set_it(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    monkeypatch.setattr(config, "SECRETS_FILE", secrets)
    with pytest.raises(config.MissingSecret) as raised:
        config.load_secret("TOPDECK_API_KEY")
    message = str(raised.value)
    assert message.startswith(f"TOPDECK_API_KEY is not set: it is not in the environment and there is no secrets file at {secrets}.")
    assert f"add the line TOPDECK_API_KEY=<key> to {secrets}" in message
    assert "set the TOPDECK_API_KEY environment variable" in message
    assert "topdeck.gg/developers" in message


def test_a_secrets_file_without_the_name_says_so(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("OTHER=1\n")
    monkeypatch.setattr(config, "SECRETS_FILE", secrets)
    with pytest.raises(config.MissingSecret) as raised:
        config.load_secret("TOPDECK_API_KEY")
    assert str(raised.value).startswith(f"TOPDECK_API_KEY is not set in the environment or in {secrets}.")
    assert f"add the line TOPDECK_API_KEY=<key> to {secrets}" in str(raised.value)


def test_an_empty_value_counts_as_not_set(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("TOPDECK_API_KEY=   \n")
    monkeypatch.setattr(config, "SECRETS_FILE", secrets)
    monkeypatch.setenv("TOPDECK_API_KEY", "  ")
    with pytest.raises(config.MissingSecret):
        config.load_secret("TOPDECK_API_KEY")


def test_the_environment_supplies_the_secret_and_wins_over_the_file(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("TOPDECK_API_KEY=from-file\n")
    monkeypatch.setattr(config, "SECRETS_FILE", secrets)
    monkeypatch.setenv("TOPDECK_API_KEY", " from-env ")
    assert config.load_secret("TOPDECK_API_KEY") == "from-env"
    assert config.load_secret("TOPDECK_API_KEY", environ={}) == "from-file"


def test_the_environment_alone_is_enough(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "no-such-file.env")
    assert config.load_secret("TOPDECK_API_KEY", environ={"TOPDECK_API_KEY": "k"}) == "k"


def test_a_secret_other_than_the_topdeck_key_names_no_source(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "secrets.env")
    with pytest.raises(config.MissingSecret) as raised:
        config.load_secret("OTHER_KEY", environ={})
    assert "topdeck.gg" not in str(raised.value) and "OTHER_KEY=<key>" in str(raised.value)


def test_the_missing_snapshot_message_says_what_is_missing_and_how_to_get_it(tmp_path):
    path = tmp_path / "topdeck" / "snapshot.jsonl.gz"
    lines = config.NO_SNAPSHOT.format(path=path).splitlines()
    assert lines[0] == f"no snapshot at {path}; run scripts/topdeck_fetch.py first"
    rest = "\n".join(lines[1:])
    assert "What is missing: the saved TopDeck.gg tournament data" in rest
    assert "TOPDECK_API_KEY=<key>" in rest and str(config.SECRETS_FILE) in rest and "topdeck.gg/developers" in rest
    assert "uv run scripts/topdeck_fetch.py" in rest
    assert "README.md" in rest and config.SAMPLE_SNAPSHOT in rest


def test_the_sample_snapshot_the_message_names_exists():
    assert (config.PROJECT_ROOT / config.SAMPLE_SNAPSHOT).is_file()


def test_snapshot_path_is_under_the_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path))
    assert config.snapshot_path() == tmp_path / "topdeck" / "snapshot.jsonl.gz"


def test_decks_dir_is_under_the_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path))
    assert config.decks_dir() == tmp_path / "decks"


def test_suggestions_dir_is_under_the_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CEDH_BRAIN_DATA", str(tmp_path))
    assert config.suggestions_dir() == tmp_path / "suggestions"
