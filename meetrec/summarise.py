"""Meeting summaries from a local Ollama model."""
import json
import re
import urllib.error
import urllib.request

from .config import Config

SYSTEM = """You are an assistant that writes concise, accurate meeting minutes \
from a raw speech-to-text transcript. The transcript may contain recognition \
errors and has no speaker labels. Only state what the transcript supports; do \
not invent names, dates or decisions. Write in the language of the meeting."""

FORMAT = """Write the minutes in GitHub-flavoured Markdown with exactly these \
sections, in this order, each introduced by a bold label on its own line:

**Summary**
One paragraph (3-6 sentences) on purpose, main outcomes and next steps.

**Key Decisions**
Bullet list. Write "None recorded." if there were none.

**Action Items**
A Markdown table with columns | Owner | Task | Due |. Use "Unassigned" or \
"Not specified" when the transcript does not say. Write "None recorded." \
instead of the table if there were none.

**Discussion Highlights**
Bullet list of the main topics, each starting with a short bold topic name \
followed by a colon.

Do not add any other sections, preamble or closing remarks."""

TITLE = """Before the minutes, write one line of the form
Title: <a short, specific meeting title, at most 10 words>
followed by a blank line."""

CHUNK_PROMPT = """This is part {i} of {n} of a meeting transcript. Write \
detailed notes of this part as Markdown bullet points: topics discussed, \
decisions, action items (with owner and due date when stated) and important \
facts or numbers. Notes only, no preamble.

Transcript part {i}/{n}:
{text}"""


class LLMError(RuntimeError):
    pass


def _chat(cfg: Config, messages, timeout=3600) -> str:
    body = json.dumps({
        "model": cfg.llm_model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_ctx": cfg.num_ctx},
    }).encode()
    req = urllib.request.Request(f"{cfg.ollama_url}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        hint = (f" Run `ollama pull {cfg.llm_model}` or `meetrec setup`."
                if e.code == 404 else "")
        raise LLMError(f"Ollama returned {e.code}: {detail}{hint}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"cannot reach Ollama at {cfg.ollama_url} ({e.reason}). "
                       "Is the ollama service running?") from e
    text = data.get("message", {}).get("content", "")
    # Strip any reasoning block a thinking model might still emit.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if not text:
        raise LLMError("Ollama returned an empty response")
    return text


def chunks(text: str, size: int) -> list[str]:
    """Split text into pieces of at most ~size characters, at line breaks."""
    lines, out, cur, n = text.splitlines(keepends=True), [], [], 0
    for line in lines:
        if cur and n + len(line) > size:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += len(line)
    if cur:
        out.append("".join(cur))
    return out


def split_title(text: str) -> tuple[str | None, str]:
    """Split a leading 'Title: …' line from the model's answer."""
    m = re.match(r"\s*\**Title:?\**:?\s*(.+?)\s*\n", text)
    if not m:
        return None, text
    return m.group(1).strip().strip("*#\"' ") or None, text[m.end():].lstrip()


def minutes_format(cfg: Config) -> str:
    """Built-in section layout, or the user's prompt_file if configured."""
    if cfg.prompt_file:
        return cfg.prompt_file.read_text().strip()
    return FORMAT


def summarise(cfg: Config, transcript: str, want_title: bool, log=print):
    """Return (title or None, markdown summary)."""
    instructions = (TITLE + "\n\n" if want_title else "") + minutes_format(cfg)
    if len(transcript) <= cfg.chunk_chars:
        log("Summarising…")
        source = f"Transcript:\n{transcript}"
    else:
        parts = chunks(transcript, cfg.chunk_chars)
        notes = []
        for i, part in enumerate(parts, 1):
            log(f"Summarising part {i}/{len(parts)}…")
            notes.append(_chat(cfg, [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": CHUNK_PROMPT.format(i=i, n=len(parts), text=part)},
            ]))
        log("Combining notes…")
        source = "Notes from consecutive parts of the meeting:\n\n" + "\n\n".join(
            f"--- Part {i} ---\n{n}" for i, n in enumerate(notes, 1))

    out = _chat(cfg, [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"{source}\n\n{instructions}"},
    ])

    title, out = split_title(out) if want_title else (None, out)
    return title, out
