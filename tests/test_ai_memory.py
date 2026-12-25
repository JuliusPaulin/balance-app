"""Local memory for Balance AI (``ai_memory.md``).

Standing notes ride in the system prompt. Tools never write the file — they
return a proposal, and only the Save card / Memory editor write through the
API. These hold that line and the storage rules around it.
"""

import pytest

from ai import chat as ai_chat
from ai import memory as ai_memory
from ai import tools as ai_tools
import config
from test_chat import FakeBackend, _calls, _says


NOTE = (
    "My salary is normally stable, but December dropped by 200 € because "
    "my tax percentage limit was set too low and the higher withholding "
    "rate kicked in."
)


@pytest.fixture
def memory_path(tmp_path, monkeypatch):
    """A fresh file path for each storage test (still under the suite's cap)."""
    path = tmp_path / "ai_memory.md"
    monkeypatch.setattr(config, "AI_MEMORY_PATH", str(path))
    return path


# ── Storage ─────────────────────────────────────────────────────────────

def test_missing_file_reads_as_empty(memory_path):
    assert not memory_path.exists()
    assert ai_memory.read() == ""
    meta = ai_memory.meta()
    assert meta["content"] == ""
    assert meta["exists"] is False
    assert meta["chars"] == 0
    assert meta["max_chars"] == config.AI_MEMORY_MAX_CHARS
    assert meta["path"] == str(memory_path)


def test_write_creates_parent_and_file_atomically(tmp_path, monkeypatch):
    nested = tmp_path / "nested" / "dir" / "ai_memory.md"
    monkeypatch.setattr(config, "AI_MEMORY_PATH", str(nested))
    written = ai_memory.write(NOTE)
    assert written == NOTE
    assert nested.read_text(encoding="utf-8") == NOTE
    # No leftover temp files from the atomic write.
    leftovers = list(nested.parent.glob(".ai_memory.*.tmp"))
    assert leftovers == []


def test_write_refuses_over_the_cap(memory_path):
    too_long = "x" * (config.AI_MEMORY_MAX_CHARS + 1)
    with pytest.raises(ValueError, match="limited to"):
        ai_memory.write(too_long)
    assert not memory_path.exists()


def test_write_refuses_a_non_string(memory_path):
    with pytest.raises(ValueError, match="string"):
        ai_memory.write(None)  # type: ignore[arg-type]


def test_append_starts_a_file_and_joins_with_a_blank_line(memory_path):
    ai_memory.append("First note.")
    ai_memory.append("Second note.")
    assert memory_path.read_text(encoding="utf-8") == "First note.\n\nSecond note."


def test_append_skips_an_exact_duplicate(memory_path):
    ai_memory.append(NOTE)
    again = ai_memory.append(NOTE)
    assert again == NOTE
    assert memory_path.read_text(encoding="utf-8") == NOTE


def test_append_refuses_when_the_result_would_overflow(memory_path, monkeypatch):
    monkeypatch.setattr(config, "AI_MEMORY_MAX_CHARS", 40)
    monkeypatch.setattr(ai_memory, "MAX_CHARS", 40)
    ai_memory.write("Already using space here.")
    with pytest.raises(ValueError, match="limited to"):
        ai_memory.append("And this note would push it over the cap.")
    assert memory_path.read_text(encoding="utf-8") == "Already using space here."


def test_append_refuses_an_empty_note(memory_path):
    with pytest.raises(ValueError, match="required"):
        ai_memory.append("   ")
    assert not memory_path.exists()


# ── Prompt ──────────────────────────────────────────────────────────────

def test_system_prompt_omits_notes_when_memory_is_empty(memory_path):
    prompt = ai_chat._system_prompt()
    assert "User notes (from ai_memory.md):" not in prompt


def test_system_prompt_includes_notes_when_memory_is_present(memory_path):
    ai_memory.write(NOTE)
    prompt = ai_chat._system_prompt()
    assert "User notes (from ai_memory.md):" in prompt
    assert NOTE in prompt


def test_the_prompt_tells_the_model_about_memory():
    prompt = ai_chat.SYSTEM_PROMPT
    assert "propose_memory_note" in prompt
    assert "ai_memory.md" in prompt
    assert "Never invent a number from a note" in prompt


# ── Tool: never writes ──────────────────────────────────────────────────

