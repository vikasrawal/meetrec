import datetime as dt
import shutil
from pathlib import Path

import pytest

from meetrec import notes

START = dt.datetime(2026, 12, 7, 15, 37)
END = dt.datetime(2026, 12, 7, 15, 54)
SUMMARY = """**Summary**
A short meeting.

**Action Items**
| Owner | Task | Due |
| :--- | :--- | :--- |
| Anna | Draft | Friday |
"""


def test_normalise_inserts_blank_lines_before_table_and_after_label():
    out = notes.normalise_md(SUMMARY).splitlines()
    i = out.index("**Action Items**")
    assert out[i + 1] == ""
    assert out[i + 2].startswith("| Owner")
    # rows of one table stay together
    assert out[i + 3].startswith("| :---")


def test_normalise_keeps_list_items_together():
    md = "Intro\n- a\n- b\n"
    assert notes.normalise_md(md).splitlines() == ["Intro", "", "- a", "- b"]


def test_shift_md_headings_skips_code_fences():
    md = "# Top\n```\n# not a heading\n```\n### Deep"
    assert notes.shift_md_headings(md).splitlines() == [
        "### Top", "```", "# not a heading", "```", "##### Deep"]


def test_build_markdown():
    entry = notes.build_markdown("  Weekly   sync ", START, END,
                                 Path("/m/a b/transcript.txt"), None, SUMMARY)
    lines = entry.splitlines()
    assert lines[0] == "## Weekly sync"
    assert "- **Start:** 2026-12-07 15:37" in lines
    assert "- **Transcript:** [transcript.txt](</m/a b/transcript.txt>)" in lines
    assert not any(line.startswith("- **Audio:**") for line in lines)
    assert "### Action Items" in lines
    i = lines.index("#### Draft")
    assert lines[i + 2:i + 4] == ["- **Assignee:** Anna", "- **Due:** Friday"]


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")
def test_build_org_has_drawer_and_headings():
    entry = notes.build_org(None, START, END, Path("/m/t.txt"), Path("/a/x.opus"), SUMMARY)
    lines = entry.splitlines()
    assert lines[0] == "* Untitled meeting"
    assert lines[1] == ":PROPERTIES:"
    assert ":MEETING_START: <2026-12-07 Mon 15:37>" in lines
    assert ":AUDIO: [[file:/a/x.opus]]" in lines
    i = lines.index("*** Draft")
    assert lines[i:i + 5] == ["*** Draft", ":PROPERTIES:", ":ASSIGNEE: Anna",
                              ":DUE: Friday", ":END:"]
    assert "** Summary" in lines and "A short meeting." in lines


@pytest.mark.parametrize("fmt", ["org", "markdown"])
def test_append_entry_separates_entries(tmp_path, fmt):
    f = tmp_path / "notes.txt"
    f.write_text("existing")  # no trailing newline
    notes.append_entry(f, "ENTRY\n", fmt)
    expected = "existing\n\nENTRY\n" if fmt == "markdown" else "existing\nENTRY\n"
    assert f.read_text() == expected


def test_append_entry_creates_file(tmp_path):
    f = tmp_path / "sub" / "n.md"
    notes.append_entry(f, "## A\n", "markdown")
    assert f.read_text() == "## A\n"
