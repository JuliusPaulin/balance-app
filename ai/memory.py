"""Standing notes for Balance AI, kept as a local Markdown file.

The file sits beside the SQLite database (``ai_memory.md``), never leaves the
machine, and is plain UTF-8 so the user can open it in any editor. The chat
loop reads it into the system prompt; only the Memory editor and the Save card
write it — tools never do.
"""

from __future__ import annotations

import os
import tempfile

import config

MAX_CHARS = config.AI_MEMORY_MAX_CHARS


def memory_path() -> str:
    """Where ``ai_memory.md`` lives. Honours ``AI_MEMORY_PATH`` / config."""
    return config.AI_MEMORY_PATH


def exists() -> bool:
    return os.path.isfile(memory_path())


def read() -> str:
    """The file's contents, or "" when it is missing. Never raises for absence."""
    path = memory_path()
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""
    except IsADirectoryError:
        return ""


def meta(content: str | None = None) -> dict:
    """What the API and the editor need: content, path, caps, length, exists."""
    text = read() if content is None else content
    return {
        "content": text,
        "path": memory_path(),
        "max_chars": MAX_CHARS,
        "chars": len(text),
        "exists": exists(),
    }


def write(content: str) -> str:
    """Replace the whole file atomically. Returns the written text.

    Raises ``ValueError`` when the content is not a string or is too long.
    Creates the parent directory on first save.
    """
    if not isinstance(content, str):
        raise ValueError("Memory content must be a string.")
    # Normalise newlines; refuse a runaway paste that would crowd the prompt.
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > MAX_CHARS:
        raise ValueError(
            f"Memory is limited to {MAX_CHARS} characters "
            f"(this text is {len(text)})."
        )
    _atomic_write(text)
    return text


def append(note: str) -> str:
    """Append one note as its own Markdown block. Returns the new full text.

    Exact duplicate lines (after strip) are skipped so a second Save of the
    same proposal does not double the note. Raises ``ValueError`` when the
    note is empty or the result would exceed the cap.
    """
    if not isinstance(note, str):
        raise ValueError("A note must be a string.")
    piece = note.strip()
    if not piece:
        raise ValueError("A note is required.")

    current = read()
    # Exact-duplicate guard: the same sentence saved twice is noise, not memory.
    existing_lines = {ln.strip() for ln in current.splitlines() if ln.strip()}
    if piece in existing_lines:
        return current

    block = piece if not current.strip() else current.rstrip() + "\n\n" + piece
    if len(block) > MAX_CHARS:
        raise ValueError(
            f"Memory is limited to {MAX_CHARS} characters "
            f"(adding this note would make it {len(block)})."
        )
    _atomic_write(block)
    return block


def _atomic_write(text: str) -> None:
    """Write via a temp file in the same directory, then ``os.replace``.

    A crash mid-write cannot leave a half-written ``ai_memory.md`` — the old
    file stays until the new one is fully on disk and renamed into place.
    """
    path = memory_path()
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=".ai_memory.", suffix=".tmp", dir=directory, text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
