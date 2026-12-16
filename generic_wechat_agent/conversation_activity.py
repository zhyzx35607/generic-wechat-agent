"""Summarize message activity for one service conversation."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


_SHANGHAI = ZoneInfo("Asia/Shanghai")


def _parse_date(value: str, label: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须使用 YYYY-MM-DD 格式。")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{label}必须使用 YYYY-MM-DD 格式。") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{label}必须使用 YYYY-MM-DD 格式。")
    return parsed


def _message_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(value, timezone.utc)
    else:
        text = str(value or "").strip()
        legacy_zone_suffix = " Asia/Shanghai"
        if text.endswith(legacy_zone_suffix):
            parsed = datetime.fromisoformat(text[:-len(legacy_zone_suffix)].strip())
            parsed = parsed.replace(tzinfo=_SHANGHAI)
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(_SHANGHAI)


def _sender_label(message: Mapping[str, Any], conversation: Mapping[str, Any]) -> str:
    role = str(message.get("role") or "").strip()
    if role == "customer":
        follower_id = str(conversation.get("follower_id") or "").strip()
        return f"客户（{follower_id}）" if follower_id else "客户"
    if role == "operator":
        operator = str(message.get("operator") or "").strip()
        return f"客服（{operator}）" if operator else "客服"
    return f"其他（{role or '未知'}）"


def summarize_conversation_activity(
    conversations: Iterable[Mapping[str, Any]],
    conversation_id: str,
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    """Count messages by Shanghai calendar day and sender for one conversation."""
    first_day = _parse_date(start_date, "开始日期")
    last_day = _parse_date(end_date, "结束日期")
    if first_day > last_day:
        raise ValueError("开始日期不能晚于结束日期。")

    target_id = str(conversation_id or "")
    selected_conversation = None
    for conversation in conversations:
        if not isinstance(conversation, Mapping):
            continue
        if str(conversation.get("id") or "") == target_id:
            selected_conversation = conversation
            break

    days: list[dict[str, Any]] = []
    day_lookup: dict[str, dict[str, Any]] = {}
    current_day = first_day
    while current_day <= last_day:
        date_label = current_day.isoformat()
        day = {"date": date_label, "message_count": 0, "senders": {}}
        days.append(day)
        day_lookup[date_label] = day
        current_day += timedelta(days=1)

    sender_totals: dict[str, int] = {}
    if selected_conversation is not None:
        messages = selected_conversation.get("messages", [])
        if isinstance(messages, list):
            for message in messages:
                if not isinstance(message, Mapping):
                    continue
                try:
                    local_date = _message_datetime(message.get("created_at")).date().isoformat()
                except (TypeError, ValueError, OverflowError, OSError):
                    continue
                day = day_lookup.get(local_date)
                if day is None:
                    continue

                sender = _sender_label(message, selected_conversation)
                day["message_count"] += 1
                day["senders"][sender] = day["senders"].get(sender, 0) + 1
                sender_totals[sender] = sender_totals.get(sender, 0) + 1

    return {
        "conversation_id": target_id,
        "start_date": first_day.isoformat(),
        "end_date": last_day.isoformat(),
        "total_messages": sum(day["message_count"] for day in days),
        "days": days,
        "sender_totals": sender_totals,
    }


__all__ = ["summarize_conversation_activity"]
