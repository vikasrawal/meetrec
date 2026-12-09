"""`meetrec pick`: choose the recording devices from a menu.

rofi or dmenu on Linux, a "choose from list" dialog on macOS.
"""
import subprocess

from . import audio, osdep, status
from .pipeline import notify

DEFAULT_LABEL = "Default (follow system)"


def short(desc: str) -> str:
    return desc.removeprefix("Monitor of ").strip()


def menu_entries(devices: list[tuple[str, str]], current: str | None):
    """[(label, value)] for a menu; value None means default. ✓ marks `current`."""
    seen = {}
    for _, desc in devices:
        seen[short(desc)] = seen.get(short(desc), 0) + 1
    entries = [(DEFAULT_LABEL, None)]
    for name, desc in devices:
        label = short(desc)
        if seen[label] > 1:  # two devices with the same description
            label = f"{label} ({name})"
        entries.append((label, name))
    return [(("✓ " if value == current else "   ") + label, value)
            for label, value in entries]


def _menu_cmd(prompt: str, labels: list[str]):
    return osdep.menu_cmd(prompt, labels)


def ask(prompt: str, entries) -> tuple[bool, str | None]:
    """Show a menu. Returns (chosen, value); chosen is False on Esc/Cancel."""
    spec = _menu_cmd(prompt, [label for label, _ in entries])
    if spec is None:
        raise RuntimeError(osdep.MENU_HINT)
    cmd, stdin = spec
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    sel = r.stdout.rstrip("\n")
    if r.returncode != 0 or not sel:
        return False, None
    for label, value in entries:
        if label == sel:
            return True, value
    return False, None


def run(reset: bool = False) -> int:
    choice = audio.load_choice()
    sources = audio.list_sources()
    if reset:
        mic, system = None, None
    else:
        mics = [(n, d) for n, d in sources if not audio.is_system_source(n)]
        mons = [(n, d) for n, d in sources if audio.is_system_source(n)]
        ok, value = ask("Microphone", menu_entries(mics, choice["mic"]))
        mic = value if ok else choice["mic"]
        ok, value = ask("Output", menu_entries(mons, choice["system"]))
        system = value if ok else choice["system"]
    audio.save_choice(mic, system)

    names = dict(sources)

    def show(n):
        return short(names.get(n, n)) if n else "default"

    body = f"Mic: {show(mic)}\nOutput: {show(system)}"
    if status.read()["state"] != "idle":
        body += "\nApplies to the next recording."
    print(body)
    notify("meetrec devices", body)
    return 0
