"""Local iCalendar serialization for explicitly recorded group todos."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_DATE_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
    r"(?:[Zz]|[+-]\d{2}:\d{2})?\Z"
)
_RELATIVE_DEADLINE = re.compile(
    r"(?P<day>大后天|今天|明天|后天|昨天|前天)"
    r"(?:早上|上午|中午|下午|晚上)?(?:交付|提交|完成)?\Z"
)
_DAY_OFFSETS = {"前天": -2, "昨天": -1, "今天": 0, "明天": 1, "后天": 2, "大后天": 3}
_INVALID_TEXT = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class CalendarTodo:
    task: str
    owner: str
    deadline: date | datetime | str | None
    source: str = ""
    evidence: str = ""
    message_id: str = ""
    received_at: datetime | None = None
    task_index: int = 1


@dataclass(frozen=True)
class CalendarExport:
    content: bytes
    exported_count: int
    skipped_count: int


def _configured_timezone(timezone_name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(timezone_name) if timezone_name else None
    except (ValueError, ZoneInfoNotFoundError):
        return None


def _localize(timestamp: datetime, target_timezone: ZoneInfo | None) -> datetime | None:
    if timestamp.tzinfo is not None and timestamp.utcoffset() is not None:
        return timestamp
    if target_timezone is None:
        return None
    first = timestamp.replace(tzinfo=target_timezone, fold=0)
    second = timestamp.replace(tzinfo=target_timezone, fold=1)
    if first.utcoffset() != second.utcoffset():
        return None
    restored = first.astimezone(timezone.utc).astimezone(target_timezone).replace(tzinfo=None)
    return first if restored == timestamp else None


def resolve_calendar_deadline(
    deadline: date | datetime | str | None,
    *,
    received_at: datetime | None = None,
    timezone_name: str = "",
) -> date | datetime | None:
    target_timezone = _configured_timezone(timezone_name)
    if isinstance(deadline, datetime):
        return _localize(deadline, target_timezone)
    if isinstance(deadline, date):
        return deadline
    if not isinstance(deadline, str):
        return None
    value = deadline.strip()
    try:
        if _DATE.fullmatch(value):
            return date.fromisoformat(value)
        if _DATE_TIME.fullmatch(value):
            timestamp = datetime.fromisoformat(value.replace("z", "+00:00").replace("Z", "+00:00"))
            return _localize(timestamp, target_timezone)
    except ValueError:
        return None
    relative = _RELATIVE_DEADLINE.fullmatch(value)
    if (
        relative is None
        or target_timezone is None
        or received_at is None
        or received_at.tzinfo is None
        or received_at.utcoffset() is None
    ):
        return None
    try:
        source_day = received_at.astimezone(target_timezone).date()
        return source_day + timedelta(days=_DAY_OFFSETS[relative.group("day")])
    except (OverflowError, ValueError):
        return None


def _escape_text(value: str) -> str:
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _INVALID_TEXT.sub("", text)
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def _fold_line(line: str) -> str:
    physical_lines = []
    current = ""
    current_size = 0
    for character in line:
        character_size = len(character.encode("utf-8"))
        if current_size + character_size > 75:
            physical_lines.append(current)
            current = " "
            current_size = 1
        current += character
        current_size += character_size
    physical_lines.append(current)
    return "\r\n".join(physical_lines)


def _utc_value(timestamp: datetime) -> str:
    return timestamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _uid(todo: CalendarTodo, deadline: date | datetime, account_id: str, group_id: str) -> str:
    identity = [
        account_id, group_id, todo.message_id, todo.task_index, todo.task, todo.owner, deadline.isoformat(),
    ]
    if not todo.message_id:
        identity.extend([todo.source, todo.evidence])
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{hashlib.sha256(encoded).hexdigest()}@g4w.local"


def render_todo_calendar(
    todos: Iterable[CalendarTodo],
    *,
    account_id: str,
    group_id: str,
    timezone_name: str = "",
    generated_at: datetime | None = None,
) -> CalendarExport:
    stamp = generated_at if generated_at is not None else datetime.now(timezone.utc)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("日历生成时间必须包含时区。")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//G4W//群待办日历//ZH", "CALSCALE:GREGORIAN"]
    exported_count = 0
    skipped_count = 0
    for todo in todos:
        deadline = resolve_calendar_deadline(
            todo.deadline, received_at=todo.received_at, timezone_name=timezone_name,
        )
        if deadline is None:
            skipped_count += 1
            continue
        if isinstance(deadline, datetime):
            date_lines = [f"DTSTART:{_utc_value(deadline)}"]
        else:
            try:
                next_day = deadline + timedelta(days=1)
            except OverflowError:
                skipped_count += 1
                continue
            date_lines = [
                f"DTSTART;VALUE=DATE:{deadline:%Y%m%d}",
                f"DTEND;VALUE=DATE:{next_day:%Y%m%d}",
            ]
        source_stamp = todo.received_at
        if source_stamp is None or source_stamp.tzinfo is None or source_stamp.utcoffset() is None:
            source_stamp = stamp
        description = f"负责人：{todo.owner or '未明确标注'}\n来源：{todo.source}"
        if todo.message_id:
            description += f"\n消息 ID：{todo.message_id}"
        description += f"\n原文证据：\n{todo.evidence}"
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{_uid(todo, deadline, account_id, group_id)}",
            f"DTSTAMP:{_utc_value(stamp)}",
            *date_lines,
            f"SUMMARY:{_escape_text(todo.task)}",
            f"DESCRIPTION:{_escape_text(description)}",
            "END:VEVENT",
        ])
        exported_count += 1
    lines.append("END:VCALENDAR")
    content = ("\r\n".join(_fold_line(line) for line in lines) + "\r\n").encode("utf-8")
    return CalendarExport(content, exported_count, skipped_count)
