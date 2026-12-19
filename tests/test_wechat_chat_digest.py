from datetime import datetime, timezone

import pytest

from G4W.wechat.chat_digest import create_chat_digest


def _message(role, text, timestamp):
    return {"role": role, "text": text, "timestamp": timestamp}


def test_digest_extracts_natural_chinese_points_and_explicit_todo_clues():
    messages = [
        _message(
            "User",
            "客户反馈搜索结果页偶尔显示重复商品，这影响购买体验。请帮我整理一下复现步骤。",
            "2026-12-18T10:00:00+08:00",
        ),
        _message(
            "Assistant",
            "我会在明天下午检查缓存逻辑，并修复重复展示的问题。",
            "2026-12-18T10:01:00+08:00",
        ),
        _message(
            "User",
            "这个功能需要登录后才能使用，不代表需要新增登录待办。",
            "2026-12-18T10:02:00+08:00",
        ),
    ]

    digest = create_chat_digest(messages, "")

    assert digest.startswith("对话整理（原文提取）")
    assert "按关键词归组并摘录原文" in digest
    assert "客户反馈搜索结果页偶尔显示重复商品" in digest
    assert "请帮我整理一下复现步骤" in digest
    assert "我会在明天下午检查缓存逻辑，并修复重复展示的问题" in digest
    assert "需要新增登录待办" not in digest.partition("【待办线索（原文提出）】")[2]
    assert "负责人、日期或完成状态" in digest


def test_digest_date_range_uses_inclusive_shanghai_calendar_days():
    messages = [
        _message("User", "开始日上海零点边界消息。", "2026-12-16T16:00:00Z"),
        _message("Assistant", "结束日上海末刻边界消息。", "2026-12-18T15:59:59Z"),
        _message("User", "上海结束日之后的边界消息。", "2026-12-18T16:00:00Z"),
        _message("Assistant", "所选范围开始前的边界消息。", "2026-12-16T15:59:59Z"),
    ]

    digest = create_chat_digest(messages, "2026-12-17 2026-12-18")

    assert "范围：2026-12-17 至 2026-12-18" in digest
    assert "开始日上海零点边界消息" in digest
    assert "结束日上海末刻边界消息" in digest
    assert "上海结束日之后的边界消息" not in digest
    assert "所选范围开始前的边界消息" not in digest


def test_digest_selects_only_the_latest_requested_messages():
    messages = [
        _message("User", "较早的用户讨论内容。", "2026-12-18T10:00:00+08:00"),
        _message("Assistant", "中间的助手讨论内容。", "2026-12-18T10:01:00+08:00"),
        _message("User", "最近的用户讨论内容。", "2026-12-18T10:02:00+08:00"),
        _message("Assistant", "最新的助手讨论内容。", "2026-12-18T10:03:00+08:00"),
    ]

    digest = create_chat_digest(messages, "最近2条")

    assert "范围：最近2条；实际2条" in digest
    assert "最近的用户讨论内容" in digest
    assert "最新的助手讨论内容" in digest
    assert "较早的用户讨论内容" not in digest
    assert "中间的助手讨论内容" not in digest


@pytest.mark.parametrize("arguments", ["最近0条", "最近201条", "2026-02-30", "2026-12-19 2026-12-18", "昨天"])
def test_digest_invalid_arguments_include_usage(arguments):
    with pytest.raises(ValueError, match="用法：/对话整理"):
        create_chat_digest([], arguments)


def test_digest_reports_insufficient_or_digest_only_content_with_usage():
    messages = [
        _message("User", "/对话整理 最近10条", "2026-12-18T10:00:00+08:00"),
        _message("Assistant", "对话整理（原文提取）\n旧摘要内容", "2026-12-18T10:01:00+08:00"),
        _message("User", "只有这一条普通消息。", "2026-12-18T10:02:00+08:00"),
    ]

    digest = create_chat_digest(messages, "")

    assert "未找到足够可整理内容" in digest
    assert "用法：/对话整理" in digest


def test_digest_reports_insufficient_when_multiple_messages_have_no_extractable_content():
    messages = [
        _message("User", "你好", "2026-12-18T10:00:00+08:00"),
        _message("Assistant", "好的", "2026-12-18T10:01:00+08:00"),
        _message("User", "收到", "2026-12-18T10:02:00+08:00"),
    ]

    digest = create_chat_digest(messages, "")

    assert "未找到足够可整理内容" in digest
    assert "【主题要点】" not in digest
    assert "用法：/对话整理" in digest


def test_digest_skips_completed_work_as_pending_todo():
    messages = [
        _message("User", "请帮我更新需求文档。", "2026-12-18T10:00:00+08:00"),
        _message("Assistant", "需求文档已经写完了，明天还要发送给客户。", "2026-12-18T10:01:00+08:00"),
    ]

    digest = create_chat_digest(messages, "")

    assert "请帮我更新需求文档" in digest
    assert "需求文档已经写完了" not in digest.partition("【待办线索（原文提出）】")[2]
    assert "明天还要发送给客户" in digest


def test_digest_limits_date_range_to_latest_200_and_output_length():
    messages = [
        _message(
            "User" if index % 2 == 0 else "Assistant",
            f"项目方案第{index}项需要记录，后续请检查并确认关键流程{index}。",
            datetime(2026, 12, 1, tzinfo=timezone.utc).replace(day=1 + index % 28).isoformat(),
        )
        for index in range(240)
    ]

    digest = create_chat_digest(messages, "2026-12-01 2026-12-31")

    assert "最多整理最新200条" in digest
    assert "因长度限制省略" not in digest
    assert len(digest) <= 1800
