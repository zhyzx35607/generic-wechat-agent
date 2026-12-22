"""Local, group-scoped Markdown exports for WeChat chat history."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone, tzinfo
import hashlib
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..core.storage import JsonStore
from .todo_calendar import CalendarTodo, render_todo_calendar


SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_RESCHEDULE_DATETIME_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:[Zz]|[+-]\d{2}:\d{2})?\Z"
)
_COMPLETED = re.compile(
    r"(?:已经|已完成|完成了|做完了|写好了|弄好了|搞定了|已处理|已提交|已发送|"
    r"已经处理|已经提交|已经发送|取消了|不用再|无需再|不必再)"
)
_NEGATED_COMPLETION = re.compile(
    r"(?:尚未|仍未|暂未|还未|还没(?:有)?|没(?:有)?|未)\s*(?:能|成功)?\s*"
    r"(?:完成|做完|写好|弄好|搞定|处理|提交|发送|取消)"
)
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
_DIGEST_USAGE = "用法：/群摘要 YYYY-MM-DD [YYYY-MM-DD] [负责人 自己|ID:<成员标识>|姓名:<姓名>] [回查 <编号> | 导出日历]"
_UNASSIGNED_OWNERS = {"未分配", "待定", "未明确标注", "未指定", "未指派", "待认领", "待确认", "无", "暂无", "none", "unassigned"}


@dataclass(frozen=True)
class DigestTodo:
    task: str
    owners: tuple[str, ...]
    deadlines: tuple[str, ...]
    timestamp: datetime | None
    source: str
    evidence: str
    message_id: str
    task_index: int
    detail: str
    completed: bool = False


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

    def save_todo_snapshot(
        self,
        account_id: str,
        group_id: str,
        start: date,
        end: date,
        owner_selector: str,
        todos: list[DigestTodo],
    ) -> dict:
        account_id = str(account_id or "").strip()
        group_id = str(group_id or "").strip()
        snapshot = {
            "accountId": account_id,
            "groupId": group_id,
            "dateStart": start.isoformat(),
            "dateEnd": end.isoformat(),
            "ownerSelector": str(owner_selector or ""),
            "todos": [
                {
                    "number": number,
                    "task": todo.task,
                    "owners": list(todo.owners),
                    "deadlines": list(todo.deadlines),
                    "timestamp": todo.timestamp.isoformat() if todo.timestamp else None,
                    "source": todo.source,
                    "evidence": todo.evidence,
                    "messageId": todo.message_id,
                    "taskIndex": todo.task_index,
                    "detail": todo.detail,
                    "completed": todo.completed,
                }
                for number, todo in enumerate(todos, start=1)
            ],
        }

        def save(state):
            snapshots = state.setdefault("todoSnapshots", [])
            snapshots[:] = [
                item for item in snapshots
                if item.get("accountId") != account_id or item.get("groupId") != group_id
            ]
            snapshots.append(snapshot)
            return snapshot

        return self.store.update(save)

    def get_todo_snapshot(self, account_id: str, group_id: str) -> dict | None:
        account_id = str(account_id or "").strip()
        group_id = str(group_id or "").strip()
        for snapshot in self.store.read().get("todoSnapshots", []):
            if snapshot.get("accountId") == account_id and snapshot.get("groupId") == group_id:
                return snapshot
        return None

    def get_todo_deadline_override(
        self, account_id: str, group_id: str, message_id: str, task_index: int,
    ) -> dict | None:
        account_id = str(account_id or "").strip()
        group_id = str(group_id or "").strip()
        message_id = str(message_id or "").strip()
        for override in self.store.read().get("todoOverrides", []):
            if (
                override.get("accountId") == account_id
                and override.get("groupId") == group_id
                and override.get("messageId") == message_id
                and override.get("taskIndex") == task_index
            ):
                return override
        return None

    def set_todo_deadline_override(
        self,
        account_id: str,
        group_id: str,
        message_id: str,
        task_index: int,
        previous_deadlines: tuple[str, ...],
        deadline: str,
    ) -> dict:
        account_id = str(account_id or "").strip()
        group_id = str(group_id or "").strip()
        message_id = str(message_id or "").strip()
        override = {
            "accountId": account_id,
            "groupId": group_id,
            "messageId": message_id,
            "taskIndex": int(task_index),
            "previousDeadlines": list(previous_deadlines),
            "deadline": deadline,
            "updatedAt": datetime.now(SHANGHAI).isoformat(),
        }

        def save(state):
            overrides = state.setdefault("todoOverrides", [])
            overrides[:] = [
                item for item in overrides
                if not (
                    item.get("accountId") == account_id
                    and item.get("groupId") == group_id
                    and item.get("messageId") == message_id
                    and item.get("taskIndex") == task_index
                )
            ]
            overrides.append(override)
            return override

        return self.store.update(save)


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


def parse_digest_arguments(arguments: str) -> tuple[date, date, str]:
    parts = str(arguments or "").split()
    selector = ""
    if "负责人" in parts:
        if len(parts) not in (3, 4) or parts[-2] != "负责人":
            raise ValueError(_DIGEST_USAGE)
        selector = parts[-1]
        if selector != "自己" and not (
            selector.startswith(("ID:", "姓名:")) and selector.partition(":")[2]
        ):
            raise ValueError(_DIGEST_USAGE)
        parts = parts[:-2]
    try:
        start, end = parse_date_range(" ".join(parts))
    except ValueError as error:
        if str(error).startswith("用法："):
            raise ValueError(_DIGEST_USAGE) from error
        raise
    return start, end, selector


def _parse_digest_request(arguments: str) -> tuple[date, date, str, int | None, bool]:
    parts = str(arguments or "").split()
    export_calendar = False
    if "导出日历" in parts:
        if parts.count("导出日历") != 1 or parts[-1] != "导出日历":
            raise ValueError(_DIGEST_USAGE)
        export_calendar = True
        parts = parts[:-1]
    lookup_number = None
    if "回查" in parts:
        if export_calendar:
            raise ValueError("导出日历与回查 <编号> 不能同时使用。")
        if parts.count("回查") != 1 or len(parts) < 2 or parts[-2] != "回查":
            raise ValueError(_DIGEST_USAGE)
        number = parts[-1]
        if not number.isdecimal():
            raise ValueError(_DIGEST_USAGE)
        lookup_number = int(number)
        if lookup_number < 1:
            raise ValueError("回查编号必须是大于零的整数。")
        parts = parts[:-2]
    start, end, selector = parse_digest_arguments(" ".join(parts))
    return start, end, selector, lookup_number, export_calendar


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


def _collect_digest_todos(
    messages: list[tuple[datetime | None, str, str, str]],
    target_timezone: tzinfo | None,
    timezone_name: str,
    *,
    display_timezone: tzinfo | None = None,
) -> list[DigestTodo]:
    todos = []
    for timestamp, sender_id, text, message_id in messages:
        fields = _message_fields(text)
        task_count = len(fields["task"])
        source_timezone = display_timezone if display_timezone is not None else target_timezone
        display_time = (
            timestamp.astimezone(source_timezone)
            if timestamp is not None and timestamp.tzinfo is not None and source_timezone is not None
            else timestamp
        )
        source = _source_label(display_time, sender_id, message_id)
        owners = tuple(fields["owner"])
        owner = "、".join(owners) or "未明确标注"
        deadlines = tuple(fields["deadline"])
        deadline = "、".join(
            _format_deadline(value, timestamp, target_timezone, timezone_name)
            for value in deadlines
        ) or "未明确标注"
        for task_index, task in enumerate(fields["task"], start=1):
            todos.append(DigestTodo(
                task=task,
                owners=owners,
                deadlines=deadlines,
                timestamp=timestamp,
                source=source,
                evidence=text,
                message_id=message_id,
                task_index=task_index,
                detail=f"{task}；负责人：{owner}；期限：{deadline}",
                completed=_task_is_completed(text, task, task_count),
            ))
    return todos


def _task_is_completed(text: str, task: str, task_count: int) -> bool:
    if task_count <= 1:
        return _COMPLETED.search(text) is not None and _NEGATED_COMPLETION.search(text) is None

    sentences = re.split(r"[。！？!?；;\n]+", text)
    for sentence in sentences:
        if task not in sentence:
            continue
        if _NEGATED_COMPLETION.search(sentence):
            return False
        if _COMPLETED.search(sentence):
            return True
    return False


def _todo_detail(todo: DigestTodo, deadlines: tuple[str, ...] | None = None) -> str:
    owner = "、".join(todo.owners) or "未明确标注"
    deadline = "、".join(deadlines if deadlines is not None else todo.deadlines) or "未明确标注"
    return f"{todo.task}；负责人：{owner}；期限：{deadline}"


def _apply_todo_overrides(
    todos: list[DigestTodo], message_store: GroupMessageStore | None,
    account_id: str, group_id: str,
) -> list[DigestTodo]:
    if message_store is None:
        return todos
    updated = []
    for todo in todos:
        override = message_store.get_todo_deadline_override(
            account_id, group_id, todo.message_id, todo.task_index,
        )
        if override is None:
            updated.append(todo)
            continue
        deadlines = (str(override.get("deadline") or ""),)
        updated.append(replace(todo, deadlines=deadlines, detail=_todo_detail(todo, deadlines)))
    return updated


def _validated_reschedule_deadline(value: str) -> str:
    value = str(value or "").strip()
    if _DATE_PATTERN.fullmatch(value):
        try:
            date.fromisoformat(value)
        except ValueError as error:
            raise ValueError("新截止时间无效，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS] 格式。") from error
        return value
    if not _RESCHEDULE_DATETIME_PATTERN.fullmatch(value):
        raise ValueError("新截止时间无效，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS] 格式。")
    try:
        deadline = datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as error:
        raise ValueError("新截止时间无效，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS] 格式。") from error
    offset = deadline.utcoffset()
    if offset is not None and abs(offset) > timedelta(hours=14):
        raise ValueError("新截止时间无效，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS] 格式。")
    return value


def reschedule_group_todo(
    records: list[dict], account_id: str, group_id: str, number: int, deadline: str, state_dir: Path,
    *, timezone_name: str = "", message_store: GroupMessageStore | None = None,
) -> str:
    account_id = str(account_id or "").strip()
    group_id = str(group_id or "").strip()
    if not account_id or not group_id:
        raise ValueError("⚠️ 此命令仅群聊可用；当前消息未携带群 ID。")
    if number < 1:
        raise ValueError("待办编号必须是大于零的整数。")
    deadline = _validated_reschedule_deadline(deadline)
    store = message_store or GroupMessageStore(Path(state_dir) / "group-messages.json")
    snapshot = store.get_todo_snapshot(account_id, group_id)
    if snapshot is None:
        raise ValueError("请先在本群生成一次 /群摘要 待办列表，再按列表编号改期。")
    todo = next(
        (item for item in snapshot.get("todos", []) if item.get("number") == number),
        None,
    )
    if todo is None:
        raise ValueError(f"没有待办编号 {number}，无法改期。请先查看本群最近一次 /群摘要 列表。")
    task = str(todo.get("task") or "").strip()
    if todo.get("completed"):
        raise ValueError(f"待办事项「{task}」已完成，不能改期。")
    message_id = str(todo.get("messageId") or "").strip()
    task_index = todo.get("taskIndex")
    if not task or not message_id or not isinstance(task_index, int) or task_index < 1:
        raise ValueError(f"待办编号 {number} 未关联可唯一定位的原始事项，无法改期。")
    previous_deadlines = tuple(
        str(item) for item in todo.get("deadlines", []) if isinstance(item, str) and item
    )
    store.set_todo_deadline_override(
        account_id, group_id, message_id, task_index, previous_deadlines, deadline,
    )
    previous_label = "、".join(previous_deadlines) or "未明确标注"
    return f"✅ 已改期：{task}；截止时间：{previous_label} → {deadline}。"


def _safe_inline(value: str) -> str:
    return re.sub(r"[\r\n\t\x00-\x1f\x7f\u0085\u2028\u2029]+", " ", value).strip()


def _message_fields(text: str) -> dict[str, list[str]]:
    fields = {name: [] for name in _FIELD_GROUPS}
    labels = {
        label.casefold(): name
        for name, values in _FIELD_GROUPS.items()
        for label in values
    }
    for match in _LABELED_FIELD.finditer(text):
        value = _safe_inline(match.group("value").strip(" \t，,；;"))
        field = labels[match.group("label").casefold()]
        if value and value not in fields[field]:
            fields[field].append(value)
    return fields


def _action_blocks(text: str) -> list[tuple[dict[str, list[str]], str]]:
    matches = list(_LABELED_FIELD.finditer(text))
    tasks = [match for match in matches if match.group("label") in _FIELD_GROUPS["task"]]
    if not tasks:
        return []
    owner_first = any(
        match.start() < tasks[0].start() and match.group("label").casefold() in _FIELD_GROUPS["owner"]
        for match in matches
    )
    boundaries = [0]
    for previous, current in zip(tasks, tasks[1:]):
        preceding_owners = [
            match.start() for match in matches
            if previous.start() < match.start() < current.start()
            and match.group("label").casefold() in _FIELD_GROUPS["owner"]
        ]
        boundaries.append(preceding_owners[0] if owner_first and preceding_owners else current.start())
    boundaries.append(len(text))
    return [
        (_message_fields(text[start:end]), text[start:end])
        for start, end in zip(boundaries, boundaries[1:])
    ]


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
    todos: list[DigestTodo] | None = None,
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
    if todos is None:
        todos = _collect_digest_todos(messages, target_timezone, timezone_name)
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
        for todo in todos:
            lines.append(f"- {todo.detail}（来源：{todo.source}）")
            lines.append("  原文证据：")
            lines.extend(
                f"  > {line}" if line else "  >"
                for line in todo.evidence.splitlines()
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


def render_action_checklist(markdown: str) -> str:
    """Format a complete, generated group digest without re-extracting its actions."""
    lines = markdown.split("\n")
    if not lines or not lines[0].startswith(("# 群聊摘要：", "# 群聊待办：")):
        raise ValueError("待办清单需要完整的正式群摘要 Markdown。")
    try:
        header_end = next(index for index, line in enumerate(lines) if line.startswith("## "))
        section_start = next(
            index for index, line in enumerate(lines)
            if line == "## 待办事项"
        )
    except StopIteration as error:
        raise ValueError("群摘要 Markdown 缺少待办事项章节。") from error
    section_end = next(
        (index for index in range(section_start + 1, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    title = "# 群聊待办清单：" + lines[0].partition("：")[2]
    actions = [
        "- [ ] " + line[2:] if line.startswith("- ") and "（来源：" in line else line
        for line in lines[section_start:section_end]
    ]
    result = "\n".join([title, *lines[1:header_end], *actions])
    return result + ("\n" if markdown.endswith("\n") else "")


def _collect_owner_actions(
    messages: list[tuple[datetime | None, str, str, str]],
    selector: str, sender_id: str, member_names: dict[str, str], member_ids: set[str],
    timezone_name: str,
) -> tuple[str, str, dict[str, set[str]], list[DigestTodo], int, int, int]:
    names: dict[str, set[str]] = {}
    for member_id, name in member_names.items():
        names.setdefault(name, set()).add(member_id)
    selected_name = selector.removeprefix("姓名:") if selector.startswith("姓名:") else ""
    target_id = sender_id if selector == "自己" else selector.removeprefix("ID:")
    if selected_name:
        candidates = names.get(selected_name, set())
        if len(candidates) > 1:
            raise ValueError("该姓名对应多名同群成员，存在同名歧义；请使用「负责人 ID:<成员标识>」明确选择。")
        target_id = next(iter(candidates), "")
    if target_id:
        member_ids = member_ids | {target_id}

    target_timezone = _digest_timezone(timezone_name)
    todos = []
    unassigned_count = 0
    unresolved_count = 0
    unknown_time_count = 0
    for timestamp, author_id, text, message_id in messages:
        display_time = (
            timestamp.astimezone(target_timezone or SHANGHAI)
            if timestamp is not None and timestamp.tzinfo is not None else timestamp
        )
        task_index = 0
        for fields, evidence in _action_blocks(text):
            first_task_index = task_index + 1
            task_index += len(fields["task"])
            owners = [
                owner.strip() for value in fields["owner"] for owner in re.split(r"[、,，]", value)
                if owner.strip() and owner.strip().casefold() not in _UNASSIGNED_OWNERS
            ]
            if not owners:
                unassigned_count += 1
                continue
            matched = False
            unresolved = False
            for owner in owners:
                if owner[:3].casefold() == "id:":
                    owner_id = owner[3:]
                elif owner in member_ids:
                    owner_id = owner
                else:
                    candidates = names.get(owner, set())
                    owner_id = next(iter(candidates)) if len(candidates) == 1 else ""
                    unresolved = unresolved or not owner_id
                    if not target_id and selected_name and owner == selected_name:
                        matched = True
                if target_id and owner_id == target_id:
                    matched = True
            unresolved_count += bool(unresolved)
            if not matched:
                continue
            if timestamp is None or timestamp.tzinfo is None or timestamp.utcoffset() is None:
                unknown_time_count += 1
            deadline = "、".join(
                _format_deadline(value, timestamp, target_timezone, timezone_name)
                for value in fields["deadline"]
            ) or "未明确标注"
            source = _source_label(display_time, author_id, message_id)
            task_deadlines = tuple(fields["deadline"])
            task_owners = tuple(fields["owner"])
            for task_offset, task in enumerate(fields["task"]):
                detail = f"{task}；负责人：{'、'.join(fields['owner'])}；期限：{deadline}"
                todos.append(DigestTodo(
                    task=task,
                    owners=task_owners,
                    deadlines=task_deadlines,
                    timestamp=timestamp,
                    source=source,
                    evidence=evidence,
                    message_id=message_id,
                    task_index=first_task_index + task_offset,
                    detail=detail,
                    completed=_task_is_completed(evidence, task, len(fields["task"])),
                ))
    return (
        target_id, selected_name, names, todos,
        unassigned_count, unresolved_count, unknown_time_count,
    )


def _render_owner_actions(
    group_id: str, start: date, end: date,
    messages: list[tuple[datetime | None, str, str, str]],
    selector: str, sender_id: str, member_names: dict[str, str], member_ids: set[str],
    timezone_name: str,
    collected: tuple[str, str, dict[str, set[str]], list[DigestTodo], int, int, int] | None = None,
) -> str:
    selection = collected or _collect_owner_actions(
        messages, selector, sender_id, member_names, member_ids, timezone_name,
    )
    (
        target_id, selected_name, _names, todos,
        unassigned_count, unresolved_count, unknown_time_count,
    ) = selection
    target_timezone = _digest_timezone(timezone_name)
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    lines = [
        f"# 群聊待办：{date_label}", "",
        f"- 群 ID：`{_safe_inline(group_id).replace('`', '')}`",
        f"- 负责人筛选：{_safe_inline(selector)}" + (f"（ID:{_safe_inline(target_id)}）" if selector == "自己" else ""),
    ]
    if target_timezone is not None:
        lines.append(f"- 日期时区：{target_timezone.key}；相对日期以原消息时间为准，不补充具体时刻。")
    else:
        lines.append("- 日期时区：未配置或无效，不换算相对日期；日期范围筛选仍按 Asia/Shanghai。")
    if selected_name and not target_id:
        lines.append("- 仅按负责人原文姓名精确匹配，无法确认成员身份或排除同名；建议明确填写平台成员 ID。")
    lines.extend([
        f"- 匹配待办：{len(todos)} 条",
        f"- 未分配事项：{unassigned_count} 条；未归给任何成员，可不带负责人条件查看详情。",
        f"- 身份待确认：{unresolved_count} 条；包含同名或缺少可靠姓名映射的事项，不擅自归给提问者。",
    ])
    if unknown_time_count:
        lines.append(f"- 日期范围待确认：{unknown_time_count} 条匹配事项的原消息时间缺失或无效，无法确认是否属于所选日期范围。")
    lines.extend(["", "## 待办事项", ""])
    if not todos:
        lines.append("- 未找到该负责人匹配的待办事项。")
    for todo_number, todo in enumerate(todos, start=1):
        lines.extend([f"- {todo.detail}（来源：{todo.source}）", "  原文证据："])
        lines.extend(f"  > {line}" if line else "  >" for line in todo.evidence.splitlines())
        lines.append(f"  回查编号：{todo_number}")
    return "\n".join(lines) + "\n"


def _render_todo_lookup(
    messages: list[tuple[datetime | None, str, str, str]],
    todos: list[DigestTodo],
    lookup_number: int,
    start: date,
    end: date,
    group_id: str,
    selector: str,
    timezone_name: str,
) -> str:
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    scope = f"日期 {date_label}"
    if selector:
        scope += f"、负责人筛选「{_safe_inline(selector)}」"
    if lookup_number > len(todos):
        return f"{scope}下没有待办编号 {lookup_number}，无法回查原文；请复用生成待办清单时的日期和负责人筛选条件。"

    todo = todos[lookup_number - 1]
    detail = todo.detail
    source = todo.source
    source_message_id = todo.message_id
    if not source_message_id:
        return f"待办编号 {lookup_number} 未关联可唯一定位的原始消息，无法回查原文；不会生成或推测原文内容。"
    source_matches = [
        (message_index, message)
        for message_index, message in enumerate(messages)
        if message[3] == source_message_id
    ]
    if len(source_matches) != 1:
        return f"待办编号 {lookup_number} 对应的来源消息无法唯一定位，无法回查原文；不会生成或推测原文内容。"
    message_index, source_message = source_matches[0]
    timestamp, sender_id, text, message_id = source_message
    if not isinstance(text, str) or not text.strip():
        return f"待办编号 {lookup_number} 对应的来源消息原文不可用，无法回查原文；不会生成或推测原文内容。"

    target_timezone = _digest_timezone(timezone_name) or SHANGHAI
    display_time = (
        timestamp.astimezone(target_timezone)
        if timestamp is not None and timestamp.tzinfo is not None else timestamp
    )
    lines = [
        f"# 群聊待办来源回查：{date_label}", "",
        f"- 群 ID：`{_safe_inline(group_id).replace('`', '')}`",
        f"- 待办编号：{lookup_number}",
        f"- 负责人筛选：{_safe_inline(selector) if selector else '无'}",
        f"- 待办事项：{detail}",
        f"- 来源：{source}",
        "", "## 原始消息", "",
        f"### 待办事项：{detail}", "",
        f"#### {_source_label(display_time, sender_id, message_id)}", "",
        _quote_text(text),
        "", "## 相邻消息上下文", "",
    ]
    neighbors = []
    if message_index > 0:
        neighbors.append(("上一条", messages[message_index - 1]))
    if message_index + 1 < len(messages):
        neighbors.append(("下一条", messages[message_index + 1]))
    if not neighbors:
        lines.append("所选日期范围内没有相邻的已记录消息。")
    for relation, (neighbor_time, neighbor_sender, neighbor_text, neighbor_id) in neighbors:
        display_time = (
            neighbor_time.astimezone(target_timezone)
            if neighbor_time is not None and neighbor_time.tzinfo is not None else neighbor_time
        )
        lines.extend([
            f"### {relation} · {_source_label(display_time, neighbor_sender, neighbor_id)}", "",
            _quote_text(neighbor_text), "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def create_group_digest(
    records: list[dict], account_id: str, group_id: str, arguments: str, state_dir: Path,
    *,
    timezone_name: str = "",
    sender_id: str = "",
    member_names: dict[str, str] | None = None,
    message_store: GroupMessageStore | None = None,
) -> str:
    start, end, selector, lookup_number, export_calendar = _parse_digest_request(arguments)
    if selector == "自己" and not sender_id:
        raise ValueError("无法确认当前提问者的平台成员 ID，请使用「负责人 ID:<成员标识>」明确选择。")
    target_timezone = _digest_timezone(timezone_name)
    messages = _selected_messages(
        records, account_id, group_id, start, end, target_timezone or SHANGHAI,
    )
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"

    known_names = {}
    member_ids = set()
    if selector:
        member_ids = {
            str(record.get("senderId") or "").strip() for record in records
            if record.get("accountId") == account_id and record.get("groupId") == group_id
        } | {sender_id}
        known_names = {
            member_id: name.strip() for member_id, name in (member_names or {}).items()
            if member_id in member_ids and isinstance(name, str) and name.strip()
        }

    if lookup_number is not None:
        if selector:
            todos = _collect_owner_actions(
                messages, selector, sender_id, known_names, member_ids, timezone_name,
            )[3]
        else:
            todos = _collect_digest_todos(messages, target_timezone, timezone_name)
        todos = _apply_todo_overrides(todos, message_store, account_id, group_id)
        return _render_todo_lookup(
            messages, todos, lookup_number, start, end, group_id, selector, timezone_name,
        )

    if not messages:
        reply = f"所选日期（{date_label}）没有本群已记录的消息，未生成摘要文件。"
        if target_timezone is None:
            reply += "日期时区未配置或无效，日期范围筛选仍按 Asia/Shanghai。"
        if export_calendar:
            reply += "\n已导出：0 条；跳过：0 条。没有可导出的明确日期，未生成日历文件。"
        return reply

    if selector:
        owner_selection = _collect_owner_actions(
            messages, selector, sender_id, known_names, member_ids, timezone_name,
        )
        markdown = _render_owner_actions(
            group_id, start, end, messages, selector, sender_id, known_names, member_ids, timezone_name,
            collected=owner_selection,
        )
        todos = owner_selection[3]
    else:
        todos = _collect_digest_todos(
            messages, target_timezone, timezone_name, display_timezone=target_timezone or SHANGHAI,
        )
        todos = _apply_todo_overrides(todos, message_store, account_id, group_id)
        markdown = render_markdown(
            group_id, start, end, messages, timezone_name=timezone_name, todos=todos,
        )

    group_label = re.sub(r"[^A-Za-z0-9._-]+", "_", group_id).strip("._-")[:48] or "group"
    group_hash = hashlib.sha256(group_id.encode("utf-8")).hexdigest()[:10]
    account_hash = hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:10]
    generated_at = datetime.now(SHANGHAI).strftime("%Y%m%d-%H%M%S-%f")
    export_dir = Path(state_dir) / "group-digests"
    export_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{group_label}-{group_hash}-{account_hash}-{start.isoformat()}-{end.isoformat()}-{generated_at}.md"
    destination = export_dir / filename
    destination.write_text(markdown, encoding="utf-8")
    if message_store is not None:
        message_store.save_todo_snapshot(account_id, group_id, start, end, selector, todos)
    reply = f"{markdown}📄 Markdown 导出路径：{destination}"
    if not export_calendar:
        return reply

    calendar_export = render_todo_calendar(
        (
            CalendarTodo(
                task=todo.task,
                owner="、".join(todo.owners) or "未明确标注",
                deadline=todo.deadlines[0] if len(todo.deadlines) == 1 else None,
                source=todo.source,
                evidence=todo.evidence,
                message_id=todo.message_id,
                received_at=todo.timestamp,
                task_index=todo.task_index,
            )
            for todo in todos
        ),
        account_id=account_id,
        group_id=group_id,
        timezone_name=timezone_name,
        generated_at=datetime.now(SHANGHAI),
    )
    reply += f"\n已导出：{calendar_export.exported_count} 条；跳过：{calendar_export.skipped_count} 条（无明确可用日期）。"
    if calendar_export.exported_count == 0:
        return reply + "没有可导出的明确日期，未生成日历文件。"

    calendar_dir = Path(state_dir) / "group-calendars"
    calendar_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if calendar_dir.is_symlink():
        raise ValueError("日历导出目录不能是符号链接。")
    os.chmod(calendar_dir, 0o700)
    calendar_destination = calendar_dir / f"{filename.removesuffix('.md')}.ics"
    descriptor = os.open(calendar_destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as calendar_file:
        calendar_file.write(calendar_export.content)
    os.chmod(calendar_destination, 0o600)
    return (
        f"{reply}\n日历文件仅保存在本机私有目录，不生成公开链接或自动转发。"
        f"\n📅 日历导出路径：{calendar_destination}"
    )
