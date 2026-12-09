"""`meetrec setup`: check dependencies, write a config, download models."""
import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from . import osdep
from .config import DEFAULT_TOML, config_path, load, notes_format_for

HINTS = {
    "ffmpeg": "Arch: pacman -S ffmpeg · Debian/Ubuntu: apt install ffmpeg · Fedora: dnf install ffmpeg",
    "pactl": "Arch: pacman -S libpulse · Debian/Ubuntu: apt install pulseaudio-utils · "
             "Fedora: dnf install pulseaudio-utils",
    "pandoc": "Arch: pacman -S pandoc · Debian/Ubuntu: apt install pandoc · Fedora: dnf install pandoc",
    "notify-send": "Arch: pacman -S libnotify · Debian/Ubuntu: apt install libnotify-bin · "
                   "Fedora: dnf install libnotify",
    "ollama": "see https://ollama.com/download (Arch: pacman -S ollama, or ollama-vulkan / "
              "ollama-cuda / ollama-rocm), then start it: systemctl enable --now ollama",
}
if osdep.IS_MAC:
    HINTS = {
        "ffmpeg": "brew install ffmpeg",
        "pandoc": "brew install pandoc",
        "ollama": "brew install ollama && brew services start ollama "
                  "(or the app from https://ollama.com/download)",
        "blackhole": "brew install blackhole-2ch, then set up a Multi-Output Device "
                     "(see \"macOS\" in the README)",
    }


def _ok(msg):
    print(f"  ✓ {msg}")


def _bad(msg, hint=None):
    print(f"  ✗ {msg}")
    if hint:
        print(f"      {hint}")


def _ffmpeg_has_input(fmt: str) -> bool:
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-devices"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return re.search(rf"^\s*D\S*\s+{fmt}\b", out, re.M) is not None


def _ffmpeg_has_pulse() -> bool:
    return _ffmpeg_has_input("pulse")


def _check_audio_mac() -> bool:
    """macOS: ffmpeg's AVFoundation input, and a loopback device for system audio."""
    ok = True
    if not shutil.which("ffmpeg"):
        _bad("ffmpeg not found", HINTS["ffmpeg"])
        return False
    if _ffmpeg_has_input("avfoundation"):
        _ok("ffmpeg (with AVFoundation input)")
    else:
        _bad("ffmpeg was built without the 'avfoundation' input device", HINTS["ffmpeg"])
        ok = False
    try:
        sources = osdep.list_sources()
    except OSError:
        sources = []
    mics = [n for n, _ in sources if not osdep.is_system_source(n)]
    loop = [n for n, _ in sources if osdep.is_system_source(n)]
    if mics:
        _ok(f"microphones: {', '.join(mics)}")
    else:
        _bad("no microphone found (or no permission yet: allow microphone access "
             "for your terminal in System Settings → Privacy & Security)")
    if loop:
        _ok(f"system audio via {loop[0]}")
    else:
        _bad("no BlackHole/loopback device: only the microphone will be recorded",
             HINTS["blackhole"])
    if shutil.which("osascript"):
        _ok("osascript (notifications, device picker)")
    return ok


def check_api(cfg) -> bool:
    """Check an OpenAI-compatible API: key, model list, a tiny request."""
    from . import summarise
    try:
        key = summarise.api_key(cfg)
        _ok("API key found" if key else "no API key configured (fine for local servers)")
        try:
            models = summarise._api_request(cfg, "/models", timeout=20)
            names = {m.get("id") for m in models.get("data", []) if isinstance(m, dict)}
            if names and cfg.llm_model not in names:
                print(f"  ! {cfg.llm_model} is not in the model list of "
                      f"{summarise.api_host(cfg)}; check summarise.model")
        except summarise.LLMError:
            pass  # not every server lists its models
        summarise._chat_openai(cfg, [{"role": "user", "content": "Reply with: ok"}],
                               timeout=120)
        _ok(f"{cfg.llm_model} answers at {cfg.api_url}")
    except summarise.LLMError as e:
        _bad(f"summary API: {e}")
        return False
    if not summarise.api_is_local(cfg):
        print(f"  ⚠ summaries use {summarise.api_host(cfg)}: every meeting transcript "
              "is sent to that service")
    return True


