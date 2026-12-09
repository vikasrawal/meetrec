"""Recording state shared by `meetrec record`, `status` and `toggle`."""
import json
import subprocess
import time
from pathlib import Path

from .audio import uses_default
from .config import Config, state_dir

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
    pid = st.get("pid")
    alive = pid is not None and Path(f"/proc/{pid}").exists()
    if not alive and not (check_unit and unit_active()):
        return {"state": "idle"}
    return st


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
