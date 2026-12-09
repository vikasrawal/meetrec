"""meetrec: record meetings, transcribe and summarise them locally, file them in notes."""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import audio, osdep, pipeline, status
from .config import load
from .meeting import Meeting, list_meetings


def _bar(db: float, width: int = 20) -> str:
    n = max(0, min(width, int((db + 60) / 60 * width)))
    return "█" * n + "·" * (width - n)


def _notes_arg(args) -> Path | None:
    return Path(args.notes).expanduser() if getattr(args, "notes", None) else None


def cmd_record(cfg, args) -> int:
    if status.read()["state"] != "idle":
        print("error: a recording is already running or being processed "
              "(see `meetrec status`)", file=sys.stderr)
        return 1
    tty = sys.stderr.isatty()

    def log(msg):  # clear the meter line first, so messages don't run into it
        print(("\r\033[K" if tty else "") + msg, flush=True)

    m, rec = pipeline.start_recording(cfg, args.subject or "",
                                      mic=args.mic, system=args.system,
                                      record_system=False if args.no_system else None,
                                      log=log, summary=False if args.no_summary else None,
                                      delete_files=args.delete_files or None,
                                      language=args.language)
    try:
        status.write("recording", name=m.name, start_ts=rec.started_at, pid=os.getpid())
        print(f"Recording '{m.name}'")
        print(f"  mic:    {rec.mic}")
        print(f"  system: {rec.system or '(off)'}")
        print("Press Ctrl-C to stop.\n", flush=True)

        stop = False

        def _stop(*_):
            nonlocal stop
            stop = True
        old_int = signal.signal(signal.SIGINT, _stop)
        old_term = signal.signal(signal.SIGTERM, _stop)
        try:
            while not stop and rec.running:
                if tty:  # live meter only in a terminal, not in the journal
                    mic_db, sys_db = rec.levels
                    line = f"\r  {status.hms(rec.elapsed)}  mic {_bar(mic_db)}"
                    if rec.system:
                        line += f"  sys {_bar(sys_db)}"
                    sys.stderr.write(line)
                    sys.stderr.flush()
                time.sleep(0.2)
        finally:
            signal.signal(signal.SIGINT, old_int)
            signal.signal(signal.SIGTERM, old_term)
            if tty:
                sys.stderr.write("\n")
        status.write("processing", name=m.name, pid=os.getpid())
        print(f"Stopped after {int(rec.elapsed)} s. Processing…", flush=True)
        pipeline.stop_recording(m, rec, log=log)
        return _process(cfg, m, _notes_arg(args), summary=False if args.no_summary else None,
                        delete_files=args.delete_files or None, language=args.language)
    finally:
        if rec.running:
            rec.stop()
        status.clear()


def _process(cfg, m: Meeting, notes_file: Path | None, summary: bool | None = None,
             delete_files: bool | None = None, language: str | None = None) -> int:
    try:
        meta = pipeline.process(cfg, m, notes_file, log=lambda s: print(s, flush=True),
                                summary=summary, delete_files=delete_files, language=language)
    except Exception as e:  # noqa: BLE001 - report and keep files for a retry
        print(f"error: {e}", file=sys.stderr)
        print(f"Fix the problem and run: meetrec process {m.name}", file=sys.stderr)
        pipeline.notify("Meeting processing failed", f"{m.name}: {e}")
        return 1
    subject = meta.get("title") or meta.get("subject") or meta.get("llm_title") or m.name
    pipeline.notify("Meeting added to notes", subject)
    return 0


def cmd_process(cfg, args) -> int:
    return _process(cfg, Meeting.from_arg(cfg, args.meeting), _notes_arg(args),
                    summary=False if args.no_summary else None,
                    delete_files=args.delete_files or None, language=args.language)


def cmd_status(cfg, args) -> int:
    if args.swiftbar:
        exe = shutil.which("meetrec") or os.path.abspath(sys.argv[0])
        print(status.swiftbar_text(cfg, status.read(), exe))
        return 0
    fmt = status.polybar_text if args.polybar else status.plain_text
    if not args.follow:
        print(fmt(cfg, status.read()))
        return 0
    try:
        while True:
            print(fmt(cfg, status.read()), flush=True)
            time.sleep(1)
    except (KeyboardInterrupt, BrokenPipeError):
        return 0


def cmd_toggle(cfg, args) -> int:
    st = status.read()
    if st["state"] == "recording":
        if status.unit_active():
            subprocess.run(["systemctl", "--user", "kill", "--kill-whom=main",
                            "-s", "INT", status.UNIT], check=False)
        else:  # started from a terminal with `meetrec record`
            os.kill(st["pid"], signal.SIGINT)
        return 0
    if st["state"] == "processing":
        pipeline.notify("Meeting is still being processed", st.get("name", ""))
        return 0
    flags = []
    if args.notes:
        flags += ["--notes", str(Path(args.notes).expanduser().resolve())]
    if args.no_summary:
        flags += ["--no-summary"]
    if args.delete_files:
        flags += ["--delete-files"]
    if args.language:
        flags += ["--language", args.language]
    if osdep.IS_MAC:
        return _toggle_start_mac(flags)
    if not shutil.which("systemd-run"):
        print("error: `meetrec toggle` needs systemd-run (systemd user session)", file=sys.stderr)
        return 1
    exe = shutil.which("meetrec") or sys.argv[0]
    cmd = ["systemd-run", "--user", f"--unit={status.UNIT}", "--collect", "--quiet",
           exe, "record", *flags]
    r = subprocess.run(cmd)
    if r.returncode != 0:
        pipeline.notify("Could not start recording",
                        f"see: journalctl --user -u {status.UNIT}")
    return r.returncode


