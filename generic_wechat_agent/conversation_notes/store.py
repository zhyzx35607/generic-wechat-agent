from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
        raise ValueError("会话标识不能为空且不能超过 200 个字符。")
    return value.strip()


def _note(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("会话备注必须是文本。")
    normalized = value.strip()
    if not normalized or len(normalized) > 2000 or any(
        ord(char) < 32 and char not in "\n\t" for char in normalized
    ):
        raise ValueError("会话备注长度必须为 1 至 2000 个字符。")
    return normalized


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ConversationNoteStore:
    """Persist private notes separately from conversation messages."""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "conversation-notes.json", {"notes": {}})

    def get(self, conversation_id: str) -> dict:
        conversation = _identifier(conversation_id)
        note = self._store.read().get("notes", {}).get(conversation)
        if note is None:
            raise KeyError("该会话还没有个人备注。")
        return dict(note)

    def set(self, conversation_id: str, text: str) -> dict:
        conversation = _identifier(conversation_id)
        normalized = _note(text)

        def save(state: dict) -> dict:
            notes = state.setdefault("notes", {})
            existing = notes.get(conversation)
            timestamp = _now()
            result = {
                "conversation_id": conversation,
                "note": normalized,
                "created_at": existing.get("created_at", timestamp) if existing else timestamp,
                "updated_at": timestamp,
            }
            notes[conversation] = result
            return dict(result)

        return self._store.update(save)

    def delete(self, conversation_id: str) -> dict:
        conversation = _identifier(conversation_id)

        def remove(state: dict) -> dict:
            notes = state.setdefault("notes", {})
            result = notes.pop(conversation, None)
            if result is None:
                raise KeyError("该会话还没有个人备注。")
            return dict(result)

        return self._store.update(remove)

    def search(self, query: str) -> list[dict]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("备注搜索关键词不能为空。")
        normalized_query = query.strip().casefold()
        notes = self._store.read().get("notes", {})
        return [
            dict(note)
            for note in notes.values()
            if normalized_query in str(note.get("note", "")).casefold()
        ]
