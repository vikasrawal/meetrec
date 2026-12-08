"""Speech-to-text with Parakeet (onnx-asr) + Silero VAD."""
from pathlib import Path

from .config import Config

_model_cache = {}


def load_model(cfg: Config):
    """Load (and on first use download) the speech model and VAD."""
    key = (cfg.asr_model, str(cfg.asr_model_dir), cfg.asr_quantization)
    if key not in _model_cache:
        import onnx_asr  # imported lazily: slow, and only needed here
        # Without a model_dir, onnx-asr downloads the model (with its
        # config.json) from Hugging Face into the HF cache.
        path = str(cfg.asr_model_dir) if cfg.asr_model_dir else None
        model = onnx_asr.load_model(cfg.asr_model, path,
                                    quantization=cfg.asr_quantization)
        vad = onnx_asr.load_vad("silero")
        _model_cache[key] = model.with_vad(vad)
    return _model_cache[key]


def mmss(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:d}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def line(start: float, text: str) -> str:
    return f"[{mmss(start)}] {text}"


def write_lines(out: Path, lines: list[str]):
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.replace(out)


def transcribe(cfg: Config, wav: Path, out: Path, log=print) -> int:
    """Transcribe a 16 kHz mono WAV into `out` as '[mm:ss] text' lines.

    Returns the number of segments written.
    """
    log("Loading speech model…")
    model = load_model(cfg)
    log("Transcribing…")
    lines = []
    for seg in model.recognize(str(wav)):
        text = (seg.text or "").strip()
        if text:
            lines.append(line(seg.start, text))
            if len(lines) % 20 == 0:
                log(f"  {len(lines)} segments ({mmss(seg.end)})")
    write_lines(out, lines)
    return len(lines)
