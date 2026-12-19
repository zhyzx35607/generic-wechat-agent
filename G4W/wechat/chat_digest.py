"""Deterministic, local summaries for one-to-one WeChat conversations."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo("Asia/Shanghai")
_USAGE = "用法：/对话整理 [最近N条 | YYYY-MM-DD [YYYY-MM-DD]]（N 为 1～200）"
_DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_RECENT_PATTERN = re.compile(r"最近\s*([0-9]{1,3})\s*条\Z")
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
_CLAUSE_SPLIT = re.compile(r"(?<=[，,、])")
_ACTION = re.compile(
    r"(?:整理|完成|准备|撰写|编写|写|发送|发给|提交|更新|修改|修复|解决|检查|确认|"
    r"测试|联系|对接|安排|预约|预订|购买|同步|发布|创建|制作|补充|调整|删除|导出|"
    r"导入|部署|上线|回复|通知|评估|审查|讨论|开会|阅读|查看|处理|跟进|支付|付款|"
    r"签署|签|交付|提供|申请|安装|迁移|备份|汇总|梳理|设计|实现|验证|查询|查一下)"
)
_COMPLETED = re.compile(
    r"(?:已经|已完成|完成了|做完了|写好了|弄好了|搞定了|已处理|已提交|已发送|"
    r"已经处理|已经提交|已经发送|取消了|不用再|无需再|不必再)"
)
_TRIVIAL = re.compile(r"^(?:好的?|好呀|嗯+|哦+|收到|谢谢|感谢|没问题|可以|行|明白了?|知道了?)[。！!？?]*$")
_TOPIC_KEYWORDS = (
    ("产品与需求", ("需求", "功能", "产品", "体验", "界面", "登录", "支持", "用户")),
    ("开发与问题", ("代码", "接口", "API", "报错", "修复", "测试", "部署", "数据库", "服务", "bug")),
    ("资料与交付", ("文档", "报告", "方案", "资料", "邮件", "文件", "公告", "交付", "提交")),
    ("安排与协作", ("会议", "时间", "日程", "安排", "对接", "确认", "讨论", "同步", "计划", "决定", "待办", "负责人", "期限")),
    ("业务与费用", ("预算", "费用", "价格", "成本", "客户", "合同", "订单", "收款", "业务")),
    ("生活与出行", ("吃饭", "旅行", "出差", "机票", "酒店", "家里", "朋友", "生日")),
)
_TODO_CUES = (
    re.compile(r"^(?:请|麻烦|劳烦|烦请|帮我|请你|请帮忙|麻烦帮我)"),
    re.compile(r"(?:我|我们)(?:来|会|将|准备|打算|计划|负责|得|稍后|之后|待会|明天|今晚|今天|下周|本周|周[一二三四五六日天])"),
    re.compile(r"(?:需要我|需要我们|还需要我|还需要我们|我需要|我们需要|还要|还需要|必须|尽快|得先|得去)"),
    re.compile(r"(?:尚未|还没|没来得及).{0,12}"),
    re.compile(r"(?:可以|能不能|可否).{0,12}(?:帮我|帮忙|请)"),
    re.compile(r"(?:明天|后天|今晚|今天|下周|本周|周[一二三四五六日天]|稍后|之后|接下来|后续).{0,14}"),
)
_REQUEST_ENDING = re.compile(r"(?:帮忙|一下|吧|好吗|可以吗|行吗|记得|别忘了)[。！？!?，,；;]*$")


def _usage_error(reason: str) -> ValueError:
    return ValueError(f"{reason}\n{_USAGE}")


def _parse_arguments(arguments: str) -> tuple[str, int | date, date | None]:
    value = str(arguments or "").strip()
    if not value:
        return "recent", 50, None
    recent_match = _RECENT_PATTERN.fullmatch(value)
    if recent_match:
        count = int(recent_match.group(1))
        if not 1 <= count <= 200:
            raise _usage_error("条数超出范围。")
        return "recent", count, None
    parts = value.split()
    if len(parts) in (1, 2) and all(_DATE_PATTERN.fullmatch(part) for part in parts):
        try:
            start_date = date.fromisoformat(parts[0])
            end_date = date.fromisoformat(parts[1]) if len(parts) == 2 else start_date
        except ValueError as error:
            raise _usage_error("日期无效，请使用 YYYY-MM-DD 格式。") from error
        if end_date < start_date:
            raise _usage_error("结束日期不能早于开始日期。")
        return "dates", start_date, end_date
    raise _usage_error("参数格式不正确。")


def _parse_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str) and value.strip():
        try:
            timestamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=SHANGHAI)
    return timestamp.astimezone(SHANGHAI)


def _ordinary_messages(messages: list[dict]) -> list[tuple[datetime, str, str]]:
    ordinary = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        text = message.get("text")
        if role not in ("User", "Assistant") or not isinstance(text, str):
            continue
        text = re.sub(r"[\r\t\x00-\x08\x0b-\x1f\x7f]+", " ", text).strip()
        if not text or re.match(r"^/对话整理(?:\s|$)", text):
            continue
        if role == "Assistant" and text.startswith("对话整理（原文提取）"):
            continue
        timestamp = _parse_timestamp(message.get("timestamp"))
        if timestamp is None:
            continue
        ordinary.append((timestamp, role, text))
    ordinary.sort(key=lambda item: item[0])
    return ordinary


def _clean_excerpt(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" ，,；;。！？!?\t")


def _sentences(text: str) -> list[str]:
    return [excerpt for part in _SENTENCE_SPLIT.split(text) if (excerpt := _clean_excerpt(part))]


def _topic_for(text: str) -> str:
    for topic, keywords in _TOPIC_KEYWORDS:
        if any(keyword.casefold() in text.casefold() for keyword in keywords):
            return topic
    return "其他讨论"


def _is_todo(text: str) -> bool:
    if _COMPLETED.search(text) or not _ACTION.search(text):
        return False
    if any(cue.search(text) for cue in _TODO_CUES):
        return True
    if _REQUEST_ENDING.search(text) and re.search(r"(?:把|将|去|再|先|请)", text):
        return True
    return False


def _extract(messages: list[tuple[datetime, str, str]]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    points: dict[str, tuple[str, str, int]] = {}
    todos: dict[str, tuple[str, str]] = {}
    for _, role, text in reversed(messages):
        source = "用户" if role == "User" else "助手"
        for sentence in _sentences(text):
            if _TRIVIAL.fullmatch(sentence):
                continue
            if len(sentence) >= 8 or re.match(r"^(?:主题|决定|待办|负责人|期限)[：:]", sentence):
                score = sum(
                    2 for cue in ("因为", "所以", "但是", "需要", "问题", "决定", "发现", "导致", "如果")
                    if cue in sentence
                )
                score += 1 if role == "User" else 0
                normalized = re.sub(r"\s+", "", sentence)
                previous = points.get(normalized)
                if previous is None or score > previous[2]:
                    points[normalized] = (source, sentence, score)
            clauses = _CLAUSE_SPLIT.split(sentence) if _COMPLETED.search(sentence) else [sentence]
            for clause in clauses:
                candidate = _clean_excerpt(clause)
                if candidate and _is_todo(candidate):
                    normalized = re.sub(r"\s+", "", candidate)
                    todos.setdefault(normalized, (source, candidate))

    ordered_points = sorted(points.values(), key=lambda item: -item[2])[:6]
    ordered_todos = list(todos.values())[:5]
    return [(source, sentence) for source, sentence, _ in ordered_points], ordered_todos


def _clip(text: str, limit: int = 90) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[: limit - 1].rstrip() + "…", True


def _render(
    selected: list[tuple[datetime, str, str]],
    scope: str,
    range_limited: bool,
) -> str:
    user_messages = sum(role == "User" for _, role, _ in selected)
    if not selected:
        return f"所选范围内没有可整理消息。\n{_USAGE}"
    points, todos = _extract(selected)
    has_substantial_user_message = any(
        len(text) >= 20
        or _topic_for(text) != "其他讨论"
        or any(_is_todo(sentence) for sentence in _sentences(text))
        for _, role, text in selected
        if role == "User"
    )
    if (
        user_messages == 0
        or (not points and not todos)
        or (len(selected) == 1 and not has_substantial_user_message)
    ):
        return f"未找到足够可整理内容（所选范围缺少有效用户消息或明确要点）。\n{_USAGE}"

    first_date = selected[0][0].date().isoformat()
    last_date = selected[-1][0].date().isoformat()
    actual_range = first_date if first_date == last_date else f"{first_date} 至 {last_date}"
    range_note = "；日期范围最多整理最新200条" if range_limited else ""
    lines = [
        "对话整理（原文提取）",
        f"范围：{scope}；实际{len(selected)}条（上海时间 {actual_range}）{range_note}",
        "说明：按关键词归组并摘录原文；不推定负责人、日期或完成状态。",
        "",
        "【主题要点】",
    ]
    grouped: dict[str, list[tuple[str, str]]] = {}
    for source, sentence in points:
        topic = _topic_for(sentence)
        grouped.setdefault(topic, []).append((source, sentence))
    if grouped:
        for topic, excerpts in grouped.items():
            lines.append(f"{topic}：")
            for source, sentence in excerpts:
                excerpt, truncated = _clip(sentence)
                lines.append(f"- {source}：{excerpt}" + ("（原句截短）" if truncated else ""))
    else:
        lines.append("- 未提取到足够明确的主题句。")

    lines.extend(["", "【待办线索（原文提出）】"])
    if todos:
        for source, sentence in todos:
            excerpt, truncated = _clip(sentence)
            lines.append(f"- {source}：{excerpt}" + ("（原句截短）" if truncated else ""))
    else:
        lines.append("- 未发现明确的未完成待办线索。")
    if range_limited:
        lines.extend(["", "注：日期结果超过200条，仅展示最新200条。"])
    output = "\n".join(lines)
    if len(output) > 1800:
        output = output[:1790].rstrip() + "…\n注：部分内容因长度限制省略。"
    return output


def create_chat_digest(messages: list[dict], arguments: str) -> str:
    """Create a short, deterministic digest from sender-isolated chat records."""
    mode, start_or_count, end_date = _parse_arguments(arguments)
    ordinary = _ordinary_messages(messages if isinstance(messages, list) else [])
    range_limited = False
    if mode == "recent":
        count = int(start_or_count)
        selected = ordinary[-count:]
        scope = f"最近{count}条"
    else:
        start_date = start_or_count
        assert isinstance(start_date, date) and end_date is not None
        end_exclusive = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=SHANGHAI)
        start_inclusive = datetime.combine(start_date, time.min, tzinfo=SHANGHAI)
        selected = [item for item in ordinary if start_inclusive <= item[0] < end_exclusive]
        scope = start_date.isoformat() if start_date == end_date else f"{start_date.isoformat()} 至 {end_date.isoformat()}"
        if len(selected) > 200:
            selected = selected[-200:]
            range_limited = True
    return _render(selected, scope, range_limited)
