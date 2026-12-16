from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from G4W.core.storage import JsonStore
from generic_wechat_agent.service_inbox.store import ServiceInboxStore


_CONTACT_FIELDS = (
    "contact", "contact_name", "customer_name", "follower_name", "display_name",
    "nickname", "real_name", "name",
)


def _identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
        raise ValueError(f"{label}不能为空且不能超过 200 个字符。")
    return value.strip()


def _tags(values: list[str] | None) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > 20:
        raise ValueError("标签必须是最多 20 项的文本列表。")

    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError("标签必须是文本。")
        tag = value.strip()
        if not tag or len(tag) > 40 or any(ord(char) < 32 for char in tag):
            raise ValueError("标签长度必须为 1 至 40 个字符。")
        folded = tag.casefold()
        if folded not in seen:
            seen.add(folded)
            normalized.append(tag)
    return normalized


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class BookmarkStore:
    """Persist snapshots of messages bookmarked from service conversations."""

    def __init__(
        self,
        state_dir: str | Path,
        service_inbox: ServiceInboxStore | None = None,
    ) -> None:
        self._store = JsonStore(Path(state_dir) / "message-bookmarks.json", {"bookmarks": []})
        self._service_inbox = service_inbox or ServiceInboxStore(state_dir)

    def create(
        self,
        conversation_id: str,
        message_index: int,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        conversation_key = _identifier(conversation_id, "会话标识")
        if isinstance(message_index, bool) or not isinstance(message_index, int) or message_index < 0:
            raise ValueError("消息序号必须是非负整数。")
        normalized_tags = _tags(tags)

        conversation = self._service_inbox.get_conversation(conversation_key)
        if conversation is None:
            raise KeyError("未找到指定会话或消息。")
        messages = conversation.get("messages", [])
        if not isinstance(messages, list) or message_index >= len(messages):
            raise KeyError("未找到指定会话或消息。")
        message = messages[message_index]
        if not isinstance(message, dict):
            raise KeyError("未找到指定会话或消息。")

        follower_id = str(conversation.get("follower_id") or "")
        role = str(message.get("role") or "")
        snapshot: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "created_at": _now(),
            "conversation_id": conversation_key,
            "follower_id": follower_id,
            "contact": next(
                (str(conversation[field]) for field in _CONTACT_FIELDS if conversation.get(field)),
                follower_id,
            ),
            "platform": str(conversation.get("platform") or ""),
            "message_index": message_index,
            "sender": follower_id if role == "customer" else str(message.get("operator") or ""),
            "role": role,
            "text": str(message.get("text") or ""),
            "message_created_at": message.get("created_at", ""),
            "tags": normalized_tags,
        }
        message_id = message.get("message_id") or message.get("platform_message_id")
        if message_id:
            snapshot["message_id"] = str(message_id)

        def add(state: dict) -> dict[str, Any]:
            bookmarks = state.setdefault("bookmarks", [])
            existing = next((
                item for item in bookmarks
                if item.get("conversation_id") == conversation_key
                and item.get("message_index") == message_index
            ), None)
            if existing is not None:
                return dict(existing)
            bookmarks.append(snapshot)
            return dict(snapshot)

        return self._store.update(add)

    def list(self, tag: str | None = None) -> list[dict[str, Any]]:
        normalized_tag = str(tag or "").strip()
        bookmarks = self._store.read().get("bookmarks", [])
        if normalized_tag:
            folded_tag = normalized_tag.casefold()
            bookmarks = [
                item for item in bookmarks
                if any(str(value).casefold() == folded_tag for value in item.get("tags", []))
            ]
        return sorted(
            (dict(item) for item in bookmarks),
            key=lambda item: (str(item.get("created_at") or ""), str(item.get("id") or "")),
            reverse=True,
        )

    def update_tags(self, bookmark_id: str, tags: list[str]) -> dict[str, Any]:
        target = _identifier(bookmark_id, "收藏标识")
        normalized_tags = _tags(tags)

        def update(state: dict) -> dict[str, Any]:
            bookmark = next(
                (item for item in state.setdefault("bookmarks", []) if item.get("id") == target),
                None,
            )
            if bookmark is None:
                raise KeyError("未找到该收藏。")
            bookmark["tags"] = normalized_tags
            return dict(bookmark)

        return self._store.update(update)

    def delete(self, bookmark_id: str) -> dict[str, Any]:
        target = _identifier(bookmark_id, "收藏标识")

        def remove(state: dict) -> dict[str, Any]:
            bookmarks = state.setdefault("bookmarks", [])
            bookmark = next((item for item in bookmarks if item.get("id") == target), None)
            if bookmark is None:
                raise KeyError("未找到该收藏。")
            bookmarks.remove(bookmark)
            return dict(bookmark)

        return self._store.update(remove)
