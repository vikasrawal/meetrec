"""Recording state shared by `meetrec record`, `status` and `toggle`."""
import json
import os
import subprocess
import time
from pathlib import Path

from .choice import uses_default
from .config import Config, state_dir
from .osdep import IS_MAC

UNIT = "meetrec-record"


def state_path() -> Path:
    return state_dir() / "status.json"


def write(state: str, **kw):
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, **kw}))
    tmp.replace(p)


def clear():
    try:
        state_path().unlink()
    except FileNotFoundError:
        pass


def unit_active() -> bool:
    if IS_MAC:  # no systemd; background recordings are plain processes
        return False
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "--quiet", UNIT])
    except OSError:  # no systemd
        return False
    return r.returncode == 0


def read(check_unit: bool = True) -> dict:
    """Current state: {'state': 'idle'|'recording'|'processing', ...}."""
    try:
        st = json.loads(state_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {"state": "idle"}
    # A state file left behind by a crash means idle. Recordings started
    # outside the systemd unit (plain `meetrec record` in a terminal) are
    # recognised by their still-running pid.
    alive = pid_alive(st.get("pid"))
    if not alive and not (check_unit and unit_active()):
        return {"state": "idle"}
    return st


def pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, but owned by someone else
        return True
    return True


def hms(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def _elapsed(st: dict) -> str:
    return hms(time.time() - st.get("start_ts", time.time()))


def polybar_text(cfg: Config, st: dict) -> str:
    discreet = cfg.bar_style == "discreet"
    if st["state"] == "recording":
        color = cfg.bar_recording
        text = f" {_elapsed(st)}" if discreet else f" ● {_elapsed(st)}"
    elif st["state"] == "processing":
        color = cfg.bar_processing
        text = "" if discreet else " summarising…"
    else:
        color, text = cfg.bar_idle, ""
    # The marker has its own colour: * default devices, + devices chosen
    # with `meetrec pick`.
    if uses_default():
        marker = f"%{{F{cfg.bar_marker_default}}}*"
    else:
        marker = f"%{{F{cfg.bar_marker_custom}}}+"
    after = f"%{{F{color}}}{text}" if text else ""
    return f"%{{F{color}}}{cfg.bar_icon}{marker}{after}%{{F-}}"


def plain_text(cfg: Config, st: dict) -> str:
    if st["state"] == "recording":
        return f"recording {st.get('name', '')} {_elapsed(st)}"
    if st["state"] == "processing":
        return f"processing {st.get('name', '')}"
    return "idle"


def _sb_quote(value: str) -> str:
    return '"' + str(value).replace('"', '\\"') + '"'


def swiftbar_text(cfg: Config, st: dict, exe: str) -> str:
    """Output for a SwiftBar (macOS menu bar) plugin: title line, then a menu."""
    discreet = cfg.bar_style == "discreet"
    marker = "*" if uses_default() else "+"
    if st["state"] == "recording":
        color, icon = cfg.bar_recording, "mic.fill"
        text = marker + " " + ("" if discreet else "● ") + _elapsed(st)
        action = "Stop recording"
    elif st["state"] == "processing":
        color, icon = cfg.bar_processing, "mic"
        text = marker + ("" if discreet else " summarising…")
        action = None
    else:
        color, icon = cfg.bar_idle, "mic"
        text, action = marker, "Start recording"
    run = f"bash={_sb_quote(exe)} terminal=false refresh=true"
    lines = [f"{text} | sfimage={icon} color={color} sfcolor={color}", "---"]
    if action:
        lines.append(f"{action} | {run} param1=toggle")
    else:
        lines.append("Processing the last meeting…")
    lines.append(f"Choose devices… | {run} param1=pick")
    lines.append(f"Open notes file | bash=/usr/bin/open param1={_sb_quote(cfg.notes_file)} "
                 "terminal=false")
    return "\n".join(lines)
