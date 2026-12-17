from datetime import datetime, timezone

from generic_wechat_agent.conversation_search import search_messages


def test_search_matches_customer_and_operator_messages_newest_first():
    conversations = [
        {
            "id": "older", "follower_id": "wx-customer", "platform": "公众号",
            "status": "closed", "messages": [
                {"role": "customer", "text": "想咨询营业时间", "created_at": "2026-01-01T10:00:00+00:00"},
            ],
        },
        {
            "id": "newer", "follower_id": "wx-new", "platform": "公众号",
            "status": "active", "messages": [
                {"role": "operator", "operator": "小林", "text": "营业时间是九点到六点", "created_at": "2026-01-02T10:00:00+00:00"},
            ],
        },
    ]

    results = search_messages(conversations, "营业时间")

    assert [row["conversation_id"] for row in results] == ["newer", "older"]
    assert (results[0]["sender"], results[0]["role"], results[0]["created_at"]) == (
        "小林", "operator", "2026-01-02T10:00:00+00:00",
    )
    assert (results[1]["sender"], results[1]["message_index"]) == ("wx-customer", 0)
    assert results[0]["snippet"] == results[0]["text"]


def test_search_is_case_insensitive_and_centers_a_bounded_snippet():
    text = "开头内容。" + ("无关内容" * 40) + "Needle" + ("后续内容" * 40)
    results = search_messages([{
        "id": "c1", "follower_id": "wx-1", "status": "pending",
        "messages": [{"role": "customer", "text": text, "created_at": "2026-01-01T00:00:00Z"}],
    }], "needle")

    snippet = results[0]["snippet"]
    assert len(snippet) <= 180
    assert "Needle" in snippet
    assert "开头内容" not in snippet
    assert "后续内容" in snippet


def test_search_returns_no_results_for_blank_or_unmatched_query_and_honors_limit():
    conversations = [{"id": "c1", "messages": [
        {"role": "customer", "text": "关键词", "created_at": "2026-01-01T00:00:00Z"},
        {"role": "customer", "text": "关键词", "created_at": "2026-01-02T00:00:00Z"},
    ]}]

    assert search_messages(conversations, "  ") == []
    assert search_messages(conversations, "不存在") == []
    assert len(search_messages(conversations, "关键词", limit=1)) == 1


def test_conversation_filter_matches_full_ids_and_returns_legacy_id_fallback():
    conversations = [
        {
            "id": "conversation-1",
            "messages": [{"role": "customer", "text": "first"}],
        },
        {
            "id": "conversation-10",
            "messages": [{"role": "customer", "text": "second"}],
        },
        {
            "id": "",
            "conversation_id": "legacy-conversation",
            "messages": [{"role": "customer", "text": "legacy"}],
        },
    ]

    exact_match = search_messages(conversations, conversation="CONVERSATION-1")
    legacy_match = search_messages(conversations, conversation="legacy-conversation")

    assert [row["conversation_id"] for row in exact_match] == ["conversation-1"]
    assert [row["conversation_id"] for row in legacy_match] == ["legacy-conversation"]


def test_search_sorts_mixed_timestamp_values_and_keeps_malformed_values_last():
    conversations = [{
        "id": "conversation-1",
        "messages": [
            {"role": "customer", "text": "numeric", "created_at": 3},
            {"role": "customer", "text": "numeric string", "created_at": "2"},
            {
                "role": "customer",
                "text": "datetime",
                "created_at": datetime.fromtimestamp(1, timezone.utc),
            },
            {"role": "customer", "text": "malformed", "created_at": "not-a-time"},
        ],
    }]

    results = search_messages(conversations, "", conversation="conversation-1")

    assert [row["text"] for row in results] == [
        "numeric", "numeric string", "datetime", "malformed",
    ]
