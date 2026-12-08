"""Building and appending notes entries, in org or Markdown."""
import datetime as dt
import os
import re
import subprocess
from pathlib import Path

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_LIST_ITEM = re.compile(r"([-*+]|\d+\.)\s")


def fmt_org(t: dt.datetime) -> str:
    return f"<{t:%Y-%m-%d} {DAYS[t.weekday()]} {t:%H:%M}>"


def normalise_md(markdown: str) -> str:
    """Add the blank lines LLMs often omit, so tables and lists are parsed.

    A table or list directly under a "**Label**" line would otherwise be
    swallowed into that line's paragraph.
    """
    out = []
    for line in markdown.splitlines():
        s = line.strip()
        prev = out[-1].strip() if out else ""
        starts_block = s.startswith("|") or _LIST_ITEM.match(s)
        prev_is_label = re.fullmatch(r"\*\*[^*]+\*\*:?", prev) is not None
        prev_in_block = prev.startswith("|") or _LIST_ITEM.match(prev)
        if prev and (prev_is_label or (starts_block and not prev_in_block)):
            if not (s.startswith("|") and prev.startswith("|")):
                out.append("")
        out.append(line)
    return "\n".join(out)


def md_to_org(markdown: str) -> str:
    res = subprocess.run(
        ["pandoc", "-f", "gfm", "-t", "org", "--wrap=none",
         "--shift-heading-level-by=1"],
        input=normalise_md(markdown), capture_output=True, text=True, check=True,
    )
    return res.stdout.strip()


def shift_md_headings(markdown: str, by: int = 2) -> str:
    """Push '#' headings down so they nest under the entry's '##' heading."""
    out, fence = [], False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and re.match(r"#{1,6}\s", line):
            hashes = len(line) - len(line.lstrip("#"))
            line = "#" * min(6, hashes + by) + line[hashes:]
        out.append(line)
    return "\n".join(out)


def _tilde(p: Path) -> str:
    home = os.path.expanduser("~")
    s = str(p)
    return "~" + s[len(home):] if s.startswith(home + os.sep) else s


def _clean_title(subject) -> str:
    return " ".join((subject or "Untitled meeting").split())


def build_org(subject, start: dt.datetime, end: dt.datetime,
              transcript: Path, audio: Path | None, markdown: str) -> str:
    props = [f":MEETING_START: {fmt_org(start)}",
             f":MEETING_END: {fmt_org(end)}",
             f":TRANSCRIPT: [[file:{_tilde(transcript)}]]"]
    if audio is not None:
        props.append(f":AUDIO: [[file:{_tilde(audio)}]]")
    drawer = ":PROPERTIES:\n" + "\n".join(props) + "\n:END:"
    return f"* {_clean_title(subject)}\n{drawer}\n{md_to_org(markdown)}\n"


def _md_link(p: Path) -> str:
    # Absolute paths work in Obsidian, Logseq and most viewers; the angle
    # brackets allow spaces in the path.
    return f"[{p.name}](<{p}>)"


def build_markdown(subject, start: dt.datetime, end: dt.datetime,
                   transcript: Path, audio: Path | None, markdown: str) -> str:
    lines = [f"## {_clean_title(subject)}", "",
             f"- **Start:** {start:%Y-%m-%d %H:%M}",
             f"- **End:** {end:%Y-%m-%d %H:%M}",
             f"- **Transcript:** {_md_link(transcript)}"]
    if audio is not None:
        lines.append(f"- **Audio:** {_md_link(audio)}")
    body = shift_md_headings(normalise_md(markdown.strip()))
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
