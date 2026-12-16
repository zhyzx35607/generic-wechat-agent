from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app
from generic_wechat_agent.conversation_search import search_messages


def test_search_filters_by_contact_and_shanghai_calendar_dates():
    conversations = [
        {
            "id": "alice",
            "follower_id": "wx-alice",
            "contact_name": "Alice Chen",
            "messages": [
                {"role": "customer", "text": "needle too early", "created_at": "2026-12-08T15:59:59Z"},
                {"role": "customer", "text": "needle at start", "created_at": "2026-12-08T16:00:00Z"},
                {"role": "customer", "text": "needle at end", "created_at": "2026-12-09T15:59:59Z"},
                {"role": "customer", "text": "needle too late", "created_at": "2026-12-09T16:00:00Z"},
            ],
        },
        {
            "id": "bob",
            "follower_id": "wx-bob",
            "contact_name": "Bob Chen",
            "messages": [
                {"role": "customer", "text": "needle from another contact", "created_at": "2026-12-09T08:00:00Z"},
            ],
        },
    ]

    results = search_messages(
        conversations,
        "needle",
        contact="ALICE",
        start_time="2026-12-09",
        end_time="2026-12-09",
    )

    assert [result["text"] for result in results] == ["needle at end", "needle at start"]


def test_search_can_filter_conversation_sender_and_shanghai_calendar_dates_without_keyword():
    conversations = [
        {
            "id": "conversation-alice",
            "follower_id": "wx-alice",
            "contact_name": "Alice Chen",
            "messages": [
                {"role": "customer", "text": "customer in range", "created_at": "2026-12-08T16:00:00Z"},
                {"role": "operator", "operator": "Lin", "text": "operator in range", "created_at": "2026-12-09T15:59:59Z"},
                {"role": "customer", "text": "customer too late", "created_at": "2026-12-09T16:00:00Z"},
            ],
        },
        {
            "id": "conversation-bob",
            "follower_id": "wx-bob",
            "contact_name": "Bob Chen",
            "messages": [
                {"role": "customer", "text": "another conversation", "created_at": "2026-12-09T08:00:00Z"},
            ],
        },
    ]

    customer_results = search_messages(
        conversations,
        conversation="CONVERSATION-ALICE",
        sender="WX-ALICE",
        start_time="2026-12-09",
        end_time="2026-12-09",
    )
    operator_results = search_messages(
        conversations,
        conversation="conversation-alice",
        sender="lin",
        start_time="2026-12-09",
        end_time="2026-12-09",
    )

    assert [result["text"] for result in customer_results] == ["customer in range"]
    assert customer_results[0]["sender"] == "wx-alice"
    assert [result["text"] for result in operator_results] == ["operator in range"]
    assert operator_results[0]["sender"] == "Lin"


def test_search_includes_indexed_messages_before_and_after_the_match():
    messages = [
        {"role": "customer", "text": "message 0", "created_at": "2026-12-09T10:00:00Z"},
        {"role": "operator", "text": "message 1", "created_at": "2026-12-09T10:01:00Z"},
        {"role": "customer", "text": "needle at index 2", "created_at": "2026-12-09T10:02:00Z"},
        {"role": "operator", "text": "message 3", "created_at": "2026-12-09T10:03:00Z"},
        {"role": "customer", "text": "message 4", "created_at": "2026-12-09T10:04:00Z"},
    ]

    result = search_messages(
        [{"id": "conversation-1", "follower_id": "wx-alice", "messages": messages}],
        "needle",
        context_window=1,
    )[0]

    assert result["message_index"] == 2
    assert result["before"] == [{**messages[1], "message_index": 1}]
    assert result["after"] == [{**messages[3], "message_index": 3}]


