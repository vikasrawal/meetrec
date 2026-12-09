"""Audio devices (PipeWire via pactl) and the ffmpeg recorder."""
import json
import math
import subprocess
import threading
import time

import numpy as np

RATE = 16000               # Hz, for the WAV and the tap stream
TAP_CHANNELS = 3           # mix, mic, system
TAP_CHUNK = 1600           # frames per read (0.1 s)


def _pactl(*args) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def list_sources() -> list[tuple[str, str]]:
    """Return [(name, description)] for all PipeWire/Pulse sources."""
    out, name = [], None
    for line in _pactl("list", "sources").splitlines():
        line = line.strip()
        if line.startswith("Name:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("Description:") and name:
            out.append((name, line.split(":", 1)[1].strip()))
            name = None
    return out


def resolve_mic(spec: str) -> str:
    return _pactl("get-default-source") if spec == "default" else spec


def resolve_system(spec: str) -> str:
    return _pactl("get-default-sink") + ".monitor" if spec == "default" else spec


# --------------------------------------------------- saved device choice
# Chosen with `meetrec pick` (e.g. from the status bar) and kept until
# changed. None means "use the configured device" (normally the default).

def choice_path():
    from .config import state_dir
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


def choose_devices(cfg, mic: str | None = None, system: str | None = None,
                   want_system: bool = True, sources=None):
    """Devices for the next recording: (mic, system or None, warnings).

    Precedence: explicit arguments, then the saved choice, then the config.
    A saved device that isn't connected falls back to the configured one.
    """
    choice = load_choice()
    warnings = []
    names = None

    def pick(explicit, saved, configured, resolve, what):
        nonlocal names
        if explicit:
            return resolve(explicit)
        if saved:
            if names is None:
                names = {n for n, _ in (sources if sources is not None else list_sources())}
            if saved in names:
                return saved
            warnings.append(f"chosen {what} {saved} not found, using the default")
        return resolve(configured)

    mic_name = pick(mic, choice["mic"], cfg.mic, resolve_mic, "microphone")
    sys_name = (pick(system, choice["system"], cfg.system, resolve_system, "output")
                if want_system else None)
    return mic_name, sys_name, warnings


def rms_db(samples: np.ndarray) -> float:
    if samples.size == 0:
        return -90.0
    ms = float(np.mean(samples.astype(np.float64) ** 2))
    return 20 * math.log10(math.sqrt(ms) / 32768) if ms > 0 else -90.0


class Recorder:
    """Records mic (+ optional system monitor) to a 16 kHz mono WAV.

    Besides the WAV, ffmpeg writes a 3-channel tap stream (mix, mic, system)
    to stdout. `levels` holds the latest (mic_db, system_db) for a level
    meter, and `on_audio`, if set, receives the mix as int16 arrays, i.e.
    exactly what goes into the WAV.
    """

    def __init__(self, wav_path, mic: str, system: str | None, on_audio=None):
        self.wav_path = wav_path
        self.mic = mic
        self.system = system
        self.on_audio = on_audio
        self.levels = (-90.0, -90.0)
        self.started_at = None
        self.proc = None
        self._reader = None
        self._stderr_tail = []

    def _cmd(self):
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
               "-f", "pulse", "-i", self.mic]
        mono = f"aresample={RATE},aformat=channel_layouts=mono"
        if self.system:
            cmd += ["-f", "pulse", "-i", self.system]
            fc = (f"[0:a]{mono},asplit[m1][m2];"
                  f"[1:a]{mono},asplit[s1][s2];"
                  "[m1][s1]amix=inputs=2:normalize=0,alimiter=limit=0.95,asplit[mix][mixt];"
                  "[mixt][m2][s2]join=inputs=3:channel_layout=3.0[tap]")
        else:
            fc = (f"[0:a]{mono},asplit=4[mix][mixt][m2][z];"
                  "[z]volume=0[s2];"
                  "[mixt][m2][s2]join=inputs=3:channel_layout=3.0[tap]")
        cmd += ["-filter_complex", fc,
                "-map", "[mix]", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le",
                str(self.wav_path),
                "-map", "[tap]", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
        return cmd

    def start(self):
        self.proc = subprocess.Popen(self._cmd(), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.started_at = time.time()
        self._reader = threading.Thread(target=self._read_tap, daemon=True)
        self._reader.start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_tap(self):
        frame = TAP_CHANNELS * 2  # bytes per frame (s16)
        rest = b""
        while True:
            buf = self.proc.stdout.read(TAP_CHUNK * frame)
            if not buf:
                break
            buf = rest + buf
            usable = len(buf) - len(buf) % frame
            rest = buf[usable:]
            a = np.frombuffer(buf[:usable], dtype=np.int16).reshape(-1, TAP_CHANNELS)
            self.levels = (rms_db(a[:, 1]), rms_db(a[:, 2]))
            if self.on_audio is not None:
                try:
                    self.on_audio(a[:, 0].copy())
                except Exception:  # noqa: BLE001 - never break the recording
                    self.on_audio = None

    def _read_stderr(self):
        for line in self.proc.stderr:
            self._stderr_tail = (self._stderr_tail + [line.decode(errors="replace").rstrip()])[-20:]

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def elapsed(self) -> float:
        return time.time() - self.started_at if self.started_at else 0.0

    def stop(self, timeout: float = 10.0) -> int:
        """Ask ffmpeg to finish ('q'), so the WAV header is written."""
        if self.proc is None:
            return 0
        if self.proc.poll() is None:
            try:
                self.proc.stdin.write(b"q")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(5)
        if self._reader:
            self._reader.join(2)
        return self.proc.returncode

    def error_text(self) -> str:
        return "\n".join(self._stderr_tail)


def to_opus(wav, opus, bitrate: str):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(wav), "-c:a", "libopus", "-b:a", bitrate,
                    "-application", "voip", str(opus)], check=True)


def to_wav16k(src, wav):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(src), "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(wav)], check=True)