def _ollama_tags(url: str):
    """List of installed model names, or None if Ollama isn't reachable."""
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=5) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _check_llm(cfg) -> bool:
    if cfg.llm_provider == "none":
        _ok("summaries off (provider = \"none\"): transcripts go into the notes")
        return True
    if cfg.llm_provider == "openai":
        return check_api(cfg)
    if _ollama_tags(cfg.ollama_url) is not None:
        _ok(f"Ollama is running at {cfg.ollama_url}")
        return True
    _bad(f"Ollama is not reachable at {cfg.ollama_url}", HINTS["ollama"])
    return False


def check_dependencies(cfg) -> bool:
    """Print a checklist. Returns False if something required is missing."""
    print("Checking dependencies")
    ok = True
    if osdep.IS_MAC:
        ok = _check_audio_mac()
        if cfg.notes_format == "org":
            if shutil.which("pandoc"):
                _ok("pandoc (needed for org notes)")
            else:
                _bad("pandoc not found (needed for org notes)", HINTS["pandoc"])
                ok = False
        return _check_llm(cfg) and ok
    if shutil.which("ffmpeg"):
        if _ffmpeg_has_pulse():
            _ok("ffmpeg (with PulseAudio/PipeWire input)")
        else:
            _bad("ffmpeg was built without the 'pulse' input device",
                 "install a distribution ffmpeg package built with libpulse")
            ok = False
    else:
        _bad("ffmpeg not found", HINTS["ffmpeg"])
        ok = False
    if shutil.which("pactl") and subprocess.run(["pactl", "info"], capture_output=True).returncode == 0:
        _ok("pactl (PipeWire/PulseAudio is running)")
    else:
        _bad("pactl not found or no PipeWire/PulseAudio server", HINTS["pactl"])
        ok = False
    if cfg.notes_format == "org":
        if shutil.which("pandoc"):
            _ok("pandoc (needed for org notes)")
        else:
            _bad("pandoc not found (needed for org notes)", HINTS["pandoc"])
            ok = False
    ok = _check_llm(cfg) and ok
    for tool, purpose in (("notify-send", "desktop notifications"),
                          ("systemd-run", "`meetrec toggle` / status-bar button")):
        if shutil.which(tool):
            _ok(f"{tool} ({purpose})")
        else:
            _bad(f"{tool} not found: optional, for {purpose}", HINTS.get(tool))
    return ok


def _ask(prompt: str, default: str, assume_yes: bool) -> str:
    if assume_yes:
        return default
    answer = input(f"  {prompt} [{default}]: ").strip()
    return answer or default


def _set_key(toml: str, key: str, value: str) -> str:
    """Replace a top-level `key = "…"` line in the default TOML."""
    line = f'{key} = {json.dumps(value)}'
    return re.sub(rf"^{key} = .*$", lambda _: line, toml, count=1, flags=re.M)


def write_config(assume_yes: bool, force: bool) -> Path:
    path = config_path()
    if path.exists() and not force:
        print(f"Config: keeping existing {path} (use --force to replace it)")
        return path
    print("Configuration")
    notes = _ask("Notes file (.org for org mode, .md for Markdown)",
                 "~/meetings/meetings.org", assume_yes)
    fmt = notes_format_for(Path(notes))
    print(f"    → {fmt} notes")
    meetings = _ask("Folder for transcripts and summaries", "~/meetings", assume_yes)
    audio = _ask("Folder for audio recordings", "~/meetings/audio", assume_yes)
    toml = DEFAULT_TOML
    for k, v in (("notes_file", notes), ("meetings_dir", meetings), ("audio_dir", audio)):
        toml = _set_key(toml, k, v)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(toml)
    print(f"  wrote {path}")
    return path