def test_search_api_applies_conversation_sender_and_date_filters_without_keyword(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir),
        access_token="test-token",
    )
    conversation = app.state.service_inbox.request_handoff(
        "openid-alice",
        "too early",
        "search-before",
        "2026-12-08T15:59:59+00:00",
        "gh-search-account",
    )
    app.state.service_inbox.append_customer_message(
        "openid-alice",
        "customer message in range",
        "search-match",
        "2026-12-08T16:00:00+00:00",
        "gh-search-account",
    )
    app.state.service_inbox.claim(conversation["id"], "客服甲")
    app.state.service_inbox.record_sent_reply(
        conversation["id"],
        "客服甲",
        "operator message in range",
        "微信公众号客服",
        sent_at="2026-12-09T15:59:59+00:00",
    )
    app.state.service_inbox.append_customer_message(
        "openid-alice",
        "customer message too late",
        "search-after",
        "2026-12-09T16:00:00+00:00",
        "gh-search-account",
    )
    app.state.service_inbox.request_handoff(
        "openid-bob",
        "same date, different conversation",
        "search-other-conversation",
        "2026-12-09T08:00:00+00:00",
        "gh-search-account",
    )

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test-token"}
        customer_response = client.get(
            "/api/conversation-search",
            params={
                "conversation": conversation["id"],
                "sender": "openid-alice",
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
            },
            headers=headers,
        )

        operator_response = client.get(
            "/api/conversation-search",
            params={
                "conversation": conversation["id"],
                "sender": "客服甲",
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
            },
            headers=headers,
        )
        empty_response = client.get(
            "/api/conversation-search",
            params={
                "conversation": conversation["id"],
                "sender": "no such sender",
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
            },
            headers=headers,
        )

    assert customer_response.status_code == operator_response.status_code == 200
    customer_results = customer_response.json()["results"]
    assert len(customer_results) == 1
    assert customer_results[0]["conversation_id"] == conversation["id"]
    assert customer_results[0]["text"] == "customer message in range"
    assert customer_results[0]["sender"] == "openid-alice"

    operator_results = operator_response.json()["results"]
    assert len(operator_results) == 1
    assert operator_results[0]["conversation_id"] == conversation["id"]
    assert operator_results[0]["text"] == "operator message in range"
    assert operator_results[0]["sender"] == "客服甲"

    assert empty_response.status_code == 200
    assert empty_response.json()["results"] == []
    assert empty_response.json()["message"] == "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。"


def test_search_api_returns_context_and_a_structured_no_results_message(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir),
        access_token="test-token",
    )
    conversation = app.state.service_inbox.request_handoff(
        "openid-alice",
        "before needle",
        "search-before",
        "2026-12-09T09:00:00+00:00",
        "gh-search-account",
    )
    app.state.service_inbox.append_customer_message(
        "openid-alice",
        "needle in the matching message",
        "search-match",
        "2026-12-09T10:00:00+00:00",
        "gh-search-account",
    )
    app.state.service_inbox.append_customer_message(
        "openid-alice",
        "after needle",
        "search-after",
        "2026-12-09T11:00:00+00:00",
        "gh-search-account",
    )

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test-token"}
        response = client.get(
            "/api/conversation-search",
            params={
                "q": "needle in the matching message",
                "contact": "openid-alice",
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
                "context_window": 1,
            },
            headers=headers,
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["contact"] == "openid-alice"
        assert payload["start_time"] == "2026-12-09"
        assert payload["end_time"] == "2026-12-09"
        assert len(payload["results"]) == 1
        result = payload["results"][0]
        assert result["conversation_id"] == conversation["id"]
        assert result["before"][0]["text"] == "before needle"
        assert result["after"][0]["text"] == "after needle"

        empty_response = client.get(
            "/api/conversation-search",
            params={"q": "missing keyword"},
            headers=headers,
        )

    assert empty_response.status_code == 200
    assert empty_response.json() == {
        "query": "missing keyword",
        "contact": "",
        "conversation": "",
        "sender": "",
        "start_time": "",
        "end_time": "",
        "results": [],
        "message": "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。",
    }
