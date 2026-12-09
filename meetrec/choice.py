"""The device choice made with `meetrec pick`, kept until changed."""
import json


# Chosen with `meetrec pick` (e.g. from the status bar) and kept until
# changed. None means "use the configured device" (normally the default).

def choice_path():
    from .config import state_dir  # noqa: PLC0415
    return state_dir() / "devices.json"


def load_choice() -> dict:
    try:
        d = json.loads(choice_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        d = {}
    return {"mic": d.get("mic") or None, "system": d.get("system") or None}


def save_choice(mic: str | None, system: str | None):
    p = choice_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"mic": mic, "system": system}))
    tmp.replace(p)


def uses_default() -> bool:
    c = load_choice()
    return c["mic"] is None and c["system"] is None