MAC_LOG = Path.home() / "Library" / "Logs" / "meetrec" / "record.log"


def _toggle_start_mac(flags: list[str]) -> int:
    """macOS: run `meetrec record` as a detached background process.

    It writes its pid to the status file; the next toggle stops it with SIGINT.
    """
    MAC_LOG.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "meetrec.cli", "record", *flags]
    try:
        with open(MAC_LOG, "a") as log:
            log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(cmd)}\n")
            log.flush()
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True)
    except OSError as e:
        pipeline.notify("Could not start recording", f"{e}; see {MAC_LOG}")
        return 1
    return 0


def cmd_devices(cfg, args) -> int:
    print(f"default mic:    {audio.resolve_mic('default')}")
    print(f"default system: {audio.resolve_system('default')}\n")
    for name, desc in audio.list_sources():
        kind = "system" if audio.is_system_source(name) else "mic"
        print(f"{kind:6} {name}\n       {desc}")
    return 0


def cmd_pick(cfg, args) -> int:
    from . import pick
    return pick.run(reset=args.reset)


def cmd_list(cfg, args) -> int:
    for m in list_meetings(cfg):
        meta = m.read_meta()
        state = ("in notes" if meta.get("exported") else
                 "summarised" if m.summary_path.exists() else
                 "transcribed" if m.transcript_path.exists() else "recorded")
        print(f"{m.name:50} {state}")
    return 0


def cmd_tui(cfg, args) -> int:
    from .tui import MeetApp
    MeetApp(cfg, notes_override=_notes_arg(args)).run()
    return 0


def cmd_setup(cfg, args) -> int:
    from . import setup
    return setup.run(assume_yes=args.yes, force=args.force, models=not args.no_models)


def _add_notes(p):
    p.add_argument("--notes", metavar="FILE",
                   help="notes file to append to, instead of the configured one "
                        "(.org or .md decides the format)")
    p.add_argument("--org", dest="notes", help=argparse.SUPPRESS)  # old name


def _add_no_summary(p):
    p.add_argument("--no-summary", action="store_true",
                   help="no LLM: put the transcript itself into the notes")
    p.add_argument("--delete-files", action="store_true",
                   help="delete the recording and meeting folder once the entry is in the notes")
    p.add_argument("--language", metavar="LANG",
                   help='language of the minutes, e.g. "English" (default: summarise.language, '
                        "else the language of the meeting)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="meetrec", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", metavar="COMMAND")

    r = sub.add_parser("record", help="record until Ctrl-C, then process")
    r.add_argument("subject", nargs="?", help="meeting subject (the LLM proposes one if omitted)")
    r.add_argument("--mic", help="mic source name (see `meetrec devices`)")
    r.add_argument("--system", help="system-audio monitor source name")
    r.add_argument("--no-system", action="store_true", help="record the mic only")
    _add_notes(r)
    _add_no_summary(r)

    p = sub.add_parser("process", help="run or resume processing of a meeting")
    p.add_argument("meeting", help="meeting name or folder")
    _add_notes(p)
    _add_no_summary(p)

    t = sub.add_parser("tui", help="open the terminal UI (the default)")
    _add_notes(t)

    tg = sub.add_parser("toggle", help="start recording in the background, or stop it "
                        "(for a key binding or status-bar button)")
    _add_notes(tg)
    _add_no_summary(tg)

    s = sub.add_parser("status", help="show whether a recording is running")
    s.add_argument("--polybar", action="store_true", help="print polybar-formatted text")
    s.add_argument("--follow", action="store_true", help="print a new line every second")
    s.add_argument("--swiftbar", action="store_true",
                   help="print a SwiftBar (macOS menu bar) plugin's output")

    sub.add_parser("devices", help="list audio sources")
    sub.add_parser("list", help="list recorded meetings")
    pk = sub.add_parser("pick", help="choose the mic and output to record from a rofi/dmenu menu")
    pk.add_argument("--reset", action="store_true", help="go back to the default devices")

    su = sub.add_parser("setup", help="check dependencies, write a config, download models")
    su.add_argument("--yes", "-y", action="store_true", help="accept all defaults without asking")
    su.add_argument("--force", action="store_true", help="replace an existing config file")
    su.add_argument("--no-models", action="store_true", help="don't download models")

    args = ap.parse_args(argv)
    if args.cmd is None:
        args.cmd, args.notes = "tui", None
    handler = {"record": cmd_record, "process": cmd_process, "devices": cmd_devices,
               "list": cmd_list, "tui": cmd_tui, "toggle": cmd_toggle,
               "status": cmd_status, "setup": cmd_setup, "pick": cmd_pick}[args.cmd]
    try:
        cfg = load()
    except ValueError as e:
        print(f"error in config: {e}", file=sys.stderr)
        return 1
    try:
        return handler(cfg, args)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
