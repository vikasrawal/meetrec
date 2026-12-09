import datetime as dt
import os
from pathlib import Path

import pytest

from meetrec import config, pipeline, summarise
from meetrec.meeting import Meeting

START = dt.datetime(2026, 12, 9, 14, 30)
TRANSCRIPT = "[00:00] Hello there.\n[00:05] Second line.\n"


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(summarise, "summarise",
                        lambda cfg, text, want_title, log, language=None: ("Title", "**Summary**\nShort."))

    def make(delete_default=False, notes_name="notes.org", meta_extra=None, provider="none"):
        cfg = config.from_dict({
            "meetings_dir": str(tmp_path / "m"), "audio_dir": str(tmp_path / "a"),
            "notes_file": str(tmp_path / notes_name), "delete_files": delete_default,
            "summarise": {"provider": provider}})
        m = Meeting("2026-12-09_1430_meeting", cfg)
        m.dir.mkdir(parents=True, exist_ok=True)
        cfg.audio_dir.mkdir(parents=True, exist_ok=True)
        m.transcript_path.write_text(TRANSCRIPT)
        m.opus_path.write_bytes(b"OggS fake")
        m.update_meta(start=START.isoformat(), end=START.isoformat(), exported=False,
                      **(meta_extra or {}))
        return cfg, m
    return make


def gone(m):
    return not m.dir.exists() and not m.opus_path.exists()


def test_flag_deletes_and_drops_links(make):
    cfg, m = make()
    meta = pipeline.process(cfg, m, log=lambda s: None, delete_files=True)
    assert gone(m)
    text = cfg.notes_file.read_text()
    assert ":TRANSCRIPT:" not in text and ":AUDIO:" not in text
    assert ":MEETING_START:" in text and "[00:00] Hello there." in text
    assert meta["title"] == "Meeting 14:30"


def test_default_keeps_files_and_links(make):
    cfg, m = make()
    pipeline.process(cfg, m, log=lambda s: None)
    assert m.dir.exists() and m.opus_path.exists()
    text = cfg.notes_file.read_text()
    assert ":TRANSCRIPT:" in text and ":AUDIO:" in text


def test_config_default_and_markdown(make):
    cfg, m = make(delete_default=True, notes_name="notes.md")
    pipeline.process(cfg, m, log=lambda s: None)
    assert gone(m)
    text = cfg.notes_file.read_text()
    assert "**Transcript:**" not in text and "**Audio:**" not in text


def test_meeting_choice_beats_config(make):
    cfg, m = make(delete_default=True, meta_extra={"delete_files": False})
    pipeline.process(cfg, m, log=lambda s: None)
    assert m.dir.exists() and m.opus_path.exists()


def test_meta_flag_survives_rerun(make):
    cfg, m = make(meta_extra={"delete_files": True})
    pipeline.process(cfg, m, log=lambda s: None)
    assert gone(m)


def test_nothing_deleted_on_failure(make, tmp_path):
    cfg, m = make()
    bad = tmp_path / "ro"
    bad.mkdir()
    os.chmod(bad, 0o500)
    try:
        with pytest.raises(OSError):
            pipeline.process(cfg, m, Path(bad / "sub" / "notes.org"), log=lambda s: None,
                             delete_files=True)
    finally:
        os.chmod(bad, 0o700)
    assert m.dir.exists() and m.opus_path.exists()


def test_already_filed(make):
    cfg, m = make()
    pipeline.process(cfg, m, log=lambda s: None)
    # config default alone never deletes an already-filed meeting
    cfg2 = config.from_dict({**{k: str(v) for k, v in [("meetings_dir", cfg.meetings_dir),
                                                        ("audio_dir", cfg.audio_dir),
                                                        ("notes_file", cfg.notes_file)]},
                             "delete_files": True, "summarise": {"provider": "none"}})
    pipeline.process(cfg2, Meeting(m.name, cfg2), log=lambda s: None)
    assert m.dir.exists()
    logs = []
    pipeline.process(cfg, m, log=logs.append, delete_files=True)
    assert gone(m)
    assert any("still links" in l for l in logs)
    assert cfg.notes_file.read_text().count("* Meeting 14:30") == 1


def test_with_llm_summary(make):
    cfg, m = make(provider="ollama")
    pipeline.process(cfg, m, log=lambda s: None, delete_files=True)
    assert gone(m)
    assert "** Summary" in cfg.notes_file.read_text()


def test_safety_refuses_outside_paths(make, tmp_path):
    cfg, m = make()
    with pytest.raises(RuntimeError, match="refusing"):
        pipeline.delete_meeting_files(cfg, Meeting("../escape", cfg), log=lambda s: None)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / f"{m.name}.opus").write_bytes(b"x")
    os.symlink(outside / f"{m.name}.opus", cfg.audio_dir / "linked.opus")
    with pytest.raises(RuntimeError, match="refusing"):
        pipeline.delete_meeting_files(cfg, Meeting("linked", cfg), log=lambda s: None)
    assert (outside / f"{m.name}.opus").exists()
