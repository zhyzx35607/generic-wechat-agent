"""Extract explicit follow-up requests and commitments from a conversation."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any


_ACTION = re.compile(
    r"查|查询|核实|确认|联系|回复|回电|发送|发给|补发|提供|安排|处理|办理|退款|退货|"
    r"换货|开票|开发票|预约|修改|取消|寄出|跟进|反馈|告知|通知|更新|补充|解决|查看"
)
_CUSTOMER_REQUEST = re.compile(
    r"(?:请(?:帮我|帮忙|您)?|麻烦(?:帮我|帮忙|您)?|能否(?:帮我|帮忙|请)?|"
    r"可以(?:帮我|帮忙|请)?|帮我|帮忙|我想(?:请|要|预约|查询|退款|取消)?|我需要|"
    r"请问(?:能否|可以|是否)?|希望(?:能|可以)?)"
)
_DIRECT_CUSTOMER_ACTION = re.compile(
    r"(?:我(?:要|想要|需要)|请|麻烦|烦请).{0,16}(?:退款|退货|换货|预约|取消|修改)"
)
_OPERATOR_COMMITMENT = re.compile(
    r"(?:我(?:.{0,8})?(?:会|将|来|马上|尽快|稍后|随后|之后|待会)|"
    r"我们(?:会|将|来|马上|尽快|稍后|随后|之后)|"
    r"(?:马上|尽快|稍后|随后|之后|待会)(?:为您|帮您)?|我帮您|我们帮您|"
    r"(?:今天|明天|后天|本周|下周).{0,12}(?:我|我们))"
)
_DATE = r"(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日|\d{1,2}月\d{1,2}日|\d{1,2}日)"
_RELATIVE_DATE = (
    r"(?:今天|明天|后天|大后天|本周[一二三四五六日天]?|下周[一二三四五六日天]?|"
    r"这周[一二三四五六日天]?|星期[一二三四五六日天]|礼拜[一二三四五六日天]|"
    r"周[一二三四五六日天]|下个月|月底|月初)"
)
_CLOCK_TIME = r"(?:(?:上午|下午|晚上|中午)\s*)?(?:\d{1,2}(?:点|时)(?:\s*\d{1,2}\s*分?)?|\d{1,2}:\d{2})"
_DEADLINE_SUFFIX = r"(?:之前|前|以内|内|以后|后)?"
_TIME_REQUIREMENT = re.compile(
    rf"(?:{_DATE}(?:\s*{_CLOCK_TIME})?{_DEADLINE_SUFFIX}|"
    rf"{_RELATIVE_DATE}(?:\s*{_CLOCK_TIME})?{_DEADLINE_SUFFIX}|"
    rf"{_CLOCK_TIME}{_DEADLINE_SUFFIX}|上午|下午|晚上|中午|"
    r"尽快|马上|稍后|随后|待会|"
    r"(?:\d+\s*(?:分钟|小时|天|周|个月)(?:内|后|以内)?)"
    r")"
)
_ASSIGNEE = re.compile(
    r"(?:跟进)?负责人\s*(?:是|为|[:：])\s*([\u4e00-\u9fff]{2,4})|"
    r"(?:由|交给|安排|请)\s*(?!(?:今天|明天|后天|大后天|本周|这周|下周|月底|月初|上午|下午|晚上|中午))"
    r"([\u4e00-\u9fff]{2,4}?)(?:负责|跟进|处理|联系|核实|回复)|"
    r"([\u4e00-\u9fff]{2,4}?)(?:来负责|负责跟进|负责处理|来跟进)"
)


def _is_todo(role: str, text: str) -> bool:
    if not _ACTION.search(text):
        return False
    if role == "customer":
        return bool(_CUSTOMER_REQUEST.search(text) or _DIRECT_CUSTOMER_ACTION.search(text))
    return bool(_OPERATOR_COMMITMENT.search(text))


def _explicit_value(pattern: re.Pattern[str], text: str) -> str:
    match = pattern.search(text)
    if match is None:
        return ""
    return next((group for group in match.groups() if group), match.group(0))


def extract_conversation_todos(messages: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Return only message-local, explicit follow-up items and their evidence.

    Customer messages must contain a request and an action; operator messages
    must contain a commitment and an action. No information is inferred from
    surrounding messages.
    """
    items: list[dict[str, str]] = []
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        role = str(message.get("role") or "").strip().lower()
        raw_text = message.get("text")
        if role not in {"customer", "operator"} or not isinstance(raw_text, str):
            continue
        text = raw_text.strip()
        if not text or not _is_todo(role, text):
            continue

        message_id = message.get("message_id")
        platform_message_id = message.get("platform_message_id")
        source_message_id = (
            platform_message_id or message_id if role == "operator"
            else message_id or platform_message_id
        )
        speaker = "客户" if role == "customer" else str(message.get("operator") or "客服").strip()
        items.append({
            "task": text,
            "assignee": _explicit_value(_ASSIGNEE, text) or "未明确",
            "time_requirement": _explicit_value(_TIME_REQUIREMENT, text) or "未明确",
            "source_message_id": str(source_message_id or ""),
            "source_text": raw_text,
            "speaker": speaker or "客服",
            "created_at": str(message.get("created_at") or ""),
        })

    if not items:
        return {"notice": "未发现明确待办。", "items": []}
    return {"notice": "已整理出明确待办，请核对对应消息证据。", "items": items}


__all__ = ["extract_conversation_todos"]
