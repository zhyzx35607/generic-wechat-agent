from copy import deepcopy

import pytest

from generic_wechat_agent.conversation_daily_digest import (
    generate_daily_digest,
    render_daily_digest_markdown,
)


def test_daily_digest_filters_shanghai_day_and_preserves_input():
    conversations = [
        {
            "id": "conversation-alice",
            "customer_name": "Alice",
            "messages": [
                {"role": "customer", "text": "前一天", "created_at": "2026-12-08T15:59:59Z"},
                {"role": "customer", "text": "今天先问候", "created_at": "2026-12-08T16:00:00Z"},
                {"role": "operator", "text": "今天最新回复", "created_at": "2026-12-09T15:59:59Z"},
                {"role": "customer", "text": "下一天", "created_at": "2026-12-09T16:00:00Z"},
            ],
        },
        {
            "id": "conversation-bob",
            "messages": [
                {"role": "customer", "content": "Bob 的消息", "created_at": "2026-12-09T08:00:00+08:00"},
            ],
        },
        {"id": "inactive", "messages": []},
    ]
    original = deepcopy(conversations)

    digest = generate_daily_digest(conversations, "2026-12-09")

    assert digest == {
        "date": "2026-12-09",
        "timezone": "Asia/Shanghai",
        "total_messages": 3,
        "active_conversation_count": 2,
        "conversations": [
            {
                "conversation_id": "conversation-alice",
                "name": "Alice",
                "message_count": 2,
                "representative_message": {
                    "created_at": "2026-12-09T23:59:59+08:00",
                    "role": "operator",
                    "text": "今天最新回复",
                },
            },
            {
                "conversation_id": "conversation-bob",
                "name": "conversation-bob",
                "message_count": 1,
                "representative_message": {
                    "created_at": "2026-12-09T08:00:00+08:00",
                    "role": "customer",
                    "text": "Bob 的消息",
                },
            },
        ],
    }
    assert conversations == original


def test_daily_digest_markdown_contains_summary_messages_and_empty_notice():
    digest = generate_daily_digest(
        [{"id": "chat-1", "follower_name": "小王", "messages": [
            {"role": "customer", "text": "想预约明天下午", "created_at": "2026-12-09T10:00:00+08:00"},
        ]}],
        "2026-12-09",
    )

    markdown = render_daily_digest_markdown(digest)
    assert "# 微信每日会话摘要（2026-12-09）" in markdown
    assert "消息总数：1" in markdown
    assert "活跃会话数：1" in markdown
    assert "## 小王" in markdown
    assert "想预约明天下午" in markdown

    empty_markdown = render_daily_digest_markdown(generate_daily_digest([], "2026-12-09"))
    assert "消息总数：0" in empty_markdown
    assert "活跃会话数：0" in empty_markdown
    assert "当天没有会话消息。" in empty_markdown


@pytest.mark.parametrize(
    "digest_date",
    ["2026-2-09", "2026-02-30", "2026-02-09T00:00:00", " 2026-02-09", 20260209, None],
)
def test_daily_digest_requires_strict_iso_calendar_date(digest_date):
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        generate_daily_digest([], digest_date)


def test_daily_digest_skips_invalid_message_timestamps():
    digest = generate_daily_digest(
        [{"id": "chat-1", "messages": [
            {"text": "invalid", "created_at": "not-a-timestamp"},
            {"text": "valid", "created_at": "2026-12-09T01:00:00Z"},
        ]}],
        "2026-12-09",
    )

    assert digest["total_messages"] == 1
    assert digest["conversations"][0]["representative_message"]["text"] == "valid"
