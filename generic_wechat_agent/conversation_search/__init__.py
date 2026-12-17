"""Search messages stored in WeChat service conversations."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


_SHANGHAI = ZoneInfo("Asia/Shanghai")
_CONTACT_FIELDS = (
    "follower_id", "contact", "contact_name", "customer_name", "follower_name",
    "display_name", "nickname", "real_name", "name",
)


def _created_at_key(value: Any) -> tuple[int, float, str]:
    try:
        text = str(value or "")
        timestamp = _message_time(value).timestamp()
    except Exception:
        try:
            text = str(value or "")
        except Exception:
            text = ""
        return (0, 0.0, text)
    return (1, timestamp, "")


def _message_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(value, timezone.utc)
    else:
        text = str(value or "").strip()
        if text.endswith(" Asia/Shanghai"):
            parsed = datetime.fromisoformat(text[:-len(" Asia/Shanghai")].strip())
        else:
            try:
                timestamp = float(text)
            except (TypeError, ValueError):
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            else:
                parsed = datetime.fromtimestamp(timestamp, timezone.utc)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(
                tzinfo=_SHANGHAI if text.endswith(" Asia/Shanghai") else timezone.utc,
            )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _time_boundary(
    value: str | date | datetime | None, *, end: bool = False,
) -> tuple[datetime, bool] | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None

    date_only = False
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min, _SHANGHAI)
        date_only = True
    else:
        normalized = str(value).strip()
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

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=_SHANGHAI)
    exclusive = end and date_only
    if exclusive:
        parsed += timedelta(days=1)
    return parsed.astimezone(timezone.utc), exclusive


def _contact_matches(conversation: Mapping[str, Any], contact: str) -> bool:
    return any(
        contact in str(conversation.get(field) or "").casefold()
        for field in _CONTACT_FIELDS
    )


def _conversation_matches(conversation: Mapping[str, Any], term: str) -> bool:
    if any(
        str(conversation.get(field) or "").casefold() == term
        for field in ("id", "conversation_id")
    ):
        return True
    return any(
        term in str(conversation.get(field) or "").casefold()
        for field in _CONTACT_FIELDS
    )


def _sender_matches(role: str, message_sender: Any, sender_filter: str) -> bool:
    role_filter = {"客户": "customer", "客服": "operator"}.get(sender_filter)
    if role_filter is not None:
        return role == role_filter
    return sender_filter in str(message_sender or "").casefold()


def _context_message(message: Mapping[str, Any], index: int) -> dict[str, Any]:
    return {**message, "message_index": index}


def _snippet(text: str, match_at: int, match_length: int, limit: int = 180) -> str:
    if len(text) <= limit:
        return text
    start = max(0, match_at - max(0, (limit - match_length) // 2))
    start = min(start, len(text) - limit + 2)
    end = min(len(text), start + limit - 2)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def search_messages(
    conversations: Iterable[Mapping[str, Any]], keyword: str = "", limit: int = 100,
    *, contact: str | None = None, start_time: str | date | datetime | None = None,
    end_time: str | date | datetime | None = None,
    conversation: str | None = None, sender: str | None = None,
    context_window: int = 5,
    context_before: int | None = None, context_after: int | None = None,
) -> list[dict[str, Any]]:
    """Return matching messages newest first, with optional conversation filters."""
    term = str(keyword or "").strip()
    if limit <= 0:
        return []
    contact_filter = str(contact or "").strip().casefold()
    conversation_filter = str(conversation or "").strip().casefold()
    sender_filter = str(sender or "").strip().casefold()
    has_time_filter = any(
        value is not None and not (isinstance(value, str) and not value.strip())
        for value in (start_time, end_time)
    )
    if not term and not any((contact_filter, conversation_filter, sender_filter, has_time_filter)):
        return []
    if isinstance(context_window, bool) or not isinstance(context_window, int) or not 0 <= context_window <= 100:
        raise ValueError("上下文消息数量必须是 0 至 100 的整数。")
    before_window = context_window if context_before is None else context_before
    after_window = context_window if context_after is None else context_after
    for window in (before_window, after_window):
        if isinstance(window, bool) or not isinstance(window, int) or not 0 <= window <= 100:
            raise ValueError("前后文消息数量必须是 0 至 100 的整数。")

    start = _time_boundary(start_time)
    end = _time_boundary(end_time, end=True)
    if start is not None and end is not None and (
        start[0] > end[0] or (start[0] == end[0] and end[1])
    ):
        raise ValueError("开始时间不能晚于结束时间。")

    folded_term = term.casefold()
    matches: list[dict[str, Any]] = []
    for conversation in conversations:
        if not isinstance(conversation, Mapping):
            continue
        if contact_filter and not _contact_matches(conversation, contact_filter):
            continue
        if conversation_filter and not _conversation_matches(conversation, conversation_filter):
            continue
        follower_id = conversation.get("follower_id", "")
        messages = conversation.get("messages", [])
        if not isinstance(messages, list):
            continue
        for index, message in enumerate(messages):
            if not isinstance(message, Mapping):
                continue
            text = str(message.get("text") or "")
            match_at = text.casefold().find(folded_term) if folded_term else 0
            if folded_term and match_at < 0:
                continue
            created_at = message.get("created_at", "")
            if start is not None or end is not None:
                try:
                    message_time = _message_time(created_at)
                except (ValueError, TypeError, OverflowError, OSError):
                    continue
                if start is not None and message_time < start[0]:
                    continue
                if end is not None:
                    if end[1] and message_time >= end[0]:
                        continue
                    if not end[1] and message_time > end[0]:
                        continue
            role = str(message.get("role") or "")
            message_sender = follower_id if role == "customer" else message.get("operator", "")
            if sender_filter and not _sender_matches(role, message_sender, sender_filter):
                continue
            conversation_id = (
                conversation.get("id") or conversation.get("conversation_id") or ""
            )
            matches.append({
                "conversation_id": conversation_id,
                "follower_id": follower_id,
                "platform": conversation.get("platform", ""),
                "status": conversation.get("status", ""),
                "message_index": index,
                "sender": message_sender,
                "role": role,
                "text": text,
                "created_at": created_at,
                "snippet": _snippet(text, match_at, len(term)),
                "before": [
                    _context_message(context_message, context_index)
                    for context_index, context_message in enumerate(
                        messages[max(0, index - before_window):index],
                        start=max(0, index - before_window),
                    )
                    if isinstance(context_message, Mapping)
                ],
                "after": [
                    _context_message(context_message, context_index)
                    for context_index, context_message in enumerate(
                        messages[index + 1:index + after_window + 1],
                        start=index + 1,
                    )
                    if isinstance(context_message, Mapping)
                ],
            })

    matches.sort(key=lambda result: _created_at_key(result["created_at"]), reverse=True)
    return matches[:limit]


__all__ = ["search_messages"]