def test_propose_memory_note_returns_a_proposal_and_writes_nothing(memory_path):
    out = ai_tools.run_tool("propose_memory_note", {"note": NOTE})
    assert "error" not in out
    assert out["saved"] is False
    assert out["proposal"] == {"kind": "memory", "note": NOTE}
    assert not memory_path.exists()
    assert ai_memory.read() == ""


def test_propose_memory_note_strips_and_refuses_empty():
    out = ai_tools.run_tool("propose_memory_note", {"note": "  hi  "})
    assert out["proposal"]["note"] == "hi"
    empty = ai_tools.run_tool("propose_memory_note", {"note": "  "})
    assert "error" in empty and "proposal" not in empty


def test_propose_memory_note_refuses_an_oversized_note():
    out = ai_tools.run_tool("propose_memory_note", {"note": "x" * 501})
    assert "error" in out
    assert "proposal" not in out


def test_the_loop_hands_a_memory_proposal_to_the_panel(memory_path):
    backend = FakeBackend([
        _calls(("propose_memory_note", {"note": NOTE})),
        _says("I'll remember that — click Save to keep it."),
    ])
    result = ai_chat.chat(
        [{"role": "user", "content": "Remember: " + NOTE}],
        backend=backend,
    )
    call = result["tool_calls"][0]
    assert call["ok"] is True
    assert call["proposal"] == {"kind": "memory", "note": NOTE}
    # Still nothing on disk: the panel's Save is the only writer.
    assert not memory_path.exists()


# ── Routes ──────────────────────────────────────────────────────────────

def test_get_memory_when_missing(client, memory_path):
    res = client.get("/api/chat/memory")
    assert res.status_code == 200
    data = res.get_json()
    assert data["content"] == ""
    assert data["exists"] is False
    assert data["chars"] == 0
    assert data["max_chars"] == config.AI_MEMORY_MAX_CHARS
    assert data["path"] == str(memory_path)


def test_put_memory_writes_and_returns_meta(client, memory_path, monkeypatch):
    warmed = []
    monkeypatch.setattr(ai_chat, "warm_up_in_background", lambda: warmed.append(1))
    res = client.put("/api/chat/memory", json={"content": NOTE})
    assert res.status_code == 200
    data = res.get_json()
    assert data["content"] == NOTE
    assert data["exists"] is True
    assert data["chars"] == len(NOTE)
    assert memory_path.read_text(encoding="utf-8") == NOTE
    assert warmed == [1]


def test_put_memory_refuses_over_cap(client, memory_path):
    res = client.put("/api/chat/memory",
                     json={"content": "x" * (config.AI_MEMORY_MAX_CHARS + 1)})
    assert res.status_code == 400
    assert "limited" in res.get_json()["error"]
    assert not memory_path.exists()


def test_put_memory_refuses_non_string(client):
    res = client.put("/api/chat/memory", json={"content": 12})
    assert res.status_code == 400


def test_append_memory_via_api(client, memory_path, monkeypatch):
    warmed = []
    monkeypatch.setattr(ai_chat, "warm_up_in_background", lambda: warmed.append(1))
    assert client.post("/api/chat/memory/append", json={"note": "One."}).status_code == 200
    res = client.post("/api/chat/memory/append", json={"note": "Two."})
    assert res.status_code == 200
    assert res.get_json()["content"] == "One.\n\nTwo."
    # Duplicate is a no-op that still returns the current file.
    again = client.post("/api/chat/memory/append", json={"note": "One."})
    assert again.status_code == 200
    assert again.get_json()["content"] == "One.\n\nTwo."
    assert warmed  # at least the writes that changed the file warmed up


def test_append_memory_refuses_empty(client, memory_path):
    res = client.post("/api/chat/memory/append", json={"note": "  "})
    assert res.status_code == 400
    assert not memory_path.exists()


def test_saving_a_proposal_through_the_append_route(client, memory_path):
    """What the panel's Save does: the proposal's note, POSTed as append."""
    out = ai_tools.run_tool("propose_memory_note", {"note": NOTE})
    note = out["proposal"]["note"]
    assert client.post("/api/chat/memory/append", json={"note": note}).status_code == 200
    assert NOTE in memory_path.read_text(encoding="utf-8")
    # And the next prompt sees it.
    assert NOTE in ai_chat._system_prompt()
