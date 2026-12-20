"""Local, group-scoped Markdown exports for WeChat chat history."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo
import hashlib
import re
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..core.storage import JsonStore


SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_LABELED_FIELD = re.compile(
    r"(?P<label>已确认决定|讨论主题|待办事项|行动项|待办期限|负责人|截止日期|截止时间|主题|决定|决议|待办|任务|期限|owner)"
    r"\s*[:：]\s*(?P<value>[^。\n；;!?！？]+)",
    re.IGNORECASE,
)
_FIELD_GROUPS = {
    "topic": {"讨论主题", "主题"},
    "decision": {"已确认决定", "决定", "决议"},
    "task": {"待办事项", "待办", "行动项", "任务"},
    "owner": {"负责人", "owner"},
    "deadline": {"待办期限", "截止日期", "截止时间", "期限"},
}
_RELATIVE_DEADLINE = re.compile(
    r"(?P<day>大后天|今天|明天|后天|昨天|前天)"
    r"(?:早上|上午|中午|下午|晚上)?(?:交付|提交|完成)?\Z"
)
_DAY_OFFSETS = {"前天": -2, "昨天": -1, "今天": 0, "明天": 1, "后天": 2, "大后天": 3}


class GroupMessageStore:
    """Durable inbound text history used for group digest exports."""

    def __init__(self, path: str | Path) -> None:
        self.store = JsonStore(Path(path), {"messages": []})

    def record(
        self,
        account_id: str,
        group_id: str,
        message_id: str,
        sender_id: str,
        received_at: str,
        text: str,
    ) -> dict | None:
        account_id = str(account_id or "").strip()
        group_id = str(group_id or "").strip()
        message_id = str(message_id or "").strip()
        text = str(text or "").strip()
        if not account_id or not group_id or not message_id or not text:
            return None
        message = {
            "accountId": account_id,
            "groupId": group_id,
            "messageId": message_id,
            "senderId": str(sender_id or "未知成员").strip() or "未知成员",
            "receivedAt": str(received_at or "").strip(),
            "text": text,
        }

        def add(state):
            messages = state.setdefault("messages", [])
            for existing in messages:
                if (
                    existing.get("accountId") == account_id
                    and existing.get("groupId") == group_id
                    and existing.get("messageId") == message_id
                ):
                    return existing
            messages.append(message)
            return message

        return self.store.update(add)

    def list_for_group(self, account_id: str, group_id: str) -> list[dict]:
        account_id = str(account_id or "").strip()
        group_id = str(group_id or "").strip()
        return [
            message
            for message in self.store.read().get("messages", [])
            if message.get("accountId") == account_id and message.get("groupId") == group_id
        ]


def parse_date_range(arguments: str) -> tuple[date, date]:
    parts = str(arguments or "").split()
    if len(parts) not in (1, 2) or any(not _DATE_PATTERN.fullmatch(part) for part in parts):
        raise ValueError("用法：/群摘要 YYYY-MM-DD [YYYY-MM-DD]")
    try:
        start = date.fromisoformat(parts[0])
        end = date.fromisoformat(parts[1]) if len(parts) == 2 else start
    except ValueError as error:
        raise ValueError("日期无效，请使用 YYYY-MM-DD 格式。") from error
    if end < start:
        raise ValueError("结束日期不能早于开始日期。")
    return start, end


def _parse_message_timestamp(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _message_datetime(value) -> datetime | None:
    timestamp = _parse_message_timestamp(value)
    if timestamp is None:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=SHANGHAI)
    return timestamp.astimezone(SHANGHAI)


def _digest_timezone(name: str) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return None


def _format_deadline(
    deadline: str, timestamp: datetime | None, target_timezone: tzinfo | None, timezone_name: str,
) -> str:
    try:
        datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        return deadline
    except ValueError:
        pass
    relative = _RELATIVE_DEADLINE.fullmatch(deadline)
    if relative is None:
        reason = "请确认具体日期"
    elif timestamp is None:
        reason = "缺少有效的原消息时间"
    elif timestamp.tzinfo is None or timestamp.utcoffset() is None:
        reason = "原消息时间缺少时区"
    elif target_timezone is None:
        reason = "未配置时区" if not timezone_name.strip() else "配置的时区无效"
    else:
        source_day = timestamp.astimezone(target_timezone).date()
        deadline_day = source_day + timedelta(days=_DAY_OFFSETS[relative.group("day")])
        return f"{deadline}（{deadline_day.isoformat()}）"
    return f"{deadline}（日期不确定：{reason}）"


def _selected_messages(
    records: list[dict], account_id: str, group_id: str, start: date, end: date,
    target_timezone: tzinfo = SHANGHAI,
) -> list[tuple[datetime | None, str, str, str]]:
    selected = []
    for record in records:
        if (
            str(record.get("accountId") or "").strip() != account_id
            or str(record.get("groupId") or "").strip() != group_id
        ):
            continue
        timestamp = _parse_message_timestamp(record.get("receivedAt"))
        if timestamp is not None and timestamp.tzinfo is not None and timestamp.utcoffset() is not None:
            calendar_time = timestamp.astimezone(target_timezone)
            if not start <= calendar_time.date() <= end:
                continue
        text_value = record.get("text")
        if not isinstance(text_value, str) or not text_value.strip():
            continue
        text = text_value
        sender_id = str(record.get("senderId") or "未知成员").strip() or "未知成员"
        message_id = str(record.get("messageId") or "").strip()
        selected.append((timestamp, sender_id, text, message_id))
    selected.sort(key=lambda item: (
        item[0].timestamp()
        if item[0] is not None and item[0].utcoffset() is not None else float("inf")
    ))
    return selected


def _quote_text(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def _safe_inline(value: str) -> str:
    return re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", value).strip()


def _message_fields(text: str) -> dict[str, list[str]]:
    fields = {name: [] for name in _FIELD_GROUPS}
    labels = {
        label.casefold(): name
        for name, values in _FIELD_GROUPS.items()
        for label in values
    }
    for match in _LABELED_FIELD.finditer(text):
        value = match.group("value").strip(" \t，,；;")
        field = labels[match.group("label").casefold()]
        if value and value not in fields[field]:
            fields[field].append(value)
    return fields


def _source_label(timestamp: datetime | None, sender_id: str, message_id: str = "") -> str:
    source_time = timestamp.strftime("%Y-%m-%d %H:%M:%S") if timestamp else "原消息时间缺失或无效"
    if timestamp is not None and timestamp.tzinfo is None:
        source_time += "（时区缺失）"
    source = f"{source_time} · {_safe_inline(sender_id)}"
    safe_message_id = _safe_inline(message_id).replace("`", "")
    if safe_message_id:
        source += f" · 消息 ID：`{safe_message_id}`"
    return source


def _normalize_messages(
    messages: list[tuple[datetime | None, str, str] | tuple[datetime | None, str, str, str]],
) -> list[tuple[datetime | None, str, str, str]]:
    normalized = []
    for message in messages:
        if len(message) == 3:
            timestamp, sender_id, text = message
            message_id = ""
        elif len(message) == 4:
            timestamp, sender_id, text, message_id = message
        else:
            raise ValueError("消息记录必须是三元组或四元组。")
        normalized.append((timestamp, sender_id, text, message_id))
    return normalized


def render_markdown(
    group_id: str,
    start: date,
    end: date,
    messages: list[tuple[datetime | None, str, str] | tuple[datetime | None, str, str, str]],
    *,
    timezone_name: str = "",
) -> str:
    target_timezone = _digest_timezone(timezone_name)
    messages = [
        (
            timestamp.astimezone(target_timezone or SHANGHAI)
            if timestamp is not None and timestamp.tzinfo is not None else timestamp,
            sender_id, text, message_id,
        )
        for timestamp, sender_id, text, message_id in _normalize_messages(messages)
    ]
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    safe_group_id = _safe_inline(group_id).replace("`", "")
    lines = [
        f"# 群聊摘要：{date_label}",
        "",
        f"- 群 ID：`{safe_group_id}`",
        f"- 消息数：{len(messages)}",
    ]
    if target_timezone is not None:
        lines.append(f"- 日期时区：{target_timezone.key}；相对日期以原消息时间为准，不补充具体时刻。")
    else:
        lines.append("- 日期时区：未配置或无效，不换算相对日期；日期范围筛选仍按 Asia/Shanghai。")
    unknown_count = sum(
        timestamp is None or timestamp.tzinfo is None or timestamp.utcoffset() is None
        for timestamp, *_rest in messages
    )
    if unknown_count:
        lines.append(f"- 日期范围待确认：{unknown_count} 条原消息时间缺失或无效的消息已保留，无法确认是否属于所选日期范围。")
    lines.append("")

    categorized = [
        (timestamp, sender_id, text, message_id, _message_fields(text))
        for timestamp, sender_id, text, message_id in messages
    ]
    topics = []
    decisions = []
    todos = []
    owners_and_deadlines = []
    for timestamp, sender_id, text, message_id, fields in categorized:
        source = _source_label(timestamp, sender_id, message_id)
        for topic in fields["topic"]:
            topics.append((topic, source))
        for decision in fields["decision"]:
            decisions.append((decision, source))
        for owner in fields["owner"]:
            owners_and_deadlines.append((f"负责人：{owner}", source))
        for deadline in fields["deadline"]:
            owners_and_deadlines.append((
                f"期限：{_format_deadline(deadline, timestamp, target_timezone, timezone_name)}", source,
            ))
        for task in fields["task"]:
            owner = "、".join(fields["owner"]) or "未明确标注"
            deadline = "、".join(
                _format_deadline(value, timestamp, target_timezone, timezone_name)
                for value in fields["deadline"]
            ) or "未明确标注"
            todos.append((f"{task}；负责人：{owner}；期限：{deadline}", source, text))

    sections = (
        ("讨论主题", topics, "未找到明确标注的主题，请查看原始消息。"),
        ("已确认决定", decisions, "未找到明确标注的决定。"),
        ("明确标注的负责人和期限", owners_and_deadlines, "未找到明确标注的负责人或期限。"),
    )
    for title, items, empty_message in sections:
        lines.extend([f"## {title}", ""])
        if items:
            lines.extend(f"- {detail}（来源：{source}）" for detail, source in items)
        else:
            lines.append(f"- {empty_message}")
        lines.append("")

    lines.extend(["## 待办事项", ""])
    if todos:
        for detail, source, evidence in todos:
            lines.append(f"- {detail}（来源：{source}）")
            lines.append("  原文证据：")
            lines.extend(
                f"  > {line}" if line else "  >"
                for line in evidence.splitlines()
            )
    else:
        lines.append("- 未找到明确标注的待办事项。")
    lines.append("")

    lines.extend(["## 原始消息", ""])
    current_day = ""
    for timestamp, sender_id, text, _message_id in messages:
        has_known_day = timestamp is not None and timestamp.tzinfo is not None and timestamp.utcoffset() is not None
        message_day = timestamp.astimezone(target_timezone or SHANGHAI).date().isoformat() if has_known_day else "日期范围待确认"
        if message_day != current_day:
            current_day = message_day
            lines.extend([f"### {current_day}", ""])
        safe_sender = re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", _safe_inline(sender_id))
        time_label = timestamp.strftime("%H:%M:%S") if timestamp is not None else "原消息时间缺失或无效"
        lines.extend([f"### {time_label} · {safe_sender}", "", _quote_text(text), ""])
    return "\n".join(lines).removesuffix("\n") + "\n"


def create_group_digest(
    records: list[dict], account_id: str, group_id: str, arguments: str, state_dir: Path,
    *,
    timezone_name: str = "",
) -> str:
    start, end = parse_date_range(arguments)
    target_timezone = _digest_timezone(timezone_name)
    messages = _selected_messages(
        records, account_id, group_id, start, end, target_timezone or SHANGHAI,
    )
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    if not messages:
        reply = f"所选日期（{date_label}）没有本群已记录的消息，未生成摘要文件。"
        if target_timezone is None:
            reply += "日期时区未配置或无效，日期范围筛选仍按 Asia/Shanghai。"
        return reply

    group_label = re.sub(r"[^A-Za-z0-9._-]+", "_", group_id).strip("._-")[:48] or "group"
    group_hash = hashlib.sha256(group_id.encode("utf-8")).hexdigest()[:10]
    account_hash = hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:10]
    generated_at = datetime.now(SHANGHAI).strftime("%Y%m%d-%H%M%S-%f")
    export_dir = Path(state_dir) / "group-digests"
    export_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{group_label}-{group_hash}-{account_hash}-{start.isoformat()}-{end.isoformat()}-{generated_at}.md"
    destination = export_dir / filename
    markdown = render_markdown(group_id, start, end, messages, timezone_name=timezone_name)
    destination.write_text(markdown, encoding="utf-8")
    return f"{markdown}📄 Markdown 导出路径：{destination}"
