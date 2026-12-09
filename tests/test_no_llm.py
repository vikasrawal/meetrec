import datetime as dt
import json
import shutil
from pathlib import Path

import pytest

from meetrec import config, notes, pipeline, summarise
from meetrec.meeting import Meeting

TRANSCRIPT = """[00:00] Okay, let's start.
[00:08] Maria, the status please.
[00:15] We have eight of ten countries.
[01:02] Tom drafts the annex.
[01:10] Sure, by Friday.
[01:40] After a long pause, one more thing.
[1:00:05] Late remark.
"""


def test_paragraphs():
    paras = notes.transcript_paragraphs(TRANSCRIPT)
    assert paras == [
        "[00:00] Okay, let's start. Maria, the status please. We have eight of ten countries.",
        "[01:02] Tom drafts the annex. Sure, by Friday.",    # 60 s rule
        "[01:40] After a long pause, one more thing.",        # 30 s gap ≥ 20 s
        "[1:00:05] Late remark.",
    ]


def test_paragraphs_ignore_junk():
    assert notes.transcript_paragraphs("\nnot a segment\n[00:01] hi\n") == ["[00:01] hi"]


START = dt.datetime(2026, 12, 9, 14, 30)


@pytest.mark.parametrize("fmt", ["org", "markdown"])
def test_transcript_entry(fmt):
    entry = notes.build_entry(fmt, "Meeting 14:30", START, START, Path("/m/t.txt"),
                              None, None, TRANSCRIPT)
    lines = entry.splitlines()
    head = "** Transcript" if fmt == "org" else "### Transcript"
    assert head in lines
    i = lines.index(head)
    nxt = lines[i + 1] if fmt == "org" else lines[i + 2]
    assert nxt.startswith("[00:00] Okay, let's start.")
    assert "[01:02] Tom drafts the annex. Sure, by Friday." in lines


# ------------------------------------------------------------- pipeline
@pytest.fixture
def meeting(tmp_path, monkeypatch):
    cfg_dict = {"meetings_dir": str(tmp_path / "m"), "audio_dir": str(tmp_path / "a"),
                "notes_file": str(tmp_path / "notes.org")}

    def make(provider="ollama", meta_extra=None):
        cfg = config.from_dict({**cfg_dict, "summarise": {"provider": provider}})
        m = Meeting("2026-12-09_1430_meeting", cfg)
        m.dir.mkdir(parents=True, exist_ok=True)
        m.transcript_path.write_text(TRANSCRIPT)
        m.update_meta(start=START.isoformat(), end=START.isoformat(), exported=False,
                      **(meta_extra or {}))
        return cfg, m

    calls = []

    def fake_summarise(cfg, text, want_title, log, language=None):
        calls.append(text)
        return "LLM title", "**Summary**\nShort."
    monkeypatch.setattr(summarise, "summarise", fake_summarise)
    return make, calls


needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")


def test_provider_none(meeting):
    make, calls = meeting
    cfg, m = make("none")
    meta = pipeline.process(cfg, m, log=lambda s: None)
    text = cfg.notes_file.read_text()
    assert calls == []
    assert text.startswith("* Meeting 14:30\n")
    assert "** Transcript" in text and "[01:02] Tom drafts the annex." in text
    assert not m.summary_path.exists()
    assert meta["title"] == "Meeting 14:30"


def test_flag_is_remembered(meeting):
    make, calls = meeting
    cfg, m = make("ollama", {"subject": "Price report"})
    pipeline.process(cfg, m, log=lambda s: None, summary=False)
    assert calls == []
    assert json.loads(m.meta_path.read_text())["summary"] is False
    assert cfg.notes_file.read_text().startswith("* Price report\n")


def test_meta_opt_out_without_flag(meeting):
    make, calls = meeting
    cfg, m = make("ollama", {"summary": False})
    pipeline.process(cfg, m, log=lambda s: None)
    assert calls == []


@needs_pandoc
def test_llm_still_used_by_default(meeting):
    make, calls = meeting
    cfg, m = make("ollama")
    pipeline.process(cfg, m, log=lambda s: None)
    assert len(calls) == 1
    text = cfg.notes_file.read_text()
    assert text.startswith("* LLM title\n") and "** Summary" in text
