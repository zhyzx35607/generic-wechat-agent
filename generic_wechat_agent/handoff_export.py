"""Build deterministic, optionally redacted handoff exports for conversations."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from typing import Any

from generic_wechat_agent.conversation_todos import extract_conversation_todos


_CHINA_MOBILE = re.compile(r"(?<!\d)(?:(?:\+?86)[\s-]?)?1[3-9](?:[\s-]?\d){9}(?!\d)")
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_CHINA_ID = re.compile(r"(?<!\d)[1-9]\d{16}[\dXx](?!\d)")
_WECHAT_LABEL = re.compile(
    r"(微信(?:号|id|账号|帐号)\s*[:：]?\s*)[A-Za-z][A-Za-z0-9_-]{5,19}", re.IGNORECASE,
)
_WECHAT_TOKEN = re.compile(r"(?i)(?<![A-Za-z0-9])(?:wxid|openid|gh)[_:-][A-Za-z0-9_-]{4,}")
_NAME_PATTERNS = (
    re.compile(r"(?:客户姓名|姓名|名字|联系人|收件人|收货人|经办人)\s*[:：]?\s*([\u4e00-\u9fff]{2,4})"),
    re.compile(r"(?:我叫|我是)\s*([\u4e00-\u9fff]{2,4})(?=先生|女士|小姐|[,，。.!！?？\s]|$)"),
    re.compile(r"([\u4e00-\u9fff]{2,4})(?:先生|女士|小姐)"),
)

_NAME_FIELDS = {
    "name", "customer_name", "follower_name", "display_name", "nickname",
    "contact_name", "real_name", "full_name", "operator", "assigned_to",
    "follow_up_assignee", "assignee", "speaker",
}
_GENERIC_IDENTITY_VALUES = {"客户", "客服", "顾客", "用户", "已脱敏", "未提供", "未知", "未明确"}
_IDENTIFIER_FIELDS = {
    "follower_id", "customer_id", "user_id", "openid", "open_id", "wxid",
    "wechat_id", "wechat_number", "wechat_no", "weixin_id", "account_id",
    "phone", "mobile", "mobile_phone", "email", "email_address",
}
_NAME_FIELD_ORDER = (
    "customer_name", "follower_name", "display_name", "nickname", "contact_name",
    "real_name", "full_name", "name",
)


def _string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value).strip()
    return ""


def _identity_values(value: Any) -> set[str]:
    values: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized_key = str(key).strip().lower()
            if normalized_key in _NAME_FIELDS | _IDENTIFIER_FIELDS:
                text = _string(item)
                if text and text not in _GENERIC_IDENTITY_VALUES:
                    values.add(text)
            values.update(_identity_values(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            values.update(_identity_values(item))
    return values


def _names_in(text: str) -> set[str]:
    names: set[str] = set()
    for pattern in _NAME_PATTERNS:
        names.update(match.group(1) for match in pattern.finditer(text))
    return names


def _redact_text(value: Any, identity_values: set[str]) -> str:
    text = _string(value)
    for identity in sorted(identity_values, key=len, reverse=True):
        text = re.sub(re.escape(identity), "已脱敏", text, flags=re.IGNORECASE)
    text = _CHINA_MOBILE.sub("已脱敏", text)
    text = _EMAIL.sub("已脱敏", text)
    text = _CHINA_ID.sub("已脱敏", text)
    text = _WECHAT_LABEL.sub(r"\1已脱敏", text)
    text = _WECHAT_TOKEN.sub("已脱敏", text)
    return text


def _format_value(value: Any, *, redact: bool, identity_values: set[str]) -> str:
    text = _string(value) or "未提供"
    if redact:
        text = _redact_text(text, identity_values)
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").strip()


def _first_value(conversation: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = _string(conversation.get(key))
        if value:
            return value
    return ""


def build_handoff(conversation: Mapping[str, Any], redact: bool = True) -> dict[str, Any]:
    """Return a Markdown handoff and its SHA-256 digest.

    Only conversation metadata and explicit todos extracted from messages are
    included. The input mapping and its nested messages are never modified.
    """
    if not isinstance(conversation, Mapping):
        raise TypeError("conversation must be a mapping")

    should_redact = bool(redact)
    raw_messages = conversation.get("messages", [])
    messages: list[Any]
    if isinstance(raw_messages, Iterable) and not isinstance(raw_messages, (str, bytes, Mapping)):
        messages = list(raw_messages)
    else:
        messages = []

    todos = extract_conversation_todos(messages)["items"]
    identity_values = _identity_values(conversation)
    if should_redact:
        for message in messages:
            if isinstance(message, Mapping):
                identity_values.update(_names_in(_string(message.get("text"))))
        for todo in todos:
            identity_values.update(_names_in(todo["task"]))
            if todo.get("assignee") and todo["assignee"] != "未明确":
                identity_values.add(todo["assignee"])

    source_id = _first_value(conversation, "id", "conversation_id")
    conversation_id = source_id
    customer_name = _first_value(conversation, *_NAME_FIELD_ORDER)
    customer_id = _first_value(conversation, "follower_id", "customer_id", "user_id", "openid")
    platform = _first_value(conversation, "platform")
    status = _first_value(conversation, "status")
    assigned_to = _first_value(conversation, "assigned_to")
    follow_up_status = _first_value(conversation, "follow_up_status")
    follow_up_assignee = _first_value(conversation, "follow_up_assignee")
    follow_up_note = _first_value(conversation, "follow_up_note")

    if should_redact:
        customer_id = "已脱敏" if customer_id else ""
        assigned_to = "已分配" if assigned_to else "未分配"
        follow_up_assignee = (
            "未明确" if follow_up_assignee == "未明确"
            else "已指定" if follow_up_assignee else "未指定"
        )

    lines = [
        "# 会话交接单",
        "",
        "## 会话信息",
        "",
        f"- 会话标识：{_format_value(conversation_id, redact=should_redact, identity_values=identity_values)}",
        f"- 客户标识：{_format_value(customer_id, redact=should_redact, identity_values=identity_values)}",
        f"- 客户姓名：{_format_value(customer_name, redact=should_redact, identity_values=identity_values)}",
        f"- 平台：{_format_value(platform, redact=should_redact, identity_values=identity_values)}",
        f"- 会话状态：{_format_value(status, redact=should_redact, identity_values=identity_values)}",
        f"- 当前负责人：{_format_value(assigned_to, redact=should_redact, identity_values=identity_values)}",
        f"- 跟进状态：{_format_value(follow_up_status, redact=should_redact, identity_values=identity_values)}",
        f"- 跟进负责人：{_format_value(follow_up_assignee, redact=should_redact, identity_values=identity_values)}",
        f"- 跟进备注：{_format_value(follow_up_note, redact=should_redact, identity_values=identity_values)}",
        f"- 创建时间：{_format_value(conversation.get('created_at'), redact=should_redact, identity_values=identity_values)}",
        f"- 更新时间：{_format_value(conversation.get('updated_at'), redact=should_redact, identity_values=identity_values)}",
    ]

    closed_at = _string(conversation.get("closed_at"))
    if closed_at:
        lines.append(
            f"- 结束时间：{_format_value(closed_at, redact=should_redact, identity_values=identity_values)}"
        )

    lines.extend(["", "## 显式待办", ""])
    if not todos:
        lines.append("未发现明确待办。")
    else:
        for index, todo in enumerate(todos, start=1):
            speaker = todo["speaker"]
            assignee = todo["assignee"]
            if should_redact:
                speaker = "客户" if speaker == "客户" else "客服"
                assignee = "未明确" if assignee == "未明确" else "已指定"
            lines.extend([
                f"### 待办 {index}",
                "",
                f"- 内容：{_format_value(todo['task'], redact=should_redact, identity_values=identity_values)}",
                f"- 负责人：{_format_value(assignee, redact=should_redact, identity_values=identity_values)}",
                f"- 时间要求：{_format_value(todo['time_requirement'], redact=should_redact, identity_values=identity_values)}",
                f"- 来源消息 ID：{_format_value(todo['source_message_id'], redact=should_redact, identity_values=identity_values)}",
                f"- 发言人：{_format_value(speaker, redact=should_redact, identity_values=identity_values)}",
                f"- 时间：{_format_value(todo['created_at'], redact=should_redact, identity_values=identity_values)}",
                "",
            ])

    markdown = "\n".join(lines).rstrip() + "\n"
    digest = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    return {
        "conversation_id": conversation_id,
        "redacted": should_redact,
        "markdown": markdown,
        "digest": digest,
    }


__all__ = ["build_handoff"]
