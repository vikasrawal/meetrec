"""Names and technical terms: a glossary for the LLM, and transcript corrections.

glossary.txt     one name or term per line; the summary prompt lists them so the
                 LLM uses these spellings.
corrections.txt  one "wrong => right" per line; applied to the transcript
                 (whole words, any case, any spacing). The uncorrected
                 transcript is kept as transcript.raw.txt.

Both files are optional; lines starting with # are comments.
"""
from __future__ import annotations

import re
from pathlib import Path

from .config import Config

ARROW = "=>"
_TS = re.compile(r"^(\[[0-9:]+\]\s*)?(.*)$")


def read_list(path: Path | None) -> list[str]:
    """Non-empty lines of a file, without comments; [] if it doesn't exist."""
    if path is None or not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def glossary(cfg: Config) -> list[str]:
    return read_list(cfg.glossary_file)


def corrections(cfg: Config, warn=print) -> list[tuple[str, str]]:
    pairs = []
    for line in read_list(cfg.corrections_file):
        wrong, sep, right = line.partition(ARROW)
        wrong, right = wrong.strip(), right.strip()
        if not sep or not wrong or not right:
            warn(f"Warning: ignoring line in {cfg.corrections_file}: {line!r} "
                 f"(expected 'wrong {ARROW} right')")
            continue
        pairs.append((wrong, right))
    return pairs


def _pattern(wrong: str) -> re.Pattern:
    words = [re.escape(w) for w in wrong.split()]
    # Whole words: no letter/digit directly before or after the match.
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


def apply(text: str, pairs: list[tuple[str, str]]) -> tuple[str, int]:
    """Apply corrections to the text of each line, leaving [mm:ss] stamps alone.

    Returns (corrected text, number of replacements).
    """
    if not pairs:
        return text, 0
    compiled = [(_pattern(w), r) for w, r in pairs]
    total = 0
    lines = []
    for line in text.split("\n"):
        stamp, body = _TS.match(line).groups()
        for pat, right in compiled:
            body, n = pat.subn(lambda _m, r=right: r, body)
            total += n
        lines.append((stamp or "") + body)
    return "\n".join(lines), total


def prompt_note(terms: list[str]) -> str:
    """The glossary sentence added to the summary prompts ('' without terms)."""
    if not terms:
        return ""
    return ("These names and terms may occur in the meeting; the transcript may "
            "misspell them. Use these spellings: " + "; ".join(terms) + ".")
