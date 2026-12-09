"""Textual terminal UI for meetrec."""
from pathlib import Path

from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import (Button, Checkbox, Footer, Header, Input, Label,
                             ListItem, ListView, ProgressBar, RichLog, Select,
                             Static)

from . import audio, pipeline
from .config import Config
from .meeting import Meeting, list_meetings

STAGE_LABELS = {"record": "Recording", "transcribe": "Transcribing",
                "summarise": "Summarising", "notes": "Added to notes"}
STATE_ICON = {"pending": "[dim]○[/]", "running": "[yellow]◐[/]",
              "done": "[green]●[/]", "skipped": "[green]●[/]",
              "failed": "[red]✗[/]"}


def _level(db: float) -> int:
    return max(0, min(100, int((db + 60) / 60 * 100)))


class MeetApp(App):
    TITLE = "meetrec"
    SUB_TITLE = "record · transcribe · summarise · notes"
    CSS = """
    Screen { layout: horizontal; }
    #left { width: 2fr; padding: 1 2; }
    #right { width: 1fr; border-left: solid $panel; padding: 1 1; }
    .row { height: auto; margin-bottom: 1; }
    .label { width: 9; padding-top: 1; color: $text-muted; }
    #subject { width: 1fr; }
    Select { width: 1fr; }
    #controls { height: auto; margin: 1 0; }
    #toggle { width: 16; }
    #timer { width: 1fr; content-align: center middle; text-style: bold; padding-top: 1; }
    .meter { height: 1; margin-bottom: 0; }
    .meter Label { width: 9; color: $text-muted; }
    .meter ProgressBar { width: 1fr; }
    #stages { height: auto; margin: 1 0; padding: 0 1; border: round $panel; }
    #log { height: 1fr; border: round $panel; }
    #past-title { text-style: bold; margin-bottom: 1; }
    #past { height: 1fr; }
    #reprocess { width: 100%; margin-top: 1; }
    """
    BINDINGS = [("ctrl+r", "toggle_record", "Start/stop"),
                ("ctrl+q", "quit", "Quit")]

    def __init__(self, cfg: Config, notes_override: Path | None = None):
        super().__init__()
        self.cfg = cfg
        self.notes = notes_override
        self.meeting: Meeting | None = None
        self.rec: audio.Recorder | None = None
        self.busy = False

    # ---------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        sources = audio.list_sources()
        mics = [(d, n) for n, d in sources if not audio.is_system_source(n)]
        mons = [(d, n) for n, d in sources if audio.is_system_source(n)]
        self._has_sys = bool(mons)
        # start on the devices chosen with `meetrec pick`, if any
        mic_default, sys_default, _ = audio.choose_devices(self.cfg, sources=sources)
        yield Header()
        with Vertical(id="left"):
            with Horizontal(classes="row"):
                yield Label("Subject", classes="label")
                yield Input(placeholder="Leave blank to let the LLM choose a title",
                            id="subject")
            with Horizontal(classes="row"):
                yield Checkbox("Mic", True, id="use-mic", disabled=True)
                yield Select(mics, value=mic_default if any(v == mic_default for _, v in mics)
                             else Select.BLANK, id="mic", allow_blank=False)
            with Horizontal(classes="row"):
                # No system-audio device (macOS without BlackHole): mic only.
                yield Checkbox("System", self.cfg.record_system and bool(mons), id="use-sys",
                               disabled=not mons)
                yield Select(mons, value=sys_default if any(v == sys_default for _, v in mons)
                             else Select.BLANK, id="sys", allow_blank=not mons,
                             disabled=not mons)
            with Horizontal(classes="row"):
                # Off: no LLM; the transcript itself goes into the notes.
                yield Checkbox("Summary (LLM)", self.cfg.llm_provider != "none", id="use-llm",
                               disabled=self.cfg.llm_provider == "none")
                # On: delete the recording and meeting folder once in the notes.
                yield Checkbox("Delete files after adding to notes", self.cfg.delete_files,
                               id="delete-files")
            with Horizontal(id="controls"):
                yield Button("● Record", variant="success", id="toggle")
                yield Static("00:00:00", id="timer")
            with Horizontal(classes="meter"):
                yield Label("mic")
                yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="lvl-mic")
            with Horizontal(classes="meter"):
                yield Label("system")
                yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="lvl-sys")
            yield Static(id="stages")
            yield RichLog(id="log", wrap=True, markup=True)
        with Vertical(id="right"):
            yield Label("Meetings", id="past-title")
            yield ListView(id="past")
            yield Button("Reprocess selected", id="reprocess")
        yield Footer()

    def on_mount(self):
        self.stage_state = {k: "pending" for k in STAGE_LABELS}
        self._render_stages()
        self._refresh_past()
        self.set_interval(0.2, self._tick)
        self.log_line(f"Notes file: {self.notes or self.cfg.notes_file}")

    # --------------------------------------------------------------- helpers
    def log_line(self, text: str):
        self.query_one("#log", RichLog).write(text)

    def set_stage(self, name: str, state: str):
        self.stage_state[name] = state
        self._render_stages()

    def _render_stages(self):
        self.query_one("#stages", Static).update("   ".join(
            f"{STATE_ICON[self.stage_state[k]]} {v}" for k, v in STAGE_LABELS.items()))

    def _refresh_past(self):
        lv = self.query_one("#past", ListView)
        lv.clear()
        for m in list_meetings(self.cfg):
            meta = m.read_meta()
            mark = "[green]●[/]" if meta.get("exported") else "[yellow]○[/]"
            title = meta.get("subject") or meta.get("llm_title") or m.name
            item = ListItem(Label(f"{mark} {m.name[:16]}  {title}"))
            item.meeting_name = m.name
            lv.append(item)

    def _tick(self):
        if self.rec and self.rec.running:
            e = int(self.rec.elapsed)
            self.query_one("#timer", Static).update(f"{e // 3600:02d}:{e // 60 % 60:02d}:{e % 60:02d}")
            mic_db, sys_db = self.rec.levels
            self.query_one("#lvl-mic", ProgressBar).update(progress=_level(mic_db))
            self.query_one("#lvl-sys", ProgressBar).update(
                progress=_level(sys_db) if self.rec.system else 0)

    def _set_inputs_enabled(self, enabled: bool):
        for wid in ("#subject", "#mic", "#delete-files", "#reprocess"):
            self.query_one(wid).disabled = not enabled
        for wid in ("#sys", "#use-sys"):
            self.query_one(wid).disabled = not enabled or not self._has_sys
        self.query_one("#use-llm").disabled = not enabled or self.cfg.llm_provider == "none"

    # --------------------------------------------------------------- actions
    @on(Button.Pressed, "#toggle")
    def action_toggle_record(self):
        if self.rec and self.rec.running:
            self._stop()
        elif not self.busy:
            self._start()

    def _start(self):
        subject = self.query_one("#subject", Input).value
        use_sys = self.query_one("#use-sys", Checkbox).value
        use_llm = self.query_one("#use-llm", Checkbox).value
        delete = self.query_one("#delete-files", Checkbox).value
        mic = self.query_one("#mic", Select).value
        mon = self.query_one("#sys", Select).value
        try:
            self.meeting, self.rec = pipeline.start_recording(
                self.cfg, subject,
                mic=mic if isinstance(mic, str) else None,
                system=mon if isinstance(mon, str) else None,
                record_system=use_sys, log=self._thread_log,
                summary=None if use_llm else False, delete_files=delete)
        except Exception as e:  # noqa: BLE001
            self.log_line(f"[red]Could not start recording: {e}[/]")
            return
        self.stage_state = {k: "pending" for k in STAGE_LABELS}
        self.set_stage("record", "running")
        self.log_line(f"Recording [b]{self.meeting.name}[/]")
        btn = self.query_one("#toggle", Button)
        btn.label, btn.variant = "■ Stop", "error"
        self._set_inputs_enabled(False)

    def _stop(self):
        btn = self.query_one("#toggle", Button)
        btn.label, btn.variant, btn.disabled = "Processing…", "default", True
        self.busy = True
        self._finish(self.meeting, self.rec)

    def _thread_log(self, text: str):
        """Log from a background thread (live transcription, workers)."""
        self.call_from_thread(self.log_line, text)

    @work(thread=True, exclusive=True)
    def _finish(self, m: Meeting, rec: audio.Recorder):
        try:
            pipeline.stop_recording(m, rec, log=self._thread_log)
            self.call_from_thread(self.set_stage, "record", "done")
            self.call_from_thread(self.log_line, f"Stopped after {int(rec.elapsed)} s")
        except Exception as e:  # noqa: BLE001
            self.call_from_thread(self.set_stage, "record", "failed")
            self.call_from_thread(self.log_line, f"[red]{e}[/]")
            self.call_from_thread(self._done)
            return
        self._run_pipeline(m)

    @on(Button.Pressed, "#reprocess")
    def _reprocess(self):
        lv = self.query_one("#past", ListView)
        if self.busy or lv.highlighted_child is None:
            return
        m = Meeting(lv.highlighted_child.meeting_name, self.cfg)
        self.busy = True
        self.query_one("#toggle", Button).disabled = True
        self._set_inputs_enabled(False)
        self.stage_state = {k: "pending" for k in STAGE_LABELS}
        self.stage_state["record"] = "skipped"
        self._render_stages()
        self.log_line(f"Reprocessing [b]{m.name}[/]")
        self._reprocess_worker(m)

    @work(thread=True, exclusive=True)
    def _reprocess_worker(self, m: Meeting):
        self._run_pipeline(m)

    def _run_pipeline(self, m: Meeting):
        """Runs in a worker thread."""
        current = {"stage": None}

        def stage(name, state):
            current["stage"] = name
            self.call_from_thread(self.set_stage, name, state)

        try:
            meta = pipeline.process(self.cfg, m, self.notes,
                                    log=lambda s: self.call_from_thread(self.log_line, s),
                                    stage=stage)
            subject = meta.get("title") or meta.get("subject") or meta.get("llm_title") or m.name
            pipeline.notify("Meeting added to notes", subject)
            self.call_from_thread(self.log_line, "[green]Done.[/]")
        except Exception as e:  # noqa: BLE001
            if current["stage"]:
                self.call_from_thread(self.set_stage, current["stage"], "failed")
            self.call_from_thread(self.log_line, f"[red]Error: {e}[/]")
            self.call_from_thread(self.log_line,
                                  "Files are kept; fix the problem and use 'Reprocess selected'.")
            pipeline.notify("Meeting processing failed", f"{m.name}: {e}")
        self.call_from_thread(self._done)

    def _done(self):
        self.busy = False
        self.rec = None
        btn = self.query_one("#toggle", Button)
        btn.label, btn.variant, btn.disabled = "● Record", "success", False
        self._set_inputs_enabled(True)
        self.query_one("#lvl-mic", ProgressBar).update(progress=0)
        self.query_one("#lvl-sys", ProgressBar).update(progress=0)
        self._refresh_past()

    def on_unmount(self):
        if self.rec and self.rec.running:
            self.rec.stop()
