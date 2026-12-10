"""Search messages stored in WeChat service conversations."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any


def _created_at_key(value: Any) -> tuple[int, float, str]:
    if isinstance(value, (int, float)):
        return (1, float(value), "")
    text = str(value or "")
    try:
        timestamp = datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return (0, 0.0, text)
    return (1, timestamp, "")


def _snippet(text: str, match_at: int, match_length: int, limit: int = 180) -> str:
    if len(text) <= limit:
        return text
    start = max(0, match_at - max(0, (limit - match_length) // 2))
    start = min(start, len(text) - limit + 2)
    end = min(len(text), start + limit - 2)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def search_messages(
    conversations: Iterable[Mapping[str, Any]], keyword: str, limit: int = 100,
) -> list[dict[str, Any]]:
    """Return matching conversation messages, newest first, with short context."""
    term = str(keyword or "").strip()
    if not term or limit <= 0:
        return []

    folded_term = term.casefold()
    matches: list[dict[str, Any]] = []
    for conversation in conversations:
        follower_id = conversation.get("follower_id", "")
        for index, message in enumerate(conversation.get("messages", [])):
            text = str(message.get("text") or "")
            match_at = text.casefold().find(folded_term)
            if match_at < 0:
                continue
            role = str(message.get("role") or "")
            matches.append({
                "conversation_id": conversation.get("id", ""),
                "follower_id": follower_id,
                "platform": conversation.get("platform", ""),
                "status": conversation.get("status", ""),
                "message_index": index,
                "sender": follower_id if role == "customer" else message.get("operator", ""),
                "role": role,
                "text": text,
                "created_at": message.get("created_at", ""),
                "snippet": _snippet(text, match_at, len(term)),
            })

    matches.sort(key=lambda result: _created_at_key(result["created_at"]), reverse=True)
    return matches[:limit]


__all__ = ["search_messages"]
