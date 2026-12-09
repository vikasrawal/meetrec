import pytest

from meetrec import audio, config, pick, status

SOURCES = [
    ("mic.builtin", "Digital Microphone"),
    ("mic.usb", "USB Headset"),
    ("out.speaker.monitor", "Monitor of Speaker"),
    ("out.usb.monitor", "Monitor of USB Headset"),
]


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(audio, "resolve_mic", lambda s: "mic.builtin" if s == "default" else s)
    monkeypatch.setattr(audio, "resolve_system",
                        lambda s: "out.speaker.monitor" if s == "default" else s)
    monkeypatch.setattr(audio, "list_sources", lambda: SOURCES)
    return config.from_dict({})


def test_choice_roundtrip(env):
    assert audio.load_choice() == {"mic": None, "system": None}
    assert audio.uses_default()
    audio.save_choice("mic.usb", None)
    assert audio.load_choice() == {"mic": "mic.usb", "system": None}
    assert not audio.uses_default()


def test_precedence(env):
    assert audio.choose_devices(env) == ("mic.builtin", "out.speaker.monitor", [])
    audio.save_choice("mic.usb", "out.usb.monitor")
    assert audio.choose_devices(env) == ("mic.usb", "out.usb.monitor", [])
    # explicit arguments beat the saved choice
    assert audio.choose_devices(env, mic="mic.x", system="out.x.monitor")[:2] == \
        ("mic.x", "out.x.monitor")
    assert audio.choose_devices(env, want_system=False)[1] is None


def test_missing_device_falls_back(env):
    audio.save_choice("mic.gone", "out.usb.monitor")
    mic, system, warnings = audio.choose_devices(env)
    assert (mic, system) == ("mic.builtin", "out.usb.monitor")
    assert len(warnings) == 1 and "mic.gone" in warnings[0]
    assert audio.load_choice()["mic"] == "mic.gone"  # kept for when it returns


def test_marker(env):
    cfg = config.from_dict({"statusbar": {"icon": "I", "idle_color": "#111111"}})
    idle = {"state": "idle"}
    assert status.polybar_text(cfg, idle) == "%{F#111111}I%{F#888888}*%{F-}"
    audio.save_choice(None, "out.usb.monitor")
    assert status.polybar_text(cfg, idle) == "%{F#111111}I%{F#e0a040}+%{F-}"


def test_menu_entries():
    devs = [("out.a.monitor", "Monitor of Speaker"), ("out.b.monitor", "Monitor of HDMI"),
            ("out.c.monitor", "Monitor of HDMI")]
    e = pick.menu_entries(devs, "out.a.monitor")
    assert e[0] == ("   " + pick.DEFAULT_LABEL, None)
    assert e[1] == ("✓ Speaker", "out.a.monitor")
    assert e[2] == ("   HDMI (out.b.monitor)", "out.b.monitor")  # duplicates disambiguated
    assert pick.menu_entries(devs, None)[0][0].startswith("✓ ")


def test_pick_menu_selection(env, monkeypatch):
    replies = iter(["   USB Headset", ""])  # choose USB mic, Esc on output

    class R:
        def __init__(self, out):
            self.stdout, self.returncode = out, 0 if out else 1

    monkeypatch.setattr(pick, "_menu_cmd", lambda p, labels: (["menu"], ""))
    monkeypatch.setattr(pick.subprocess, "run", lambda *a, **k: R(next(replies)))
    monkeypatch.setattr(pick, "notify", lambda *a: None)
    audio.save_choice(None, "out.usb.monitor")
    assert pick.run() == 0
    assert audio.load_choice() == {"mic": "mic.usb", "system": "out.usb.monitor"}
    pick.run(reset=True)
    assert audio.uses_default()
