"""Glossary (for the LLM) and corrections (for the transcript)."""
import datetime as dt

from meetrec import config, pipeline, summarise, vocab
from meetrec.meeting import Meeting


def _cfg(tmp_path, glossary=None, corrections=None):
    if glossary is not None:
        (tmp_path / "glossary.txt").write_text(glossary)
    if corrections is not None:
        (tmp_path / "corrections.txt").write_text(corrections)
    return config.from_dict({
        "notes_file": str(tmp_path / "n.org"), "meetings_dir": str(tmp_path / "m"),
        "audio_dir": str(tmp_path / "a"),
        "summarise": {"glossary_file": str(tmp_path / "glossary.txt")},
        "transcribe": {"corrections_file": str(tmp_path / "corrections.txt")}})


def test_default_paths_in_config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    c = config.from_dict({})
    assert c.glossary_file == tmp_path / "meetrec" / "glossary.txt"
    assert c.corrections_file == tmp_path / "meetrec" / "corrections.txt"
    assert vocab.glossary(c) == [] and vocab.corrections(c) == []


def test_parsing(tmp_path):
    warnings = []
    c = _cfg(tmp_path, glossary="# people\nVikas Rawal\n\n  NABARD  \nC# developers\n",
             corrections="# fixes\nVicus => Vikas\nbroken line\n => nothing\npee  LFS=>PLFS\n")
    assert vocab.glossary(c) == ["Vikas Rawal", "NABARD", "C# developers"]
    assert vocab.corrections(c, warn=warnings.append) == [("Vicus", "Vikas"), ("pee  LFS", "PLFS")]
    assert len(warnings) == 2


def test_apply():
    pairs = [("Vicus", "Vikas"), ("pee LFS", "PLFS"), ("ten", "TEN")]
    text = "[00:05] vicus said VICUS, not Vicuses.\n[01:10] The pee   lfs data\n[10:00] ten"
    out, n = vocab.apply(text, pairs)
    assert out == "[00:05] Vikas said Vikas, not Vicuses.\n[01:10] The PLFS data\n[10:00] TEN"
    assert n == 4
    assert vocab.apply(text, []) == (text, 0)


def _meeting(cfg, text):
    m = Meeting.new(cfg, "Vocab", dt.datetime(2026, 12, 9, 9, 0).astimezone())
    m.update_meta(subject="Vocab", start="2026-12-09T09:00:00+01:00", exported=False)
    m.transcript_path.write_text(text)
    return m


def test_correct_transcript_keeps_raw_and_reapplies(tmp_path):
    c = _cfg(tmp_path, corrections="Vicus => Vikas\n")
    m = _meeting(c, "[00:00] Vicus and Deepak\n")
    assert pipeline.correct_transcript(c, m, log=lambda *a: None) == 1
    raw = pipeline.raw_transcript_path(m)
    assert m.transcript_path.read_text() == "[00:00] Vikas and Deepak\n"
    assert raw.read_text() == "[00:00] Vicus and Deepak\n"
    # A correction added later is applied from the raw copy.
    (tmp_path / "corrections.txt").write_text("Vicus => Vikas\nDeepak => Dipak\n")
    pipeline.correct_transcript(c, m, log=lambda *a: None)
    assert m.transcript_path.read_text() == "[00:00] Vikas and Dipak\n"
    assert raw.read_text() == "[00:00] Vicus and Deepak\n"


def test_no_corrections_file_changes_nothing(tmp_path):
    c = _cfg(tmp_path)
    m = _meeting(c, "[00:00] Vicus\n")
    assert pipeline.correct_transcript(c, m, log=lambda *a: None) == 0
    assert not pipeline.raw_transcript_path(m).exists()


def test_glossary_in_prompt(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(summarise, "_chat", lambda cfg, msgs, timeout=3600: sent.append(msgs) or "ok")
    summarise.summarise(_cfg(tmp_path), "x", want_title=False, log=lambda *a: None)
    assert "Use these spellings" not in sent[0][0]["content"]
    c = _cfg(tmp_path, glossary="Deepak Mehta\nNABARD\n")
    summarise.summarise(c, "x", want_title=False, log=lambda *a: None)
    assert "Use these spellings: Deepak Mehta; NABARD." in sent[1][0]["content"]
