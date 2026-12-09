"""Record → transcribe → summarise → notes, with resumable stages."""
import datetime as dt
import subprocess
import tempfile
from pathlib import Path

from . import audio, live, notes, summarise, transcribe
from .config import APP, Config, notes_format_for
from .meeting import Meeting

STAGES = ["record", "transcribe", "summarise", "notes"]


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def start_recording(cfg: Config, subject: str, mic: str | None = None,
                    system: str | None = None, record_system: bool | None = None,
                    log=print, summary: bool | None = None):
    """Create the meeting and start recording. Returns (meeting, recorder).

    With live transcription on, `rec.live` is the LiveTranscriber; `log`
    receives its progress lines (from a background thread).
    """
    rs = cfg.record_system if record_system is None else record_system
    mic_name, sys_name, warnings = audio.choose_devices(cfg, mic, system, want_system=rs)
    for w in warnings:
        log(w.capitalize())
        notify("meetrec", w.capitalize())
    start = dt.datetime.now().astimezone()
    m = Meeting.new(cfg, subject, start)
    m.update_meta(subject=subject.strip() or None,
                  start=start.isoformat(timespec="seconds"),
                  mic=mic_name, system=sys_name, exported=False)
    if summary is False:
        m.update_meta(summary=False)
    rec = audio.Recorder(m.wav_path, mic_name, sys_name)
    rec.live = None
    if cfg.live_transcribe:
        rec.live = live.LiveTranscriber(cfg, m.transcript_path,
                                        m.dir / "transcript.partial.txt", log=log)
        rec.on_audio = rec.live.feed
        rec.live.start()
    rec.start()
    return m, rec


def stop_recording(m: Meeting, rec: "audio.Recorder", log=print):
    """Stop recording; with live transcription, also finish the transcript."""
    code = rec.stop()
    m.update_meta(end=now_iso(), duration_s=round(rec.elapsed, 1))
    lt = getattr(rec, "live", None)
    if not m.wav_path.exists() or m.wav_path.stat().st_size <= 44:
        if lt:
            lt.abort()
        raise RuntimeError(f"recording failed (ffmpeg exit {code}):\n{rec.error_text()}")
    if lt:
        log("Finishing live transcript…")
        if lt.finish():
            log(f"Transcript ready → {m.transcript_path}")


def wants_summary(cfg: Config, meta: dict) -> bool:
    """Use an LLM unless the provider is "none" or the meeting opted out."""
    return cfg.llm_provider != "none" and meta.get("summary", True) is not False


def process(cfg: Config, m: Meeting, notes_file: Path | None = None,
            log=print, stage=lambda name, state: None, summary: bool | None = None):
    """Run the remaining stages. Each stage is skipped if already done.

    `notes_file` overrides the configured notes file; its format then
    follows its extension. `summary=False` puts the transcript into the
    notes instead of LLM minutes (remembered in the meeting's meta.json).
    """
    if summary is False:
        m.update_meta(summary=False)
    if notes_file is None:
        notes_file, fmt = cfg.notes_file, cfg.notes_format
    else:
        fmt = notes_format_for(notes_file)
    meta = m.read_meta()

    # --- transcribe -------------------------------------------------------
    if m.transcript_path.exists():
        stage("transcribe", "skipped")
    else:
        stage("transcribe", "running")
        if m.wav_path.exists():
            n = transcribe.transcribe(cfg, m.wav_path, m.transcript_path, log)
        elif m.opus_path.exists():
            with tempfile.TemporaryDirectory() as td:
                wav = Path(td) / "a.wav"
                audio.to_wav16k(m.opus_path, wav)
                n = transcribe.transcribe(cfg, wav, m.transcript_path, log)
        else:
            raise FileNotFoundError(f"no audio for {m.name} in {cfg.audio_dir}")
        log(f"Transcript: {n} segments → {m.transcript_path}")
        stage("transcribe", "done")

    # Compress the recording once it has been transcribed.
    if m.wav_path.exists():
        log("Compressing audio to Opus…")
        audio.to_opus(m.wav_path, m.opus_path, cfg.opus_bitrate)
        if m.opus_path.exists() and m.opus_path.stat().st_size > 0:
            m.wav_path.unlink()
            log(f"Audio: {m.opus_path}")

    # --- summarise --------------------------------------------------------
    use_llm = wants_summary(cfg, meta)
    if not use_llm:
        log("No LLM summary: the transcript goes into the notes")
        stage("summarise", "skipped")
    elif m.summary_path.exists():
        stage("summarise", "skipped")
    else:
        stage("summarise", "running")
        text = m.transcript_path.read_text()
        if not text.strip():
            raise RuntimeError("transcript is empty: nothing was recognised")
        title, md = summarise.summarise(cfg, text, want_title=not meta.get("subject"), log=log)
        if title:
            meta = m.update_meta(llm_title=title)
            log(f"Title: {title}")
        tmp = m.summary_path.with_suffix(".md.tmp")
        tmp.write_text(md + "\n")
        tmp.replace(m.summary_path)
        log(f"Summary → {m.summary_path}")
        stage("summarise", "done")

    # --- notes --------------------------------------------------------------
    meta = m.read_meta()
    if meta.get("exported"):
        stage("notes", "skipped")
        return meta
    stage("notes", "running")
    start = dt.datetime.fromisoformat(meta["start"])
    end = dt.datetime.fromisoformat(meta["end"]) if meta.get("end") else start
    audio_file = m.opus_path if m.opus_path.exists() else None
    if use_llm:
        subject = meta.get("subject") or meta.get("llm_title") or m.name
        entry = notes.build_entry(fmt, subject, start, end, m.transcript_path,
                                  audio_file, m.summary_path.read_text())
    else:
        text = m.transcript_path.read_text()
        if not text.strip():
            raise RuntimeError("transcript is empty: nothing was recognised")
        subject = meta.get("subject") or f"Meeting {start:%H:%M}"
        entry = notes.build_entry(fmt, subject, start, end, m.transcript_path,
                                  audio_file, None, text)
    notes.append_entry(notes_file, entry, fmt)
    meta = m.update_meta(exported=True, notes_file=str(notes_file), title=subject)
    log(f"Added '{subject}' to {notes_file}")
    stage("notes", "done")
    return meta


def notify(summary: str, body: str = ""):
    try:
        subprocess.run(["notify-send", "-a", APP, summary, body], timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
