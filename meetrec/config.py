"""Configuration, read from $XDG_CONFIG_HOME/meetrec/config.toml."""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

APP = "meetrec"


def _xdg(var: str, fallback: str) -> Path:
    return Path(os.environ.get(var) or os.path.expanduser(fallback)) / APP


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", "~/.config")


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", "~/.local/state")


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", "~/.local/share")


def config_path() -> Path:
    return config_dir() / "config.toml"


DEFAULT_MODEL = "qwen3.5:4b"

DEFAULT_TOML = f"""\
# Configuration for meetrec. Paths may start with ~.

# Notes file that meeting minutes are appended to. The format follows the
# extension (.org: org, .md: Markdown) unless notes_format is set.
notes_file = "~/meetings/meetings.org"
# notes_format = "org"          # or "markdown"

# One folder per meeting (transcript.txt, summary.md, meta.json).
meetings_dir = "~/meetings"

# Recordings: <name>.wav while recording, <name>.opus afterwards.
audio_dir = "~/meetings/audio"

# Delete the recording and the meeting folder once the entry is in the notes
# (also per meeting: --delete-files). The entry then has no file links.
delete_files = false

[audio]
# "default" = the current PipeWire/Pulse default source, and the monitor of
# the default output. `meetrec devices` lists exact names. On macOS
# (experimental): the default input, and a BlackHole/loopback device for
# system audio; names are device names such as "MacBook Pro Microphone".
mic = "default"
system = "default"
record_system = true
opus_bitrate = "32k"

[transcribe]
model = "nemo-parakeet-tdt-0.6b-v3"
# Empty: download from Hugging Face into its cache on first use.
model_dir = ""
quantization = "int8"
# Transcribe during the meeting, so the transcript is ready right after it.
live = true
# How often (seconds) the audio collected so far is transcribed.
live_interval_s = 60
# Fixes for recurring transcription mistakes, one "wrong => right" per line.
# Empty: corrections.txt in the config folder (if it exists).
corrections_file = ""

[summarise]
# "ollama": a local Ollama (the default). "openai": any OpenAI-compatible API
# (OpenAI, Mistral, Groq, OpenRouter, llama.cpp server, …). With "openai" the
# transcript is sent to that service. "none": no LLM; the transcript itself
# goes into the notes.
provider = "ollama"
ollama_url = "http://localhost:11434"
# For "openai": the API's base URL, e.g. "https://api.openai.com/v1".
api_url = ""
# API key for "openai"; the first one set is used. A key file must be private
# (chmod 600). Leave all empty for servers that need no key.
api_key_file = ""
api_key_cmd = ""
api_key_env = ""
# Model name: an Ollama model, or the API provider's model name.
model = "{DEFAULT_MODEL}"
# Context window (Ollama only).
num_ctx = 32768
# Transcripts longer than this many characters are summarised in parts.
chunk_chars = 60000
# Language of the minutes: "" = the language of the meeting, or a fixed one
# such as "English" or "German" (section headings stay in English).
language = ""
# Names and terms the minutes should spell correctly, one per line.
# Empty: glossary.txt in the config folder (if it exists).
glossary_file = ""
# Optional file with your own minutes instructions. It replaces the built-in
# section layout (useful for other languages or formats).
prompt_file = ""

[statusbar]
# "full": "● mm:ss" while recording, "summarising…" while processing.
# "discreet": only the icon colour changes, plus a small timer while recording.
style = "full"
icon = "\\U000F036C"
idle_color = "#888888"
recording_color = "#ff1744"
processing_color = "#ffea00"
# Marker after the icon: * with the default devices, + with devices chosen
# with `meetrec pick`.
marker_default_color = "#888888"
marker_custom_color = "#e0a040"
"""


def _x(p: str) -> Path | None:
    return Path(os.path.expanduser(p)) if p else None


@dataclass
class Config:
    notes_file: Path
    notes_format: str
    meetings_dir: Path
    audio_dir: Path
    delete_files: bool
    mic: str
    system: str
    record_system: bool
    opus_bitrate: str
    asr_model: str
    asr_model_dir: Path | None
    asr_quantization: str
    live_transcribe: bool
    live_interval_s: float
    llm_provider: str
    ollama_url: str
    api_url: str
    api_key_file: Path | None
    api_key_cmd: str
    api_key_env: str
    llm_model: str
    num_ctx: int
    chunk_chars: int
    prompt_file: Path | None
    glossary_file: Path | None
    corrections_file: Path | None
    summary_language: str
    bar_style: str
    bar_icon: str
    bar_idle: str
    bar_recording: str
    bar_processing: str
    bar_marker_default: str
    bar_marker_custom: str


def notes_format_for(path: Path, explicit: str | None = None) -> str:
    """'org' or 'markdown', from an explicit setting or the file extension."""
    if explicit:
        f = explicit.lower()
        if f in ("md", "markdown"):
            return "markdown"
        if f == "org":
            return "org"
        raise ValueError(f"unknown notes_format '{explicit}' (use org or markdown)")
    return "markdown" if path.suffix.lower() in (".md", ".markdown") else "org"


def merge(base: dict, user: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def _provider(value: str) -> str:
    p = str(value).strip().lower()
    if p not in ("ollama", "openai", "none"):
        raise ValueError(f"unknown summarise.provider '{value}' (use ollama, openai or none)")
    return p


def from_dict(user: dict) -> Config:
    d = merge(tomllib.loads(DEFAULT_TOML), user)
    if "org_file" in user and "notes_file" not in user:  # older configs
        d["notes_file"] = user["org_file"]
    a, t, s, b = d["audio"], d["transcribe"], d["summarise"], d["statusbar"]
    notes = _x(d["notes_file"])
    return Config(
        notes_file=notes,
        notes_format=notes_format_for(notes, d.get("notes_format")),
        meetings_dir=_x(d["meetings_dir"]),
        audio_dir=_x(d["audio_dir"]),
        delete_files=bool(d["delete_files"]),
        mic=a["mic"],
        system=a["system"],
        record_system=bool(a["record_system"]),
        opus_bitrate=a["opus_bitrate"],
        asr_model=t["model"],
        asr_model_dir=_x(t["model_dir"]),
        asr_quantization=t["quantization"],
        live_transcribe=bool(t["live"]),
        live_interval_s=float(t["live_interval_s"]),
        llm_provider=_provider(s["provider"]),
        ollama_url=s["ollama_url"].rstrip("/"),
        api_url=s["api_url"].strip().rstrip("/"),
        api_key_file=_x(s["api_key_file"]),
        api_key_cmd=s["api_key_cmd"].strip(),
        api_key_env=s["api_key_env"].strip(),
        llm_model=s["model"],
        num_ctx=int(s["num_ctx"]),
        chunk_chars=int(s["chunk_chars"]),
        prompt_file=_x(s["prompt_file"]),
        glossary_file=_x(s["glossary_file"]) or config_dir() / "glossary.txt",
        corrections_file=_x(t["corrections_file"]) or config_dir() / "corrections.txt",
        summary_language=str(s["language"]).strip(),
        bar_style=b["style"] if b["style"] in ("full", "discreet") else "full",
        bar_icon=b["icon"],
        bar_idle=b["idle_color"],
        bar_recording=b["recording_color"],
        bar_processing=b["processing_color"],
        bar_marker_default=b["marker_default_color"],
        bar_marker_custom=b["marker_custom_color"],
    )


def load(path: Path | None = None) -> Config:
    """Load the config; without a config file, the defaults are used."""
    path = path or config_path()
    user = tomllib.loads(path.read_text()) if path.exists() else {}
    return from_dict(user)
