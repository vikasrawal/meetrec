import shutil

import pytest

from meetrec import minutes

MD = """**Summary** One paragraph about the meeting.

**Key Decisions**
- Adopt the new **format**.
- Keep the
  old index for now.

**Action Items**
| **Owner** | Task | Due |
|---|---|---|
| Anne | Submit the draft | 18th |
| Unassigned | Book a room | Not specified |

**Discussion Highlights**
- **Funding:** EU money is hard to get.
- **Methods**: Consumption is hard to monitor.

**Risks**
- Something else entirely.
"""


def test_parse_sections_and_items():
    secs = minutes.parse(MD)
    assert [s.title for s in secs] == ["Summary", "Key Decisions", "Action Items",
                                       "Discussion Highlights", "Risks"]
    assert secs[0].text == "One paragraph about the meeting."
    assert [i.heading for i in secs[1].items] == ["Adopt the new **format**.",
                                                 "Keep the old index for now."]
    act = secs[2].items
    assert act[0].heading == "Submit the draft"
    assert act[0].props == {"ASSIGNEE": "Anne", "DUE": "18th"}
    assert act[1].props == {}  # placeholders are dropped
    hl = secs[3].items
    assert (hl[0].heading, hl[0].body) == ("Funding", "EU money is hard to get.")
    assert (hl[1].heading, hl[1].body) == ("Methods", "Consumption is hard to monitor.")
    # unknown sections keep their text unchanged
    assert secs[4].items == [] and secs[4].text == "- Something else entirely."


def test_none_recorded_stays_text():
    secs = minutes.parse("**Key Decisions**\nNone recorded.\n\n**Action Items**\nNone recorded.")
    assert all(s.text == "None recorded." and not s.items for s in secs)


def test_markdown_headings_and_preamble():
    secs = minutes.parse("Intro line.\n\n## Key decisions\n1. First\n2. Second\n")
    assert secs[0].title == "" and secs[0].text == "Intro line."
    assert [i.heading for i in secs[1].items] == ["First", "Second"]


def test_text_after_list_is_kept():
    secs = minutes.parse("**Key Decisions**\n- A\n\nA closing remark.")
    assert [i.heading for i in secs[0].items] == ["A"]
    assert secs[0].text == "A closing remark."


def test_render_markdown():
    out = minutes.render_markdown(minutes.parse(MD), level=3).splitlines()
    assert "### Key Decisions" in out
    assert "#### Submit the draft" in out
    assert "- **Assignee:** Anne" in out
    assert "#### Funding" in out


@pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")
def test_render_org():
    out = minutes.render_org(minutes.parse(MD), level=2).splitlines()
    assert out[0] == "** Summary"
    assert "*** Adopt the new *format*." in out
    i = out.index("*** Submit the draft")
    assert out[i:i + 5] == ["*** Submit the draft", ":PROPERTIES:", ":ASSIGNEE: Anne",
                            ":DUE: 18th", ":END:"]
    assert out[out.index("*** Book a room") + 1] == "** Discussion Highlights"
    assert out[out.index("*** Funding") + 1] == "EU money is hard to get."
    assert "- Something else entirely." in out
