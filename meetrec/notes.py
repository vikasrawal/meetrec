"""Building and appending notes entries, in org or Markdown."""
import datetime as dt
import os
import re
from pathlib import Path

from . import minutes
from .minutes import normalise_md, shift_md_headings  # noqa: F401 (re-exported)

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def fmt_org(t: dt.datetime) -> str:
    return f"<{t:%Y-%m-%d} {DAYS[t.weekday()]} {t:%H:%M}>"


_SEGMENT = re.compile(r"^\[(?:(\d+):)?(\d+):(\d\d)\]\s*(.*)$")


def transcript_paragraphs(text: str, every_s: int = 60, pause_s: int = 20) -> list[str]:
    """Join '[mm:ss] text' transcript lines into timestamped paragraphs.

    A new paragraph starts at the first segment `every_s` seconds or more
    after the paragraph's start, or when consecutive segments start
    `pause_s` seconds or more apart (a long pause). The transcript has no end
    times, so this is approximate.
    """
    paras, cur, cur_start, prev = [], [], None, None
    for line in text.splitlines():
        m = _SEGMENT.match(line.strip())
        if not m:
            if line.strip() and cur:  # stray line: keep it with the paragraph
                cur.append(line.strip())
            continue
        h, mm, ss, words = m.groups()
        t = int(h or 0) * 3600 + int(mm) * 60 + int(ss)
        if cur and (t - cur_start >= every_s or t - prev >= pause_s):
            paras.append(" ".join(cur))
            cur = []
        if not cur:
            cur, cur_start = [line.strip()[:line.strip().index("]") + 1]], t
        if words:
            cur.append(words)
        prev = t
    if cur:
        paras.append(" ".join(cur))
    return paras


def _tilde(p: Path) -> str:
    home = os.path.expanduser("~")
    s = str(p)
    return "~" + s[len(home):] if s.startswith(home + os.sep) else s


def _clean_title(subject) -> str:
    return " ".join((subject or "Untitled meeting").split())


def build_org(subject, start: dt.datetime, end: dt.datetime,
              transcript: Path | None, audio: Path | None, markdown: str | None,
              transcript_text: str | None = None) -> str:
    """An org entry: the minutes, or (markdown None) the transcript itself.

    File links are left out when `transcript` / `audio` are None.
    """
    props = [f":MEETING_START: {fmt_org(start)}",
             f":MEETING_END: {fmt_org(end)}"]
    if transcript is not None:
        props.append(f":TRANSCRIPT: [[file:{_tilde(transcript)}]]")
    if audio is not None:
        props.append(f":AUDIO: [[file:{_tilde(audio)}]]")
    drawer = ":PROPERTIES:\n" + "\n".join(props) + "\n:END:"
    if markdown is None:
        body = "** Transcript\n" + "\n\n".join(transcript_paragraphs(transcript_text or ""))
    else:
        body = minutes.render_org(minutes.parse(markdown), level=2)
    return f"* {_clean_title(subject)}\n{drawer}\n{body}\n"


def _md_link(p: Path) -> str:
    # Absolute paths work in Obsidian, Logseq and most viewers; the angle
    # brackets allow spaces in the path.
    return f"[{p.name}](<{p}>)"


def build_markdown(subject, start: dt.datetime, end: dt.datetime,
                   transcript: Path | None, audio: Path | None, markdown: str | None,
                   transcript_text: str | None = None) -> str:
    """A Markdown entry: the minutes, or (markdown None) the transcript itself."""
    lines = [f"## {_clean_title(subject)}", "",
             f"- **Start:** {start:%Y-%m-%d %H:%M}",
             f"- **End:** {end:%Y-%m-%d %H:%M}"]
    if transcript is not None:
        lines.append(f"- **Transcript:** {_md_link(transcript)}")
    if audio is not None:
        lines.append(f"- **Audio:** {_md_link(audio)}")
    if markdown is None:
        body = "### Transcript\n\n" + "\n\n".join(transcript_paragraphs(transcript_text or ""))
    else:
        body = minutes.render_markdown(minutes.parse(markdown.strip()), level=3)
    return "\n".join(lines) + "\n\n" + body + "\n"


def build_entry(fmt: str, *args) -> str:
    return build_markdown(*args) if fmt == "markdown" else build_org(*args)


def append_entry(path: Path, entry: str, fmt: str = "org"):
    """Append an entry, separated from earlier content."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sep = ""
    size = path.stat().st_size if path.exists() else 0
    if size > 0:
        with open(path, "rb") as f:
            f.seek(-min(2, size), os.SEEK_END)
            tail = f.read()
        if not tail.endswith(b"\n"):
            sep = "\n"
        # Markdown needs a blank line before a heading.
        if fmt == "markdown" and not tail.endswith(b"\n\n"):
            sep += "\n"
    with open(path, "a") as f:
        f.write(sep + entry)
