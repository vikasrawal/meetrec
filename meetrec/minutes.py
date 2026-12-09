"""Turn the LLM's Markdown minutes into sections and items with real headings.

Every section (Summary, Key Decisions, …) becomes a heading, and so does
every decision, action item and discussion topic, so they can carry a TODO
state and show up in an org agenda. Action-item tables become one heading
per row with ASSIGNEE and DUE properties.
"""
import re
import subprocess
from dataclasses import dataclass, field

_LIST_ITEM = re.compile(r"([-*+]|\d+\.)\s")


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


@dataclass
class Item:
    heading: str
    body: str = ""
    props: dict = field(default_factory=dict)


@dataclass
class Section:
    title: str              # "" for text before the first section
    text: str = ""          # Markdown shown directly under the heading
    items: list = field(default_factory=list)


# Sections whose bullets / table rows become headings. Others keep their text.
LIST_WORDS = ("decision", "action", "highlight", "discussion", "topic", "next step")
KNOWN_WORDS = LIST_WORDS + ("summary",)

EMPTY = {"", "unassigned", "not specified", "n/a", "na", "-", "—", "none", "unknown"}

_LABEL = re.compile(r"^\s*\*\*(?P<label>[^*]+?)\*\*\s*:?\s*(?P<rest>.*)$")
_HEAD = re.compile(r"^\s*#{1,6}\s+(?P<label>.+?)\s*#*\s*$")
_BULLET = re.compile(r"^([-*+]|\d+[.)])\s+(?P<text>.*)$")
_TOPIC = re.compile(r"^\*\*(?P<topic>.+?)\*\*\s*:?\s*(?P<rest>.*)$", re.S)
_SEP_CELL = re.compile(r"^:?-+:?$")


def _clean_label(label: str) -> str:
    return label.replace("*", "").strip().rstrip(":").strip()


def _known(label: str) -> bool:
    low = label.lower()
    return any(w in low for w in KNOWN_WORDS)


def _is_list_section(title: str) -> bool:
    low = title.lower()
    return any(w in low for w in LIST_WORDS)


def _section_start(line: str):
    """(label, rest-of-line) if the line starts a section, else None."""
    m = _HEAD.match(line)
    if m:
        return _clean_label(m.group("label")), ""
    m = _LABEL.match(line)
    if m and not _BULLET.match(line.strip()):
        label, rest = _clean_label(m.group("label")), m.group("rest").strip()
        if label and (not rest or _known(label)):
            return label, rest
    return None


# ------------------------------------------------------------------ parsing
def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def _plain(text: str) -> str:
    return re.sub(r"(\*\*|__|`)", "", text).strip()


def _role(header: str) -> str:
    h = _plain(header).lower()
    if any(w in h for w in ("owner", "assignee", "who", "responsible", "person")):
        return "ASSIGNEE"
    if any(w in h for w in ("task", "action", "item", "what", "description")):
        return "task"
    if any(w in h for w in ("due", "deadline", "when", "date")):
        return "DUE"
    return re.sub(r"\W+", "_", _plain(header).upper()).strip("_") or "COLUMN"


def _table_items(lines: list[str]) -> list[Item]:
    rows = [_cells(l) for l in lines]
    rows = [r for r in rows if not all(_SEP_CELL.match(c) for c in r if c)]
    if len(rows) < 2:
        return []
    roles = [_role(h) for h in rows[0]]
    if "task" not in roles:
        for i, r in enumerate(roles):
            if r not in ("ASSIGNEE", "DUE"):
                roles[i] = "task"
                break
    items = []
    for row in rows[1:]:
        cells = dict(zip(roles, row))
        heading = cells.get("task", "").strip()
        if not heading:
            continue
        props = {}
        for role in ["ASSIGNEE", "DUE"] + [r for r in roles if r not in ("task", "ASSIGNEE", "DUE")]:
            value = _plain(cells.get(role, ""))
            if value.lower().rstrip(".") not in EMPTY:
                props[role] = value
        items.append(Item(heading, "", props))
    return items


def _bullet_item(first: str, nested: list[str]) -> Item:
    body = "\n".join(nested).strip()
    m = _TOPIC.match(first)
    if m:
        topic = m.group("topic").strip().rstrip(":").strip()
        rest = m.group("rest").strip()
        if rest:
            body = rest + ("\n\n" + body if body else "")
        return Item(topic, body)
    return Item(first.strip(), body)


