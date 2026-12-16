"""Serialize conversation search results for export."""

from collections.abc import Iterable, Mapping
from datetime import date, datetime
import json
from typing import Any


_RESULT_FIELDS = (
    ("created_at", "时间"),
    ("sender", "发送者"),
    ("role", "角色"),
    ("conversation_id", "会话 ID"),
    ("conversation_name", "会话名称"),
    ("contact", "联系人"),
    ("contact_id", "联系人 ID"),
    ("contact_name", "联系人姓名"),
    ("customer_name", "客户姓名"),
    ("follower_name", "关注者姓名"),
    ("display_name", "显示名称"),
    ("nickname", "昵称"),
    ("real_name", "真实姓名"),
    ("follower_id", "联系人 ID"),
    ("platform", "平台"),
    ("status", "状态"),
    ("message_index", "消息序号"),
)
_MESSAGE_FIELDS = (
    ("created_at", "时间"),
    ("sender", "发送者"),
    ("role", "角色"),
    ("message_index", "消息序号"),
)


def _json_default(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _value_text(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=_json_default)
    return str(value)


def _blockquote(value: Any) -> list[str]:
    text = str(value or "")
    return [f"> {line}" if line else ">" for line in text.splitlines() or [""]]


def _metadata_lines(
    message: Mapping[str, Any],
    fields: tuple[tuple[str, str], ...],
) -> list[str]:
    return [
        f"- {label}：{_value_text(message[key])}"
        for key, label in fields
        if key in message and message[key] is not None and message[key] != ""
    ]


def _context_sender(message: Mapping[str, Any], result: Mapping[str, Any]) -> Any:
    sender = message.get("sender")
    if sender not in (None, ""):
        return sender
    role = message.get("role")
    if role == "customer":
        return message.get("follower_id") or result.get("follower_id") or "客户"
    if role == "operator":
        return message.get("operator") or "客服"
    return ""


def _markdown_message(
    heading: str,
    message: Mapping[str, Any],
    *,
    fields: tuple[tuple[str, str], ...],
) -> list[str]:
    lines = [f"### {heading}", *_metadata_lines(message, fields)]
    lines.extend(["", "**内容：**", *_blockquote(message.get("text", ""))])
    return lines


def _markdown_result(result: Mapping[str, Any], index: int) -> list[str]:
    lines = [f"## 命中 {index}", *_metadata_lines(result, _RESULT_FIELDS), ""]
    lines.extend(_markdown_message("命中消息", result, fields=()))

    for key, heading in (("before", "前文"), ("after", "后文")):
        lines.extend(["", f"### {heading}"])
        context = result.get(key, [])
        if not context:
            lines.append("（无）")
            continue
        for context_index, message in enumerate(context, start=1):
            if not isinstance(message, Mapping):
                continue
            contextual_message = dict(message)
            contextual_message["sender"] = _context_sender(message, result)
            lines.extend([""])
            lines.extend(
                _markdown_message(
                    f"{heading}消息 {context_index}",
                    contextual_message,
                    fields=_MESSAGE_FIELDS,
                )
            )
    return lines


def serialize_search_results(
    results: Iterable[Mapping[str, Any]],
    output_format: str,
) -> str:
    """Return search results as JSON or a Chinese-language Markdown report."""
    result_list = list(results)
    if output_format == "json":
        return json.dumps(
            result_list, ensure_ascii=False, indent=2, default=_json_default
        )
    if output_format == "markdown":
        if not result_list:
            return "# 微信会话搜索结果\n\n没有找到匹配消息。"
        lines = ["# 微信会话搜索结果", ""]
        for index, result in enumerate(result_list, start=1):
            if not isinstance(result, Mapping):
                continue
            if len(lines) > 2:
                lines.append("")
            lines.extend(_markdown_result(result, index))
        return "\n".join(lines).rstrip()
    raise ValueError("导出格式必须是 markdown 或 json。")
