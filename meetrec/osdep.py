"""Operating-system specific bits: audio devices, notifications, menus.

Linux uses PipeWire/PulseAudio (pactl, ffmpeg -f pulse), notify-send and
rofi/dmenu. macOS (experimental) uses AVFoundation (ffmpeg -f avfoundation),
a loopback device such as BlackHole for system audio, and osascript.
"""
import re
import shutil
import subprocess
import sys

IS_MAC = sys.platform == "darwin"

# Loopback drivers that carry system audio on macOS.
MAC_LOOPBACK = ("blackhole", "loopback", "soundflower")


# ------------------------------------------------------------------ Linux
def _pactl(*args) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def _linux_sources() -> list[tuple[str, str]]:
    out, name = [], None
    for line in _pactl("list", "sources").splitlines():
        line = line.strip()
        if line.startswith("Name:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("Description:") and name:
            out.append((name, line.split(":", 1)[1].strip()))
            name = None
    return out


# ------------------------------------------------------------------ macOS
_AVF_LINE = re.compile(r"\]\s*\[(\d+)\]\s*(.+?)\s*$")


def parse_avfoundation_devices(stderr: str) -> list[str]:
    """Audio device names from `ffmpeg -f avfoundation -list_devices true -i ""`."""
    names, in_audio = [], False
    for line in stderr.splitlines():
        if "AVFoundation audio devices" in line:
            in_audio = True
            continue
        if "AVFoundation video devices" in line:
            in_audio = False
            continue
        if in_audio:
            m = _AVF_LINE.search(line)
            if m:
                names.append(m.group(2))
    return names


def _mac_sources() -> list[tuple[str, str]]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation",
                        "-list_devices", "true", "-i", ""],
                       capture_output=True, text=True)
    return [(n, n) for n in parse_avfoundation_devices(r.stderr)]


def _mac_loopback(sources) -> str | None:
    for name, _ in sources:
        if is_system_source(name):
            return name
    return None


# ------------------------------------------------------------- interface
def list_sources() -> list[tuple[str, str]]:
    """[(name, description)] of the audio inputs meetrec can record."""
    return _mac_sources() if IS_MAC else _linux_sources()


def is_system_source(name: str) -> bool:
    """Whether a source carries system audio (output monitor / loopback)."""
    if IS_MAC:
        low = name.lower()
        return any(w in low for w in MAC_LOOPBACK)
    return name.endswith(".monitor")


def resolve_mic(spec: str) -> str:
    if spec != "default":
        return spec
    return "default" if IS_MAC else _pactl("get-default-source")


def resolve_system(spec: str) -> str | None:
    """The system-audio source; None on macOS if no loopback device exists."""
    if spec != "default":
        return spec
    if IS_MAC:
        return _mac_loopback(_mac_sources())
    return _pactl("get-default-sink") + ".monitor"


def ffmpeg_input(device: str) -> list[str]:
    if IS_MAC:
        return ["-f", "avfoundation", "-i", f":{device}"]
    return ["-f", "pulse", "-i", device]


def ffmpeg_input_format() -> str:
    """The ffmpeg input device meetrec needs (for `meetrec setup`)."""
    return "avfoundation" if IS_MAC else "pulse"


# --------------------------------------------------------- notifications
_OSA_NOTIFY = ["-e", "on run argv",
               "-e", "display notification (item 2 of argv) with title \"meetrec\" "
                     "subtitle (item 1 of argv)",
               "-e", "end run"]


def notify_cmd(summary: str, body: str = "") -> list[str]:
    if IS_MAC:
        # Text goes in as arguments, so quotes in it need no escaping.
        return ["osascript", *_OSA_NOTIFY, summary, body]
    return ["notify-send", "-a", "meetrec", summary, body]


# ------------------------------------------------------------------ menus
_OSA_MENU = ["-e", "on run argv",
             "-e", "set r to choose from list (items 2 thru -1 of argv) "
                   "with prompt (item 1 of argv)",
             "-e", "if r is false then return \"\"",
             "-e", "return item 1 of r",
             "-e", "end run"]


def menu_cmd(prompt: str, labels: list[str]) -> tuple[list[str], str | None] | None:
    """(command, stdin) for a pick-one menu, or None if no menu tool exists."""
    if IS_MAC:
        return ["osascript", *_OSA_MENU, prompt, *labels], None
    if shutil.which("rofi"):
        return ["rofi", "-dmenu", "-i", "-no-custom", "-p", prompt], "\n".join(labels)
    if shutil.which("dmenu"):
        return ["dmenu", "-i", "-l", "15", "-p", prompt], "\n".join(labels)
    return None


MENU_HINT = "`meetrec pick` needs rofi or dmenu" if not IS_MAC else "osascript failed"
