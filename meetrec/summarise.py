"""Meeting summaries from a local Ollama model or an OpenAI-compatible API."""
import json
import os
import re
import shlex
import stat
import subprocess
import urllib.error
import urllib.parse
import urllib.request

from . import vocab
from .config import Config

SYSTEM = """You are an assistant that writes concise, accurate meeting minutes \
from a raw speech-to-text transcript. The transcript may contain recognition \
errors and has no speaker labels. Only state what the transcript supports; do \
not invent names, dates or decisions. {language_rule}"""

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


def _clean(text: str, who: str) -> str:
    # Strip any reasoning block a thinking model might still emit.
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    if not text:
        raise LLMError(f"{who} returned an empty response")
    return text


def _chat(cfg: Config, messages, timeout=3600) -> str:
    if cfg.llm_provider == "openai":
        return _chat_openai(cfg, messages, timeout)
    return _chat_ollama(cfg, messages, timeout)


def _chat_ollama(cfg: Config, messages, timeout=3600) -> str:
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
    return _clean(data.get("message", {}).get("content", ""), "Ollama")


# ------------------------------------------------- OpenAI-compatible APIs
def api_key(cfg: Config) -> str | None:
    """The API key from api_key_file, api_key_cmd or api_key_env (first set)."""
    if cfg.api_key_file:
        f = cfg.api_key_file
        try:
            mode = f.stat().st_mode
        except FileNotFoundError:
            raise LLMError(f"API key file {f} not found") from None
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise LLMError(f"API key file {f} is readable by others; run: chmod 600 {f}")
        key = f.read_text().strip()
        if not key:
            raise LLMError(f"API key file {f} is empty")
        return key
    if cfg.api_key_cmd:
        try:
            r = subprocess.run(shlex.split(cfg.api_key_cmd), capture_output=True,
                               text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LLMError(f"api_key_cmd failed: {e}") from e
        key = r.stdout.strip().splitlines()[0].strip() if r.stdout.strip() else ""
        if r.returncode != 0 or not key:
            raise LLMError(f"api_key_cmd failed (exit {r.returncode}): {r.stderr.strip()}")
        return key
    if cfg.api_key_env:
        key = os.environ.get(cfg.api_key_env, "").strip()
        if not key:
            raise LLMError(
                f"environment variable {cfg.api_key_env} is not set. Note that the "
                "status-bar button runs meetrec in the background (systemd on Linux, "
                "SwiftBar on macOS), which does not see variables from your shell; "
                "use api_key_file or api_key_cmd instead")
        return key
    return None


def api_host(cfg: Config) -> str:
    return urllib.parse.urlsplit(cfg.api_url).netloc or cfg.api_url


def _api_request(cfg: Config, path: str, payload=None, timeout=3600):
    if not cfg.api_url:
        raise LLMError("summarise.api_url is not set (needed for provider = \"openai\")")
    headers = {"Content-Type": "application/json"}
    key = api_key(cfg)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(cfg.api_url + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        if key:
            detail = detail.replace(key, "***")
        hint = {401: " Check the API key.", 403: " Check the API key and its permissions.",
                404: " Check summarise.api_url and summarise.model.",
                429: " Rate limit or quota reached; try again later."}.get(e.code, "")
        raise APIError(e.code, detail, f"{api_host(cfg)} returned {e.code}: {detail}{hint}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"cannot reach {cfg.api_url} ({e.reason})") from e


class APIError(LLMError):
    def __init__(self, code, detail, message):
        super().__init__(message)
        self.code, self.detail = code, detail


def _chat_openai(cfg: Config, messages, timeout=3600) -> str:
    payload = {"model": cfg.llm_model, "messages": messages, "temperature": 0.2}
    try:
        data = _api_request(cfg, "/chat/completions", payload, timeout)
    except APIError as e:
        # Some reasoning models only accept the default temperature.
        if e.code != 400 or "temperature" not in e.detail.lower():
            raise
        del payload["temperature"]
        data = _api_request(cfg, "/chat/completions", payload, timeout)
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise LLMError(f"unexpected response from {api_host(cfg)}: {str(data)[:300]}") from None
    return _clean(text, api_host(cfg))


def api_is_local(cfg: Config) -> bool:
    host = urllib.parse.urlsplit(cfg.api_url).hostname or ""
    return host in ("localhost", "::1") or host.startswith("127.")


def describe(cfg: Config) -> str:
    if cfg.llm_provider == "openai":
        where = "local server" if api_is_local(cfg) else "the transcript leaves this machine"
        return f"{cfg.llm_model} at {api_host(cfg)} ({where})"
    return f"{cfg.llm_model} (local Ollama)"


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


def language_rule(language: str) -> str:
    if not language:
        return "Write in the language of the meeting."
    return f"Write the minutes in {language}, whatever the language of the meeting."


KEEP_LABELS = ("Keep the section labels and the table's column names exactly as given "
               "above, in English.")


def summarise(cfg: Config, transcript: str, want_title: bool, log=print,
              language: str | None = None):
    """Return (title or None, markdown summary).

    `language` (else cfg.summary_language): "" = the meeting's own language.
    """
    lang = (cfg.summary_language if language is None else language).strip()
    system = SYSTEM.format(language_rule=language_rule(lang))
    instructions = (TITLE + "\n\n" if want_title else "") + minutes_format(cfg)
    if lang:
        instructions += "\n\n" + KEEP_LABELS
    terms = vocab.prompt_note(vocab.glossary(cfg))
    if terms:
        system += " " + terms
    log(f"Summary model: {describe(cfg)}")
    if len(transcript) <= cfg.chunk_chars:
        log("Summarising…")
        source = f"Transcript:\n{transcript}"
    else:
        parts = chunks(transcript, cfg.chunk_chars)
        notes = []
        for i, part in enumerate(parts, 1):
            log(f"Summarising part {i}/{len(parts)}…")
            notes.append(_chat(cfg, [
                {"role": "system", "content": system},
                {"role": "user", "content": CHUNK_PROMPT.format(i=i, n=len(parts), text=part)},
            ]))
        log("Combining notes…")
        source = "Notes from consecutive parts of the meeting:\n\n" + "\n\n".join(
            f"--- Part {i} ---\n{n}" for i, n in enumerate(notes, 1))

    out = _chat(cfg, [
        {"role": "system", "content": system},
        {"role": "user", "content": f"{source}\n\n{instructions}"},
    ])

    title, out = split_title(out) if want_title else (None, out)
    return title, out
