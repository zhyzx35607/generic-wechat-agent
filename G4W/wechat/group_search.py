"""Search locally recorded WeChat group messages."""

from __future__ import annotations

from datetime import date, datetime
import re

from .group_digest import _message_datetime


_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_USAGE = "用法：/群搜 <关键词> YYYY-MM-DD [YYYY-MM-DD]"


def parse_search_arguments(arguments: str) -> tuple[str, date, date]:
    parts = str(arguments or "").split()
    date_count = 2 if len(parts) >= 3 and all(_DATE_PATTERN.fullmatch(part) for part in parts[-2:]) else 1
    if len(parts) <= date_count or not _DATE_PATTERN.fullmatch(parts[-1]):
        raise ValueError(_USAGE)
    keyword = " ".join(parts[:-date_count]).strip()
    if not keyword:
        raise ValueError(_USAGE)
    date_parts = parts[-date_count:]
    try:
        start = date.fromisoformat(date_parts[0])
        end = date.fromisoformat(date_parts[-1])
    except ValueError as error:
        raise ValueError("日期无效，请使用 YYYY-MM-DD 格式。") from error
    if end < start:
        raise ValueError("结束日期不能早于开始日期。")
    return keyword, start, end


def _selected_messages(
    records: list[dict], account_id: str, group_id: str, keyword: str, start: date, end: date,
) -> list[tuple[datetime, str, str]]:
    needle = keyword.casefold()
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
        text = str(record.get("text") or "")
        if needle not in text.casefold():
            continue
        sender_id = str(record.get("senderId") or "未知成员").strip() or "未知成员"
        selected.append((timestamp, sender_id, text))
    selected.sort(key=lambda item: item[0])
    return selected


def _safe_sender(sender_id: str) -> str:
    return re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", sender_id).strip()


def _render_results(
    keyword: str, start: date, end: date, messages: list[tuple[datetime, str, str]],
) -> str:
    date_label = start.isoformat() if start == end else f"{start.isoformat()} 至 {end.isoformat()}"
    if not messages:
        return f"所选日期范围（{date_label}）没有包含关键词「{keyword}」的本群已记录消息。"

    lines = [
        f"🔎 群消息搜索：{keyword}",
        f"日期范围：{date_label}（北京时间）",
        f"匹配消息：{len(messages)} 条",
        "",
    ]
    for timestamp, sender_id, text in messages:
        lines.extend([f"[{timestamp:%Y-%m-%d %H:%M:%S}] {_safe_sender(sender_id)}", text, ""])
    return "\n".join(lines).rstrip()


def create_group_search(
    records: list[dict], account_id: str, group_id: str, arguments: str,
) -> str:
    keyword, start, end = parse_search_arguments(arguments)
    messages = _selected_messages(records, account_id, group_id, keyword, start, end)
    return _render_results(keyword, start, end, messages)
