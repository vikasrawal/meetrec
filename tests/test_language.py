"""Language of the minutes: the meeting's own, or a fixed one."""
import datetime as dt
import types

from meetrec import cli, config, pipeline, summarise
from meetrec.meeting import Meeting


def _capture(monkeypatch):
    sent = []
    monkeypatch.setattr(summarise, "_chat", lambda cfg, msgs, timeout=3600: sent.append(msgs) or "ok")
    return sent


def test_default_is_meeting_language(monkeypatch):
    sent = _capture(monkeypatch)
    cfg = config.from_dict({})
    assert cfg.summary_language == ""
    summarise.summarise(cfg, "hello", want_title=False, log=lambda *a: None)
    system, user = sent[0][0]["content"], sent[0][1]["content"]
    assert system.endswith("Write in the language of the meeting.")
    assert "in English." not in user


def test_fixed_language_from_config_and_argument(monkeypatch):
    sent = _capture(monkeypatch)
    cfg = config.from_dict({"summarise": {"language": "German"}})
    summarise.summarise(cfg, "hello", want_title=False, log=lambda *a: None)
    assert "Write the minutes in German" in sent[0][0]["content"]
    assert summarise.KEEP_LABELS in sent[0][1]["content"]
    summarise.summarise(cfg, "hello", want_title=False, log=lambda *a: None, language="French")
    assert "Write the minutes in French" in sent[1][0]["content"]
    summarise.summarise(cfg, "hello", want_title=False, log=lambda *a: None, language="")
    assert sent[2][0]["content"].endswith("Write in the language of the meeting.")


def test_chunks_use_language(monkeypatch):
    sent = _capture(monkeypatch)
    cfg = config.from_dict({"summarise": {"chunk_chars": 10, "language": "Hindi"}})
    summarise.summarise(cfg, "line one\nline two\nline three\n", want_title=False, log=lambda *a: None)
    assert len(sent) > 2 and all("Write the minutes in Hindi" in m[0]["content"] for m in sent)


def test_process_passes_meta_language(tmp_path, monkeypatch):
    cfg = config.from_dict({"notes_file": str(tmp_path / "n.org"),
                            "meetings_dir": str(tmp_path / "m"), "audio_dir": str(tmp_path / "a")})
    got = {}

    def fake(c, text, want_title, log, language=None):
        got["language"] = language
        return "T", "**Summary**\nok"
    monkeypatch.setattr(summarise, "summarise", fake)
    meeting = Meeting.new(cfg, "Lang", dt.datetime(2026, 12, 9, 9, 0).astimezone())
    meeting.update_meta(subject="Lang", start="2026-12-09T09:00:00+01:00", exported=False)
    meeting.transcript_path.write_text("[00:00] hello\n")
    pipeline.process(cfg, meeting, log=lambda *a: None, language="Spanish")
    assert got["language"] == "Spanish"
    assert meeting.read_meta()["language"] == "Spanish"


def test_toggle_forwards_language(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.osdep, "IS_MAC", False)
    monkeypatch.setattr(cli.status, "read", lambda: {"state": "idle"})
    monkeypatch.setattr(cli.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(cli.subprocess, "run",
                        lambda cmd, **k: calls.append(cmd) or types.SimpleNamespace(returncode=0))
    args = types.SimpleNamespace(notes=None, no_summary=False, delete_files=False, language="German")
    cli.cmd_toggle(config.from_dict({}), args)
    assert calls[0][-2:] == ["--language", "German"]


def test_flag_parsed(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    got = []
    monkeypatch.setattr(cli, "cmd_process", lambda cfg, args: got.append(args.language) or 0)
    assert cli.main(["process", "x", "--language", "German"]) == 0
    assert got == ["German"]
