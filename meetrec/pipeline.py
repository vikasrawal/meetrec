"""Record → transcribe → summarise → notes, with resumable stages."""
import datetime as dt
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import audio, live, notes, osdep, summarise, transcribe, vocab
from .config import Config, notes_format_for
from .meeting import Meeting

STAGES = ["record", "transcribe", "summarise", "notes"]


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def start_recording(cfg: Config, subject: str, mic: str | None = None,
                    system: str | None = None, record_system: bool | None = None,
                    log=print, summary: bool | None = None,
                    delete_files: bool | None = None, language: str | None = None):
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
    if delete_files is not None:
        m.update_meta(delete_files=bool(delete_files))
    if language is not None:
        m.update_meta(language=language.strip())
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


def wants_delete(cfg: Config, meta: dict) -> bool:
    """A per-meeting choice (flag or TUI) wins over the config default."""
    if "delete_files" in meta:
        return bool(meta["delete_files"])
    return cfg.delete_files


def delete_meeting_files(cfg: Config, m: Meeting, log=print):
    """Delete the meeting's audio and its folder (after it is in the notes)."""
    if "/" in m.name or m.name in ("", ".", ".."):
        raise RuntimeError(f"refusing to delete files for meeting name {m.name!r}")
    meetings = cfg.meetings_dir.resolve()
    folder = m.dir.resolve()
    if folder.parent != meetings or folder.name != m.name:
        raise RuntimeError(f"refusing to delete {folder}: not a meeting folder in {meetings}")
    audio_root = cfg.audio_dir.resolve()
    for f in (m.opus_path, m.wav_path):
        if f.exists():
            if f.resolve().parent != audio_root:
                raise RuntimeError(f"refusing to delete {f}: not in {audio_root}")
            f.unlink()
    if folder.exists():
        shutil.rmtree(folder)
    log("Deleted the recording and meeting folder")


def process(cfg: Config, m: Meeting, notes_file: Path | None = None,
            log=print, stage=lambda name, state: None, summary: bool | None = None,
            delete_files: bool | None = None, language: str | None = None):
    """Run the remaining stages. Each stage is skipped if already done.

    `notes_file` overrides the configured notes file; its format then
    follows its extension. `summary=False` puts the transcript into the
    notes instead of LLM minutes (remembered in the meeting's meta.json).
    """
    if summary is False:
        m.update_meta(summary=False)
    if delete_files:
        m.update_meta(delete_files=True)
    if language is not None:
        m.update_meta(language=language.strip())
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
        raw_transcript_path(m).unlink(missing_ok=True)  # stale from an earlier run
        stage("transcribe", "done")
    correct_transcript(cfg, m, log)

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
        title, md = summarise.summarise(cfg, text, want_title=not meta.get("subject"), log=log,
                                        language=meta.get("language"))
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
    delete = wants_delete(cfg, meta)
    if meta.get("exported"):
        stage("notes", "skipped")
        # Only an explicit --delete-files (stored in meta) deletes the files of a
        # meeting that is already in the notes, never the config default alone.
        if meta.get("delete_files"):
            log(f"Warning: the entry already in {meta.get('notes_file', 'the notes')} "
                "still links to the files being deleted")
            delete_meeting_files(cfg, m, log)
        return meta
    stage("notes", "running")
    start = dt.datetime.fromisoformat(meta["start"])
    end = dt.datetime.fromisoformat(meta["end"]) if meta.get("end") else start
    # No links to files that are about to be deleted.
    transcript_link = None if delete else m.transcript_path
    audio_file = m.opus_path if m.opus_path.exists() and not delete else None
    if use_llm:
        subject = meta.get("subject") or meta.get("llm_title") or m.name
        entry = notes.build_entry(fmt, subject, start, end, transcript_link,
                                  audio_file, m.summary_path.read_text())
    else:
        text = m.transcript_path.read_text()
        if not text.strip():
            raise RuntimeError("transcript is empty: nothing was recognised")
        subject = meta.get("subject") or f"Meeting {start:%H:%M}"
        entry = notes.build_entry(fmt, subject, start, end, transcript_link,
                                  audio_file, None, text)
    notes.append_entry(notes_file, entry, fmt)
    meta = m.update_meta(exported=True, notes_file=str(notes_file), title=subject)
    log(f"Added '{subject}' to {notes_file}")
    stage("notes", "done")
    if delete:
        delete_meeting_files(cfg, m, log)
    return meta


def raw_transcript_path(m: Meeting) -> Path:
    return m.transcript_path.with_name("transcript.raw.txt")


def correct_transcript(cfg: Config, m: Meeting, log=print) -> int:
    """Apply corrections.txt to the transcript; keep the original as transcript.raw.txt.

    Always starts from the raw copy, so corrections added later take effect
    when the meeting is processed again.
    """
    pairs = vocab.corrections(cfg, warn=log)
    if not pairs or not m.transcript_path.exists():
        return 0
    raw = raw_transcript_path(m)
    if not raw.exists():
        shutil.copy2(m.transcript_path, raw)
    text, n = vocab.apply(raw.read_text(), pairs)
    if text != m.transcript_path.read_text():
        tmp = m.transcript_path.with_suffix(".txt.tmp")
        tmp.write_text(text)
        tmp.replace(m.transcript_path)
    if n:
        log(f"Corrected {n} word{'s' if n != 1 else ''} in the transcript")
    return n


def notify(summary: str, body: str = ""):
    try:
        subprocess.run(osdep.notify_cmd(summary, body), timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass
