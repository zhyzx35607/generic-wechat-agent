"""Build a read-only daily digest for WeChat service conversations."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo


_SHANGHAI = ZoneInfo("Asia/Shanghai")
_NAME_FIELDS = (
    "customer_name",
    "follower_name",
    "display_name",
    "nickname",
    "contact_name",
    "name",
    "follower_id",
)


def _parse_date(value: str) -> date:
    if not isinstance(value, str):
        raise ValueError("摘要日期必须使用 YYYY-MM-DD 格式。")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("摘要日期必须使用 YYYY-MM-DD 格式。") from error
    if parsed.isoformat() != value:
        raise ValueError("摘要日期必须使用 YYYY-MM-DD 格式。")
    return parsed


def _message_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, bool):
        raise ValueError("Invalid message timestamp")
    elif isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(value, timezone.utc)
    else:
        text = str(value or "").strip()
        legacy_zone_suffix = " Asia/Shanghai"
        if text.endswith(legacy_zone_suffix):
            parsed = datetime.fromisoformat(text[:-len(legacy_zone_suffix)].strip())
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                parsed = parsed.replace(tzinfo=_SHANGHAI)
        else:
            try:
                timestamp = float(text)
            except ValueError:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            else:
                parsed = datetime.fromtimestamp(timestamp, timezone.utc)

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(_SHANGHAI)


def _display_name(conversation: Mapping[str, Any], conversation_id: str) -> str:
    for field in _NAME_FIELDS:
        value = conversation.get(field)
        if value not in (None, ""):
            return str(value)
    return conversation_id or "未命名会话"


def _representative_message(message: Mapping[str, Any], timestamp: datetime) -> dict[str, str]:
    return {
        "created_at": timestamp.isoformat(),
        "role": str(message.get("role") or ""),
        "text": str(message.get("text") or message.get("content") or ""),
    }


def generate_daily_digest(
    conversations: Iterable[Mapping[str, Any]], digest_date: str,
) -> dict[str, Any]:
    """Count messages on a Shanghai calendar day and select one message per chat."""
    target_day = _parse_date(digest_date)
    digest_conversations: list[dict[str, Any]] = []
    total_messages = 0

    for conversation in conversations:
        if not isinstance(conversation, Mapping):
            continue
        messages = conversation.get("messages", [])
        if not isinstance(messages, Iterable) or isinstance(messages, (str, bytes, Mapping)):
            continue

        selected_messages: list[tuple[datetime, Mapping[str, Any]]] = []
        for message in messages:
            if not isinstance(message, Mapping):
                continue
            try:
                timestamp = _message_datetime(message.get("created_at"))
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if timestamp.date() == target_day:
                selected_messages.append((timestamp, message))

        if not selected_messages:
            continue

        latest_timestamp, latest_message = max(selected_messages, key=lambda item: item[0])
        representative = next(
            (
                _representative_message(message, timestamp)
                for timestamp, message in sorted(selected_messages, key=lambda item: item[0], reverse=True)
                if str(message.get("text") or message.get("content") or "").strip()
            ),
            _representative_message(latest_message, latest_timestamp),
        )
        conversation_id = str(conversation.get("id") or conversation.get("conversation_id") or "")
        digest_conversations.append({
            "conversation_id": conversation_id,
            "name": _display_name(conversation, conversation_id),
            "message_count": len(selected_messages),
            "representative_message": representative,
        })
        total_messages += len(selected_messages)

    return {
        "date": target_day.isoformat(),
        "timezone": "Asia/Shanghai",
        "total_messages": total_messages,
        "active_conversation_count": len(digest_conversations),
        "conversations": digest_conversations,
    }


def render_daily_digest_markdown(digest: Mapping[str, Any]) -> str:
    """Render a digest returned by :func:`generate_daily_digest` in Chinese."""
    date_label = str(digest.get("date") or "")
    conversations = digest.get("conversations", [])
    if not isinstance(conversations, list):
        conversations = []

    lines = [
        f"# 微信每日会话摘要（{date_label}）",
        "",
        f"- 消息总数：{digest.get('total_messages', 0)}",
        f"- 活跃会话数：{digest.get('active_conversation_count', len(conversations))}",
    ]
    if not conversations:
        lines.extend(["", "当天没有会话消息。"])
        return "\n".join(lines)

    for conversation in conversations:
        if not isinstance(conversation, Mapping):
            continue
        name = str(conversation.get("name") or conversation.get("conversation_id") or "未命名会话")
        message_count = conversation.get("message_count", 0)
        lines.extend([
            "",
            f"## {name}",
            f"- 会话 ID：{conversation.get('conversation_id') or '未提供'}",
            f"- 消息数：{message_count}",
        ])
        representative = conversation.get("representative_message")
        if isinstance(representative, Mapping):
            timestamp = representative.get("created_at")
            role = representative.get("role")
            text = str(representative.get("text") or "")
            if timestamp:
                lines.append(f"- 代表消息时间：{timestamp}")
            if role:
                lines.append(f"- 代表消息角色：{role}")
            lines.extend(["", "**代表消息：**"])
            lines.extend(f"> {line}" if line else ">" for line in text.splitlines() or [""])
    return "\n".join(lines).rstrip()


__all__ = ["generate_daily_digest", "render_daily_digest_markdown"]
