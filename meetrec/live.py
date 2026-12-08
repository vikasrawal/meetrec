"""Transcribe while recording, so the transcript is ready right after a meeting.

The recorder feeds the mixed 16 kHz audio into `LiveTranscriber.feed()`.
Every `interval` seconds a background thread transcribes the audio collected
so far, up to a quiet moment a few seconds before the end, and drops it from
the buffer. `finish()` transcribes the rest and writes the transcript.

If anything goes wrong, live transcription switches itself off and writes no
transcript; the normal after-the-meeting stage then transcribes the WAV.
"""
import threading
from pathlib import Path

import numpy as np

from . import transcribe
from .config import Config

RATE = 16000


def find_cut(buf: np.ndarray, end: int, search_s: float = 10.0,
             win_ms: int = 200, hop_ms: int = 50) -> int:
    """Index of the quietest window within the `search_s` seconds before `end`.

    Cutting there avoids splitting a word between two transcription rounds.
    """
    start = max(0, end - int(search_s * RATE))
    win, hop = RATE * win_ms // 1000, RATE * hop_ms // 1000
    region = buf[start:end].astype(np.float32)
    if region.size <= win:
        return end
    n = 1 + (region.size - win) // hop
    energy = np.array([np.mean(region[i * hop:i * hop + win] ** 2) for i in range(n)])
    best = int(np.argmin(energy))
    return start + best * hop + win // 2


class LiveTranscriber:
    def __init__(self, cfg: Config, out: Path, partial: Path, log=print,
                 recognize=None, interval: float | None = None,
                 min_pending_s: float = 30.0, holdback_s: float = 3.0):
        self.cfg = cfg
        self.out = out
        self.partial = partial
        self.log = log
        self.interval = cfg.live_interval_s if interval is None else interval
        self.min_pending = int(min_pending_s * RATE)
        self.holdback = int(holdback_s * RATE)
        self._recognize = recognize
        self._pending: list[np.ndarray] = []
        self._pending_len = 0
        self._base = 0            # stream position (samples) of the buffer start
        self._lines: list[str] = []
        self._lock = threading.Lock()   # guards the pending buffer
        self._run = threading.Lock()    # one transcription round at a time
        self._stop = threading.Event()
        self._thread = None
        self.failed = False

    # ------------------------------------------------------------ recogniser
    def _segments(self, audio: np.ndarray):
        """Yield (start_s, text) for a float32 chunk, times relative to it."""
        if self._recognize is not None:
            yield from self._recognize(audio)
            return
        model = transcribe.load_model(self.cfg)
        for seg in model.recognize(audio, sample_rate=RATE):
            yield seg.start, seg.text

    # ---------------------------------------------------------------- feeding
    def feed(self, samples: np.ndarray):
        if self.failed or self._stop.is_set():
            return
        with self._lock:
            self._pending.append(samples)
            self._pending_len += len(samples)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        if self._recognize is None:
            try:
                transcribe.load_model(self.cfg)  # load early, not at the first round
            except Exception as e:  # noqa: BLE001
                self._fail(e)
                return
        while not self._stop.wait(self.interval):
            self._round(final=False)
            if self.failed:
                return

    # --------------------------------------------------------------- rounds
    def _take(self, final: bool):
        """Remove the audio to transcribe now from the buffer; None if too little."""
        with self._lock:
            if self._pending_len == 0:
                return None
            if not final and self._pending_len < self.min_pending:
                return None
            buf = np.concatenate(self._pending)
            cut = len(buf) if final else find_cut(buf, len(buf) - self.holdback)
            if cut <= 0:
                return None
            chunk, base = buf[:cut], self._base
            rest = buf[cut:]
            self._pending = [rest] if rest.size else []
            self._pending_len = rest.size
            self._base += cut
        return chunk, base

    def _round(self, final: bool):
        with self._run:
            if self.failed:
                return
            taken = self._take(final)
            if taken is None:
                return
            chunk, base = taken
            offset = base / RATE
            try:
                audio = chunk.astype(np.float32) / 32768.0
                for start, text in self._segments(audio):
                    text = (text or "").strip()
                    if text:
                        self._lines.append(transcribe.line(offset + start, text))
                if not final:
                    transcribe.write_lines(self.partial, self._lines)
            except Exception as e:  # noqa: BLE001
                self._fail(e)
                return
            if not final:
                self.log(f"Live transcript: up to {transcribe.mmss(offset + len(chunk) / RATE)}"
                         f" ({len(self._lines)} segments)")

    def _fail(self, e: Exception):
        self.failed = True
        self.log(f"Live transcription stopped ({e}); the recording will be "
                 "transcribed after the meeting instead")

    # --------------------------------------------------------------- ending
    def abort(self):
        self._stop.set()
        if self._thread:
            self._thread.join()
        self.partial.unlink(missing_ok=True)

    def finish(self) -> bool:
        """Transcribe the rest and write the transcript. False if live failed."""
        self._stop.set()
        if self._thread:
            self._thread.join()
        if not self.failed:
            self._round(final=True)
        self.partial.unlink(missing_ok=True)
        if self.failed:
            return False
        transcribe.write_lines(self.out, self._lines)
        return True
