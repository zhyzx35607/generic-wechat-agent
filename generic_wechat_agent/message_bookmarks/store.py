from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from G4W.core.storage import JsonStore
from generic_wechat_agent.service_inbox.store import ServiceInboxStore


_CONTACT_FIELDS = (
    "contact", "contact_name", "customer_name", "follower_name", "display_name",
    "nickname", "real_name", "name",
)
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_UNSET = object()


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


def _note(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("备注必须是文本。")
    normalized = value.strip()
    if len(normalized) > 2000 or any(
        ord(char) < 32 and char not in "\n\t" for char in normalized
    ):
        raise ValueError("备注不能超过 2000 个字符，且不能包含控制字符。")
    return normalized


def _timestamp_boundary(
    value: str | date | datetime | None,
    *,
    end: bool = False,
) -> tuple[datetime, bool] | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None

    date_only = False
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min, _SHANGHAI)
        date_only = True
    elif isinstance(value, str):
        normalized = value.strip()
        try:
            parsed_date = date.fromisoformat(normalized)
        except ValueError:
            parsed_date = None
        if parsed_date is not None and parsed_date.isoformat() == normalized:
            parsed = datetime.combine(parsed_date, time.min, _SHANGHAI)
            date_only = True
        else:
            try:
                parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
            except ValueError as error:
                raise ValueError("时间范围必须使用 YYYY-MM-DD 或 ISO 日期时间格式。") from error
    else:
        raise ValueError("时间范围必须使用 YYYY-MM-DD 或 ISO 日期时间格式。")

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=_SHANGHAI)
    exclusive = end and date_only
    if exclusive:
        parsed += timedelta(days=1)
    return parsed.astimezone(timezone.utc), exclusive


