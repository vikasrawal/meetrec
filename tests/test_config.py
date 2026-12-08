from pathlib import Path

import pytest

from meetrec import config


def test_defaults():
    cfg = config.from_dict({})
    assert cfg.notes_file == Path("~/meetings/meetings.org").expanduser()
    assert cfg.notes_format == "org"
    assert cfg.asr_model_dir is None
    assert cfg.prompt_file is None
    assert cfg.llm_model == config.DEFAULT_MODEL
    assert cfg.bar_icon == "\U000F036C"


def test_user_values_merge_into_sections():
    cfg = config.from_dict({"audio": {"mic": "my-mic"}, "summarise": {"num_ctx": 8192}})
    assert cfg.mic == "my-mic"
    assert cfg.system == "default"  # untouched key keeps its default
    assert cfg.num_ctx == 8192


def test_old_org_file_key_is_accepted():
    cfg = config.from_dict({"org_file": "~/notes/x.org"})
    assert cfg.notes_file == Path("~/notes/x.org").expanduser()


@pytest.mark.parametrize("name,explicit,fmt", [
    ("a.md", None, "markdown"),
    ("a.markdown", None, "markdown"),
    ("a.org", None, "org"),
    ("a.txt", None, "org"),
    ("a.org", "markdown", "markdown"),
    ("a.md", "org", "org"),
])
def test_notes_format(name, explicit, fmt):
    assert config.notes_format_for(Path(name), explicit) == fmt


def test_bad_notes_format():
    with pytest.raises(ValueError):
        config.notes_format_for(Path("a.org"), "html")


def test_xdg_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "s"))
    assert config.config_path() == tmp_path / "c" / "meetrec" / "config.toml"
    assert config.state_dir() == tmp_path / "s" / "meetrec"


def test_load_without_file_uses_defaults(tmp_path):
    cfg = config.load(tmp_path / "missing.toml")
    assert cfg.meetings_dir == Path("~/meetings").expanduser()
