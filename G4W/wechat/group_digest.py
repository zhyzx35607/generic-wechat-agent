"""Local, group-scoped Markdown exports for WeChat chat history."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import re
from pathlib import Path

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


def _message_datetime(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        timestamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=SHANGHAI)
    return timestamp.astimezone(SHANGHAI)


def _selected_messages(
    records: list[dict], account_id: str, group_id: str, start: date, end: date,
) -> list[tuple[datetime, str, str, str]]:
    selected = []
    for record in records:
        if (
            str(record.get("accountId") or "").strip() != account_id
            or str(record.get("groupId") or "").strip() != group_id
        ):
            continue
        timestamp = _message_datetime(record.get("receivedAt"))
        if timestamp is None or not start <= timestamp.date() <= end:
            continue
        text_value = record.get("text")
        if not isinstance(text_value, str) or not text_value.strip():
            continue
        text = text_value
        sender_id = str(record.get("senderId") or "未知成员").strip() or "未知成员"
        message_id = str(record.get("messageId") or "").strip()
        selected.append((timestamp, sender_id, text, message_id))
    selected.sort(key=lambda item: item[0])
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


def _source_label(timestamp: datetime, sender_id: str, message_id: str = "") -> str:
    source = f"{timestamp:%Y-%m-%d %H:%M:%S} · {_safe_inline(sender_id)}"
    safe_message_id = _safe_inline(message_id).replace("`", "")
    if safe_message_id:
        source += f" · 消息 ID：`{safe_message_id}`"
    return source


def _normalize_messages(
    messages: list[tuple[datetime, str, str] | tuple[datetime, str, str, str]],
) -> list[tuple[datetime, str, str, str]]:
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
    messages: list[tuple[datetime, str, str] | tuple[datetime, str, str, str]],
) -> str:
    messages = _normalize_messages(messages)
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    safe_group_id = _safe_inline(group_id).replace("`", "")
    lines = [
        f"# 群聊摘要：{date_label}",
        "",
        f"- 群 ID：`{safe_group_id}`",
        f"- 消息数：{len(messages)}",
        "",
    ]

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
            owners_and_deadlines.append((f"期限：{deadline}", source))
        for task in fields["task"]:
            owner = "、".join(fields["owner"]) or "未明确标注"
            deadline = "、".join(fields["deadline"]) or "未明确标注"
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
    current_day = None
    for timestamp, sender_id, text, _message_id in messages:
        if timestamp.date() != current_day:
            current_day = timestamp.date()
            lines.extend([f"### {current_day.isoformat()}", ""])
        safe_sender = re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", _safe_inline(sender_id))
        lines.extend([f"### {timestamp:%H:%M:%S} · {safe_sender}", "", _quote_text(text), ""])
    return "\n".join(lines).rstrip() + "\n"


def create_group_digest(
    records: list[dict], account_id: str, group_id: str, arguments: str, state_dir: Path,
) -> str:
    start, end = parse_date_range(arguments)
    messages = _selected_messages(records, account_id, group_id, start, end)
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    if not messages:
        return f"所选日期（{date_label}）没有本群已记录的消息，未生成摘要文件。"

    group_label = re.sub(r"[^A-Za-z0-9._-]+", "_", group_id).strip("._-")[:48] or "group"
    group_hash = hashlib.sha256(group_id.encode("utf-8")).hexdigest()[:10]
    account_hash = hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:10]
    generated_at = datetime.now(SHANGHAI).strftime("%Y%m%d-%H%M%S-%f")
    export_dir = Path(state_dir) / "group-digests"
    export_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{group_label}-{group_hash}-{account_hash}-{start.isoformat()}-{end.isoformat()}-{generated_at}.md"
    destination = export_dir / filename
    markdown = render_markdown(group_id, start, end, messages)
    destination.write_text(markdown, encoding="utf-8")
    return f"{markdown}📄 Markdown 导出路径：{destination}"