def pull_ollama_model(cfg) -> bool:
    tags = _ollama_tags(cfg.ollama_url)
    if tags is None:
        print(f"  skipped: Ollama is not reachable at {cfg.ollama_url}")
        return False
    want = cfg.llm_model if ":" in cfg.llm_model else cfg.llm_model + ":latest"
    if want in tags or cfg.llm_model in tags:
        _ok(f"LLM {cfg.llm_model} is already installed")
        return True
    print(f"  pulling {cfg.llm_model} from the Ollama library…")
    req = urllib.request.Request(
        f"{cfg.ollama_url}/api/pull",
        data=json.dumps({"model": cfg.llm_model, "stream": True}).encode(),
        headers={"Content-Type": "application/json"})
    last = ""
    try:
        with urllib.request.urlopen(req, timeout=None) as r:
            for raw in r:
                ev = json.loads(raw)
                if "error" in ev:
                    print(f"\n  ✗ {ev['error']}")
                    return False
                msg = ev.get("status", "")
                if ev.get("total"):
                    pct = 100 * ev.get("completed", 0) / ev["total"]
                    msg = f"{msg} {pct:5.1f}% of {ev['total'] / 1e9:.2f} GB"
                if msg != last:
                    print(f"\r    {msg:<70}", end="", flush=True)
                    last = msg
    except urllib.error.URLError as e:
        print(f"\n  ✗ pull failed: {e}")
        return False
    print()
    _ok(f"LLM {cfg.llm_model} installed")
    return True


def gpu_share(ps_models: list[dict], model: str) -> float | None:
    """Fraction of `model` held in GPU memory, from Ollama's /api/ps list."""
    want = model if ":" in model else model + ":latest"
    for m in ps_models:
        if m.get("name") in (model, want) or m.get("model") in (model, want):
            size = m.get("size") or 0
            return (m.get("size_vram") or 0) / size if size else None
    return None


def check_gpu(cfg):
    """Load the model briefly and say whether Ollama runs it on a GPU."""
    try:
        req = urllib.request.Request(
            f"{cfg.ollama_url}/api/generate",
            data=json.dumps({"model": cfg.llm_model, "prompt": "", "keep_alive": "30s"}).encode(),
            headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=300).read()
        with urllib.request.urlopen(f"{cfg.ollama_url}/api/ps", timeout=5) as r:
            share = gpu_share(json.load(r).get("models", []), cfg.llm_model)
    except (urllib.error.URLError, OSError, ValueError):
        return
    if share is None:
        return
    if share == 0:
        _bad(f"{cfg.llm_model} runs on the CPU only, so summaries will be slow",
             "with an integrated GPU (Intel/AMD), Ollama needs OLLAMA_IGPU_ENABLE=1; "
             "see Troubleshooting in the README")
    else:
        _ok(f"{cfg.llm_model} runs {share:.0%} on the GPU")


def download_speech_model(cfg) -> bool:
    from . import transcribe
    where = cfg.asr_model_dir or "the Hugging Face cache"
    print(f"  loading {cfg.asr_model} ({cfg.asr_quantization}) from {where}…")
    try:
        transcribe.load_model(cfg)
    except Exception as e:  # noqa: BLE001 - report any download/load problem
        print(f"  ✗ could not load the speech model: {e}")
        return False
    _ok("speech model and voice-activity detector ready")
    return True


def run(assume_yes: bool = False, force: bool = False, models: bool = True) -> int:
    print("meetrec setup\n")
    write_config(assume_yes, force)
    cfg = load()
    print()
    deps_ok = check_dependencies(cfg)
    ok = deps_ok
    if models:
        print("\nModels")
        ok = download_speech_model(cfg) and ok
        if cfg.llm_provider == "ollama":
            pulled = pull_ollama_model(cfg)
            ok = pulled and ok
            if pulled:
                check_gpu(cfg)
    print()
    print("Next steps" if ok else "Setup finished with problems (see ✗ above). Then:")
    print("  meetrec devices          list microphones and output monitors")
    print("  meetrec record \"Title\"   record in this terminal, Ctrl-C to stop")
    print("  meetrec tui              terminal UI")
    print("  meetrec toggle           start/stop in the background (bind to a key or bar button;")
    print("                           see extras/ in the project for "
          + ("the SwiftBar plugin)" if osdep.IS_MAC else "polybar and i3 snippets)"))
    print(f"  config: {config_path()}")
    return 0 if ok else 1
