import datetime as dt

from meetrec import config, summarise
from meetrec.meeting import Meeting, slugify
from meetrec.setup import _set_key, gpu_share


def test_slugify():
    assert slugify("Budget review: Q3/Q4!") == "budget-review-q3-q4"
    assert slugify("") == "meeting"
    assert slugify("x" * 100) == "x" * 40


def test_new_meeting_names_are_unique(tmp_path):
    cfg = config.from_dict({"meetings_dir": str(tmp_path / "m"),
                            "audio_dir": str(tmp_path / "a")})
    start = dt.datetime(2026, 12, 7, 9, 5)
    a = Meeting.new(cfg, "Sync", start)
    a.update_meta(start="x")
    b = Meeting.new(cfg, "Sync", start)
    assert a.name == "2026-12-07_0905_sync"
    assert b.name == "2026-12-07_0905_sync-2"
    assert a.wav_path == tmp_path / "a" / "2026-12-07_0905_sync.wav"


def test_chunks_split_at_lines():
    text = "".join(f"line {i}\n" for i in range(100))
    parts = summarise.chunks(text, 50)
    assert "".join(parts) == text
    assert all(len(p) <= 50 for p in parts)


def test_split_title():
    assert summarise.split_title("Title: Budget sync\n\n**Summary**\nx") == (
        "Budget sync", "**Summary**\nx")
    assert summarise.split_title("**Title:** \"Q3 plan\"\n**Summary**") == (
        "Q3 plan", "**Summary**")
    assert summarise.split_title("**Summary**\nx") == (None, "**Summary**\nx")


def test_prompt_file_replaces_format(tmp_path):
    p = tmp_path / "prompt.txt"
    p.write_text("Schreibe ein Protokoll.\n")
    cfg = config.from_dict({"summarise": {"prompt_file": str(p)}})
    assert summarise.minutes_format(cfg) == "Schreibe ein Protokoll."
    assert summarise.minutes_format(config.from_dict({})) == summarise.FORMAT


def test_setup_set_key_quotes_value():
    toml = _set_key(config.DEFAULT_TOML, "notes_file", "~/My Notes/m.md")
    cfg = config.from_dict(__import__("tomllib").loads(toml))
    assert cfg.notes_file.name == "m.md"
    assert cfg.notes_format == "markdown"


def test_gpu_share():
    ps = [{"name": "qwen3.5:4b", "size": 4000, "size_vram": 3000},
          {"name": "mine:latest", "size": 100, "size_vram": 0}]
    assert gpu_share(ps, "qwen3.5:4b") == 0.75
    assert gpu_share(ps, "mine") == 0.0
    assert gpu_share(ps, "other") is None
    assert gpu_share([{"name": "x:latest", "size": 0}], "x") is None
