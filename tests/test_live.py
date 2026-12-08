import numpy as np
import pytest

from meetrec import config
from meetrec.live import RATE, LiveTranscriber, find_cut


def tone(seconds, amp=8000, freq=440):
    t = np.arange(int(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def silence(seconds):
    return np.zeros(int(seconds * RATE), dtype=np.int16)


def test_find_cut_picks_the_silent_gap():
    buf = np.concatenate([tone(5), silence(0.5), tone(4.5)])
    cut = find_cut(buf, len(buf))
    assert 5.0 * RATE <= cut <= 5.5 * RATE


def test_find_cut_short_region_returns_end():
    buf = tone(0.1)
    assert find_cut(buf, len(buf)) == len(buf)


class FakeRecognizer:
    """Reports one segment per call, at the start of the chunk."""

    def __init__(self):
        self.lengths = []

    def __call__(self, audio):
        self.lengths.append(len(audio) / RATE)
        yield 0.0, f"chunk {len(self.lengths)}"


def make(tmp_path, recognize, **kw):
    cfg = config.from_dict({})
    lt = LiveTranscriber(cfg, tmp_path / "transcript.txt", tmp_path / "partial.txt",
                         log=lambda s: None, recognize=recognize, interval=3600,
                         min_pending_s=kw.pop("min_pending_s", 2.0), **kw)
    return lt


def test_rounds_offset_and_finish(tmp_path):
    rec = FakeRecognizer()
    lt = make(tmp_path, rec, holdback_s=0.5)
    # 6 s of speech with a quiet gap at 4 s; the round should cut in the gap
    lt.feed(np.concatenate([tone(4), silence(0.4), tone(1.6)]))
    lt._round(final=False)
    assert (tmp_path / "partial.txt").exists()
    lt.feed(tone(2))
    assert lt.finish() is True
    lines = (tmp_path / "transcript.txt").read_text().splitlines()
    assert lines[0] == "[00:00] chunk 1"
    # the second chunk starts where the first was cut (in the gap at ~4 s)
    assert lines[1] == "[00:04] chunk 2"
    assert sum(rec.lengths) == pytest.approx(8.0, abs=0.01)  # nothing lost
    assert not (tmp_path / "partial.txt").exists()


def test_too_little_audio_waits(tmp_path):
    rec = FakeRecognizer()
    lt = make(tmp_path, rec, min_pending_s=30)
    lt.feed(tone(5))
    lt._round(final=False)
    assert rec.lengths == []


def test_failure_falls_back(tmp_path):
    def broken(audio):
        raise RuntimeError("boom")
        yield  # pragma: no cover

    lt = make(tmp_path, broken, holdback_s=0.5)
    lt.feed(tone(3))
    lt._round(final=False)
    assert lt.failed
    lt.feed(tone(3))  # ignored after a failure
    assert lt.finish() is False
    assert not (tmp_path / "transcript.txt").exists()
    assert not (tmp_path / "partial.txt").exists()


def test_config_live_defaults():
    cfg = config.from_dict({})
    assert cfg.live_transcribe is True
    assert cfg.live_interval_s == 60
    assert config.from_dict({"transcribe": {"live": False}}).live_transcribe is False