def _time_range(
    start_time: str | date | datetime | None,
    end_time: str | date | datetime | None,
) -> tuple[tuple[datetime, bool] | None, tuple[datetime, bool] | None]:
    start = _timestamp_boundary(start_time)
    end = _timestamp_boundary(end_time, end=True)
    if start is not None and end is not None and (
        start[0] > end[0] or (start[0] == end[0] and end[1])
    ):
        raise ValueError("开始时间不能晚于结束时间。")
    return start, end


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        normalized = value.strip()
        legacy_zone_suffix = " Asia/Shanghai"
        try:
            if normalized.endswith(legacy_zone_suffix):
                parsed = datetime.fromisoformat(
                    normalized[:-len(legacy_zone_suffix)].strip()
                ).replace(tzinfo=_SHANGHAI)
            else:
                parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _filter_tags(values: str | list[str] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [value.strip() for value in values.split(",") if value.strip()]
    return _tags(values)


def _bookmark_view(bookmark: dict[str, Any]) -> dict[str, Any]:
    result = dict(bookmark)
    result.setdefault("note", "")
    result.setdefault("tags", [])
    return result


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
        note: str = "",
    ) -> dict[str, Any]:
        conversation_key = _identifier(conversation_id, "会话标识")
        if isinstance(message_index, bool) or not isinstance(message_index, int) or message_index < 0:
            raise ValueError("消息序号必须是非负整数。")
        normalized_tags = _tags(tags)
        normalized_note = _note(note)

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
            "note": normalized_note,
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
                return _bookmark_view(existing)
            bookmarks.append(snapshot)
            return _bookmark_view(snapshot)

        return self._store.update(add)

    def get(self, bookmark_id: str) -> dict[str, Any]:
        target = _identifier(bookmark_id, "收藏标识")
        bookmark = next((
            item for item in self._store.read().get("bookmarks", [])
            if item.get("id") == target
        ), None)
        if bookmark is None:
            raise KeyError("未找到该收藏。")
        return _bookmark_view(bookmark)

    def list(
        self,
        tag: str | None = None,
        *,
        tags: str | list[str] | None = None,
        conversation_id: str | None = None,
        sender: str | None = None,
        start_time: str | date | datetime | None = None,
        end_time: str | date | datetime | None = None,
    ) -> list[dict[str, Any]]:
        tag_filters = _filter_tags(tags)
        if tag is not None and str(tag).strip():
            tag_filters.extend(_filter_tags(str(tag)))
        normalized_conversation = str(conversation_id or "").strip()
        normalized_sender = str(sender or "").strip().casefold()
        start, end = _time_range(start_time, end_time)

        bookmarks = self._store.read().get("bookmarks", [])
        selected = []
        for bookmark in bookmarks:
            if normalized_conversation and bookmark.get("conversation_id") != normalized_conversation:
                continue
            if normalized_sender:
                role = str(bookmark.get("role") or "").strip().casefold()
                role_filter = {
                    "客户": "customer", "customer": "customer",
                    "客服": "operator", "operator": "operator",
                }.get(normalized_sender)
                sender_values = (bookmark.get("sender"),)
                if role == "customer":
                    sender_values += (bookmark.get("follower_id"), bookmark.get("contact"))
                if role_filter is not None:
                    if role != role_filter:
                        continue
                elif not any(
                    normalized_sender in str(value or "").casefold() for value in sender_values
                ):
                    continue
            bookmark_tags = {
                str(value).casefold() for value in bookmark.get("tags", [])
            }
            if any(value.casefold() not in bookmark_tags for value in tag_filters):
                continue
            if start is not None or end is not None:
                message_time = _parse_timestamp(bookmark.get("message_created_at"))
                if message_time is None:
                    continue
                if start is not None and message_time < start[0]:
                    continue
                if end is not None:
                    if end[1] and message_time >= end[0]:
                        continue
                    if not end[1] and message_time > end[0]:
                        continue
            selected.append(_bookmark_view(bookmark))

        return sorted(
            selected,
            key=lambda item: (str(item.get("created_at") or ""), str(item.get("id") or "")),
            reverse=True,
        )

    def update(
        self,
        bookmark_id: str,
        *,
        tags: list[str] | None | object = _UNSET,
        note: str | None | object = _UNSET,
    ) -> dict[str, Any]:
        target = _identifier(bookmark_id, "收藏标识")
        normalized_tags = _tags(tags) if tags is not _UNSET and tags is not None else _UNSET
        normalized_note = _note(note) if note is not _UNSET and note is not None else _UNSET

        def apply(state: dict) -> dict[str, Any]:
            bookmark = next((
                item for item in state.setdefault("bookmarks", [])
                if item.get("id") == target
            ), None)
            if bookmark is None:
                raise KeyError("未找到该收藏。")
            if normalized_tags is not _UNSET:
                bookmark["tags"] = normalized_tags
            if normalized_note is not _UNSET:
                bookmark["note"] = normalized_note
            return _bookmark_view(bookmark)

        return self._store.update(apply)

    def update_tags(self, bookmark_id: str, tags: list[str]) -> dict[str, Any]:
        return self.update(bookmark_id, tags=tags)

    def update_note(self, bookmark_id: str, note: str) -> dict[str, Any]:
        return self.update(bookmark_id, note=note)

    def context(self, bookmark_id: str, window: int = 5) -> dict[str, Any]:
        bookmark = self.get(bookmark_id)
        if isinstance(window, bool) or not isinstance(window, int) or not 0 <= window <= 100:
            raise ValueError("上下文窗口必须是 0 至 100 的整数。")

        conversation = self._service_inbox.get_conversation(bookmark["conversation_id"])
        if conversation is None:
            raise KeyError("未找到收藏对应的源会话。")
        source_index = bookmark.get("message_index")
        messages = conversation.get("messages", [])
        if (
            isinstance(source_index, bool)
            or not isinstance(source_index, int)
            or not isinstance(messages, list)
            or source_index < 0
            or source_index >= len(messages)
            or not isinstance(messages[source_index], dict)
        ):
            raise KeyError("未找到收藏对应的源消息。")

        start = max(0, source_index - window)
        end = min(len(messages), source_index + window + 1)
        context_messages = [
            self._context_message(message, index, conversation, source_index)
            for index, message in enumerate(messages[start:end], start=start)
            if isinstance(message, dict)
        ]
        return {
            "bookmark": bookmark,
            "messages": context_messages,
            "has_more_before": start > 0,
            "has_more_after": end < len(messages),
        }

    def delete(self, bookmark_id: str) -> dict[str, Any]:
        target = _identifier(bookmark_id, "收藏标识")

        def remove(state: dict) -> dict[str, Any]:
            bookmarks = state.setdefault("bookmarks", [])
            bookmark = next((item for item in bookmarks if item.get("id") == target), None)
            if bookmark is None:
                raise KeyError("未找到该收藏。")
            bookmarks.remove(bookmark)
            return _bookmark_view(bookmark)

        return self._store.update(remove)

    @staticmethod
    def _context_message(
        message: dict[str, Any],
        index: int,
        conversation: dict[str, Any],
        source_index: int,
    ) -> dict[str, Any]:
        role = str(message.get("role") or "").strip().lower()
        operator = str(message.get("operator") or "").strip()
        if role == "customer":
            sender = str(conversation.get("follower_id") or "")
        elif role == "operator":
            sender = operator
        else:
            sender = ""
        message_id = message.get("message_id") or message.get("platform_message_id") or ""
        return {
            "index": index,
            "message_id": str(message_id),
            "role": role,
            "sender": sender,
            "created_at": str(message.get("created_at") or ""),
            "text": str(message.get("text") or ""),
            "is_source": index == source_index,
        }
