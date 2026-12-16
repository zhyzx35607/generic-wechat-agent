import pytest

from generic_wechat_agent.conversation_activity import summarize_conversation_activity


def test_summary_uses_inclusive_shanghai_dates_and_counts_senders():
    conversations = [
        {
            "id": "conversation-alice",
            "follower_id": "wx-alice",
            "messages": [
                {"role": "customer", "created_at": "2026-12-08T15:59:59Z"},
                {"role": "customer", "created_at": "2026-12-08T16:00:00Z"},
                {
                    "role": "operator",
                    "operator": "小林",
                    "created_at": "2026-12-09T15:59:59Z",
                },
                {"role": "customer", "created_at": "2026-12-11T15:59:59Z"},
                {"role": "customer", "created_at": "2026-12-11T16:00:00Z"},
            ],
        },
        {
            "id": "conversation-bob",
            "follower_id": "wx-bob",
            "messages": [
                {"role": "customer", "created_at": "2026-12-09T08:00:00Z"},
            ],
        },
    ]

    result = summarize_conversation_activity(
        conversations,
        "conversation-alice",
        "2026-12-09",
        "2026-12-11",
    )

    assert result == {
        "conversation_id": "conversation-alice",
        "start_date": "2026-12-09",
        "end_date": "2026-12-11",
        "total_messages": 3,
        "days": [
            {
                "date": "2026-12-09",
                "message_count": 2,
                "senders": {"客户（wx-alice）": 1, "客服（小林）": 1},
            },
            {"date": "2026-12-10", "message_count": 0, "senders": {}},
            {"date": "2026-12-11", "message_count": 1, "senders": {"客户（wx-alice）": 1}},
        ],
        "sender_totals": {"客户（wx-alice）": 2, "客服（小林）": 1},
    }


@pytest.mark.parametrize(
    "conversations",
    [
        [],
        [{"id": "missing-conversation", "follower_id": "wx-alice", "messages": []}],
    ],
)
def test_summary_returns_zero_filled_days_when_no_messages_match(conversations):
    result = summarize_conversation_activity(
        conversations,
        "missing-conversation",
        "2026-12-09",
        "2026-12-10",
    )

    assert result == {
        "conversation_id": "missing-conversation",
        "start_date": "2026-12-09",
        "end_date": "2026-12-10",
        "total_messages": 0,
        "days": [
            {"date": "2026-12-09", "message_count": 0, "senders": {}},
            {"date": "2026-12-10", "message_count": 0, "senders": {}},
        ],
        "sender_totals": {},
    }


@pytest.mark.parametrize(
    ("start_date", "end_date"),
    [
        ("2026-02-30", "2026-03-01"),
        ("not-a-date", "2026-03-01"),
        ("2026-03-02", "2026-03-01"),
    ],
)
def test_summary_rejects_invalid_or_reversed_date_ranges(start_date, end_date):
    with pytest.raises(ValueError):
        summarize_conversation_activity([], "conversation-1", start_date, end_date)
