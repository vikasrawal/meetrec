"""macOS code paths, simulated on any OS by setting osdep.IS_MAC."""
import os
import types

import pytest

from meetrec import audio, cli, config, osdep, status

AVF = """[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] [1] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] MacBook Pro Microphone
[AVFoundation indev @ 0x1] [1] BlackHole 2ch
[AVFoundation indev @ 0x1] [2] Jabra Evolve2 65 (USB)
: Input/output error
"""


@pytest.fixture
def mac(monkeypatch, tmp_path):
    monkeypatch.setattr(osdep, "IS_MAC", True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(osdep.subprocess, "run",
                        lambda *a, **k: types.SimpleNamespace(stderr=AVF, stdout="", returncode=1))


def test_parse_avfoundation():
    assert osdep.parse_avfoundation_devices(AVF) == [
        "MacBook Pro Microphone", "BlackHole 2ch", "Jabra Evolve2 65 (USB)"]


def test_mac_devices(mac):
    names = [n for n, _ in audio.list_sources()]
    assert names == ["MacBook Pro Microphone", "BlackHole 2ch", "Jabra Evolve2 65 (USB)"]
    assert audio.is_system_source("BlackHole 2ch")
    assert not audio.is_system_source("Jabra Evolve2 65 (USB)")
    assert audio.resolve_mic("default") == "default"
    assert audio.resolve_system("default") == "BlackHole 2ch"
    mic, system, warnings = audio.choose_devices(config.from_dict({}))
    assert (mic, system, warnings) == ("default", "BlackHole 2ch", [])


def test_mac_without_blackhole(mac, monkeypatch):
    no_bh = AVF.replace("[1] BlackHole 2ch", "[1] Other Mic")
    monkeypatch.setattr(osdep.subprocess, "run",
                        lambda *a, **k: types.SimpleNamespace(stderr=no_bh, stdout="", returncode=1))
    mic, system, warnings = audio.choose_devices(config.from_dict({}))
    assert system is None and "BlackHole" in warnings[0]


def test_ffmpeg_inputs(mac):
    cmd = audio.Recorder("/x/a.wav", "default", "BlackHole 2ch")._cmd()
    assert cmd[6:10] == ["-f", "avfoundation", "-i", ":default"]
    assert cmd[10:14] == ["-f", "avfoundation", "-i", ":BlackHole 2ch"]


def test_linux_ffmpeg_inputs_unchanged(monkeypatch):
    monkeypatch.setattr(osdep, "IS_MAC", False)
    cmd = audio.Recorder("/x/a.wav", "m", "s.monitor")._cmd()
    assert cmd[6:10] == ["-f", "pulse", "-i", "m"]
    assert cmd[10:14] == ["-f", "pulse", "-i", "s.monitor"]


def test_osascript_commands(mac):
    n = osdep.notify_cmd('Say "hi"', "body")
    assert n[0] == "osascript" and n[-2:] == ['Say "hi"', "body"]
    cmd, stdin = osdep.menu_cmd("Microphone", ["✓ Default", '   Mic "A"'])
    assert cmd[0] == "osascript" and cmd[-3:] == ["Microphone", "✓ Default", '   Mic "A"']
    assert stdin is None


def test_pid_alive():
    assert status.pid_alive(os.getpid())
    assert not status.pid_alive(None) and not status.pid_alive(0)
    assert not status.pid_alive(2 ** 22 + 12345)


def test_toggle_mac_starts_detached(mac, monkeypatch, tmp_path):
    calls = []

    class FakePopen:
        def __init__(self, cmd, **kw):
            calls.append((cmd, kw))
    monkeypatch.setattr(cli.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(cli, "MAC_LOG", tmp_path / "logs" / "record.log")
    args = types.SimpleNamespace(notes=None, no_summary=True, delete_files=False, language=None)
    assert cli.cmd_toggle(config.from_dict({}), args) == 0
    cmd, kw = calls[0]
    assert cmd[1:] == ["-m", "meetrec.cli", "record", "--no-summary"]
    assert kw["start_new_session"] is True
    assert (tmp_path / "logs" / "record.log").exists()


def test_toggle_mac_stops_with_sigint(mac, monkeypatch):
    status.write("recording", name="x", start_ts=0, pid=os.getpid())
    sent = []
    monkeypatch.setattr(cli.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr(status, "pid_alive", lambda pid: True)
    args = types.SimpleNamespace(notes=None, no_summary=False, delete_files=False, language=None)
    assert cli.cmd_toggle(config.from_dict({}), args) == 0
    assert sent == [(os.getpid(), cli.signal.SIGINT)]


@pytest.mark.parametrize("style", ["full", "discreet"])
def test_swiftbar(mac, style):
    cfg = config.from_dict({"notes_file": "/n/notes.org", "statusbar": {"style": style}})
    idle = status.swiftbar_text(cfg, {"state": "idle"}, "/bin/meetrec").splitlines()
    assert idle[0] == f"* | sfimage=mic color={cfg.bar_idle} sfcolor={cfg.bar_idle}"
    assert idle[1] == "---"
    assert idle[2].startswith('Start recording | bash="/bin/meetrec"') and "param1=toggle" in idle[2]
    assert any("param1=pick" in l for l in idle)
    assert any('param1="/n/notes.org"' in l for l in idle)
    rec = status.swiftbar_text(cfg, {"state": "recording", "start_ts": 0}, "/bin/meetrec")
    first = rec.splitlines()[0]
    assert "sfimage=mic.fill" in first and ("●" in first) == (style == "full")
    assert "Stop recording" in rec
    proc = status.swiftbar_text(cfg, {"state": "processing"}, "/bin/meetrec")
    assert ("summarising" in proc.splitlines()[0]) == (style == "full")
    assert "param1=toggle" not in proc
