"""A meeting: its name, folder, audio paths and meta.json."""
import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config


def slugify(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-").lower()
    return s[:maxlen].strip("-") or "meeting"


@dataclass
class Meeting:
    name: str
    cfg: Config

    @classmethod
    def new(cls, cfg: Config, subject: str, start: dt.datetime) -> "Meeting":
        base = f"{start:%Y-%m-%d_%H%M}_{slugify(subject)}"
        name, n = base, 2
        while (cfg.meetings_dir / name).exists() or (cfg.audio_dir / f"{name}.wav").exists():
            name, n = f"{base}-{n}", n + 1
        m = cls(name, cfg)
        m.dir.mkdir(parents=True, exist_ok=True)
        cfg.audio_dir.mkdir(parents=True, exist_ok=True)
        return m

    @classmethod
    def from_arg(cls, cfg: Config, arg: str) -> "Meeting":
        """Accept a meeting name or a path to its folder."""
        p = Path(arg).expanduser()
        name = p.name if p.is_dir() else arg.rstrip("/").split("/")[-1]
        m = cls(name, cfg)
        if not m.meta_path.exists():
            raise FileNotFoundError(f"no meeting '{name}' in {cfg.meetings_dir}")
        return m

    @property
    def dir(self) -> Path:
        return self.cfg.meetings_dir / self.name

    @property
    def meta_path(self) -> Path:
        return self.dir / "meta.json"

    @property
    def transcript_path(self) -> Path:
        return self.dir / "transcript.txt"

    @property
    def summary_path(self) -> Path:
        return self.dir / "summary.md"

    @property
    def wav_path(self) -> Path:
        return self.cfg.audio_dir / f"{self.name}.wav"

    @property
    def opus_path(self) -> Path:
        return self.cfg.audio_dir / f"{self.name}.opus"

    def read_meta(self) -> dict:
        try:
            return json.loads(self.meta_path.read_text())
        except FileNotFoundError:
            return {}

    def update_meta(self, **kw) -> dict:
        meta = self.read_meta()
        meta.update(kw)
        tmp = self.meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(self.meta_path)
        return meta


def list_meetings(cfg: Config) -> list[Meeting]:
    if not cfg.meetings_dir.exists():
        return []
    out = [Meeting(p.name, cfg) for p in cfg.meetings_dir.iterdir()
           if (p / "meta.json").exists()]
    return sorted(out, key=lambda m: m.name, reverse=True)