def _split_items(body: str) -> tuple[str, list[Item]]:
    """Split a list section into (remaining text, items)."""
    lines = body.splitlines()
    text, items = [], []
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            items += _table_items(lines[i:j])
            i = j
            continue
        m = _BULLET.match(line)  # top-level bullets only (no indent)
        if m:
            first = [m.group("text")]
            nested = []
            i += 1
            gap = False
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    gap = True
                    i += 1
                    continue
                if _BULLET.match(nxt) or nxt.strip().startswith("|"):
                    break
                if nxt[:1] in (" ", "\t"):
                    if not gap and not nested and not _BULLET.match(nxt.strip()):
                        first.append(nxt.strip())  # wrapped first line
                    else:
                        nested.append(nxt[2:] if nxt.startswith("  ") else nxt.lstrip())
                elif gap:
                    break  # a new paragraph after the list
                else:
                    first.append(nxt.strip())  # lazy continuation line
                i += 1
            items.append(_bullet_item(" ".join(first), nested))
            continue
        text.append(line)
        i += 1
    return "\n".join(text).strip(), items


def parse(markdown: str) -> list[Section]:
    sections = [Section("")]
    raw = [[]]
    fence = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        start = None if fence else _section_start(line)
        if start:
            sections.append(Section(start[0]))
            raw.append([start[1]] if start[1] else [])
        else:
            raw[-1].append(line)
    out = []
    for sec, lines in zip(sections, raw):
        body = "\n".join(lines).strip()
        if sec.title and _is_list_section(sec.title):
            sec.text, sec.items = _split_items(body)
        else:
            sec.text = body
        if sec.title or sec.text:
            out.append(sec)
    return out


# ---------------------------------------------------------------- rendering
_SPLIT = "MEETRECFRAGMENTSPLIT"


def _md_fragments_to_org(fragments: list[str]) -> list[str]:
    """Convert many Markdown fragments to org with a single pandoc call."""
    if not fragments:
        return []
    joined = f"\n\n{_SPLIT}\n\n".join(normalise_md(f) for f in fragments)
    res = subprocess.run(
        ["pandoc", "-f", "gfm", "-t", "org", "--wrap=none",
         "--shift-heading-level-by=2"],
        input=joined, capture_output=True, text=True, check=True)
    parts = [p.strip() for p in re.split(rf"(?m)^{_SPLIT}$", res.stdout)]
    if len(parts) != len(fragments):
        raise RuntimeError("pandoc output could not be split into fragments")
    return parts


def render_org(sections: list[Section], level: int = 2) -> str:
    frags = []

    def frag(md: str) -> int:
        frags.append(md)
        return len(frags) - 1

    plan = []  # ("head", lvl, idx) | ("text", idx) | ("props", dict)
    for s in sections:
        if s.title:
            plan.append(("head", level, frag(s.title)))
        if s.text:
            plan.append(("text", frag(s.text)))
        for it in s.items:
            plan.append(("head", level + 1, frag(it.heading)))
            if it.props:
                plan.append(("props", it.props))
            if it.body:
                plan.append(("text", frag(it.body)))
    conv = _md_fragments_to_org(frags)
    out = []
    for p in plan:
        if p[0] == "head":
            out.append("*" * p[1] + " " + " ".join(conv[p[2]].split()))
        elif p[0] == "text":
            if conv[p[1]]:
                out.append(conv[p[1]])
        else:
            out.append(":PROPERTIES:")
            out += [f":{k}: {v}" for k, v in p[1].items()]
            out.append(":END:")
    return "\n".join(out)


def _prop_label(key: str) -> str:
    return key.replace("_", " ").capitalize()


def render_markdown(sections: list[Section], level: int = 3) -> str:
    blocks = []
    for s in sections:
        if s.title:
            blocks.append("#" * level + " " + s.title)
        if s.text:
            blocks.append(shift_md_headings(normalise_md(s.text), by=level))
        for it in s.items:
            blocks.append("#" * (level + 1) + " " + " ".join(it.heading.split()))
            if it.props:
                blocks.append("\n".join(f"- **{_prop_label(k)}:** {v}"
                                        for k, v in it.props.items()))
            if it.body:
                blocks.append(normalise_md(it.body))
    return "\n\n".join(blocks)
