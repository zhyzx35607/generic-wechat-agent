from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


ACCESS_TOKEN = "conversation-todos-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {ACCESS_TOKEN}"}


def _create_app(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    return create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir),
        access_token=ACCESS_TOKEN,
    )


def test_todo_endpoint_requires_authentication_and_returns_404_for_missing_conversation(tmp_path):
    app = _create_app(tmp_path)

    with TestClient(app) as client:
        assert client.post("/api/service-inbox/missing/todos").status_code == 401
        response = client.post(
            "/api/service-inbox/missing/todos", headers=AUTH_HEADERS,
        )

    assert response.status_code == 404


def test_todo_endpoint_distinguishes_empty_conversation_from_no_explicit_todo(tmp_path):
    app = _create_app(tmp_path)
    empty = app.state.service_inbox.request_handoff(
        "openid-empty-todo", "占位消息", "empty-todo-message", "2026-12-15T00:00:00Z", "gh-test",
    )
    no_todo = app.state.service_inbox.request_handoff(
        "openid-no-todo", "您好，请问现在营业吗？", "no-todo-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    app.state.service_inbox._store.update(
        lambda state: next(
            conversation for conversation in state["conversations"]
            if conversation["id"] == empty["id"]
        ).update(messages=[])
    )

    with TestClient(app) as client:
        empty_result = client.post(
            f"/api/service-inbox/{empty['id']}/todos", headers=AUTH_HEADERS,
        )
        no_todo_result = client.post(
            f"/api/service-inbox/{no_todo['id']}/todos", headers=AUTH_HEADERS,
        )

    assert empty_result.status_code == 200
    assert empty_result.json() == {"notice": "没有可用于整理的消息。", "items": []}
    assert no_todo_result.status_code == 200
    assert no_todo_result.json() == {"notice": "未发现明确待办。", "items": []}


def test_todo_endpoint_only_extracts_messages_from_the_requested_conversation(tmp_path):
    app = _create_app(tmp_path)
    selected_quote = "麻烦明天帮我查一下订单状态，由小林负责跟进。"
    unrelated_quote = "请帮我尽快核实退款，由小王负责处理。"
    selected = app.state.service_inbox.request_handoff(
        "openid-selected-todo", selected_quote, "selected-todo-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    app.state.service_inbox.request_handoff(
        "openid-unrelated-todo", unrelated_quote, "unrelated-todo-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )

    with TestClient(app) as client:
        response = client.post(
            f"/api/service-inbox/{selected['id']}/todos", headers=AUTH_HEADERS,
        )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["items"]) == 1
    assert payload["items"][0]["task"] == selected_quote
    assert payload["items"][0]["source_text"] == selected_quote
    assert payload["items"][0]["source_message_id"] == "selected-todo-message"
    assert unrelated_quote not in str(payload)


def test_followup_draft_uses_server_extracted_items_and_does_not_send(tmp_path):
    app = _create_app(tmp_path)
    inbox = app.state.service_inbox
    first_quote = "麻烦明天帮我查一下订单状态，由小林负责跟进。"
    second_quote = "请帮我查询物流信息。"
    conversation = inbox.request_handoff(
        "openid-followup-draft", first_quote, "followup-first",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    inbox.append_customer_message(
        "openid-followup-draft", second_quote, "followup-second",
        "2026-12-15T00:01:00Z", "gh-test",
    )
    original_state = inbox._store.read()

    with TestClient(app) as client:
        response = client.post(
            f"/api/service-inbox/{conversation['id']}/todos/followup-draft",
            json={"source_message_ids": ["followup-second", "followup-first"]},
            headers=AUTH_HEADERS,
        )

    assert response.status_code == 200
    payload = response.json()
    assert [item["source_message_id"] for item in payload["items"]] == [
        "followup-second", "followup-first",
    ]
    assert [item["source_text"] for item in payload["items"]] == [second_quote, first_quote]
    assert second_quote in payload["draft"]
    assert first_quote in payload["draft"]
    assert "负责人：小林" in payload["draft"]
    assert "时间要求：明天" in payload["draft"]
    assert "已完成" not in payload["draft"]
    assert inbox._store.read() == original_state


def test_followup_draft_requires_authentication_and_an_existing_conversation(tmp_path):
    app = _create_app(tmp_path)
    conversation = app.state.service_inbox.request_handoff(
        "openid-followup-draft-auth", "请帮我查询物流信息。", "followup-auth-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    url = f"/api/service-inbox/{conversation['id']}/todos/followup-draft"

    with TestClient(app) as client:
        unauthorized = client.post(url, json={"source_message_ids": ["followup-auth-message"]})
        missing_conversation = client.post(
            "/api/service-inbox/missing/todos/followup-draft",
            json={"source_message_ids": ["followup-auth-message"]}, headers=AUTH_HEADERS,
        )

    assert unauthorized.status_code == 401
    assert missing_conversation.status_code == 404


def test_followup_draft_rejects_empty_duplicate_and_nonmatching_source_ids(tmp_path):
    app = _create_app(tmp_path)
    inbox = app.state.service_inbox
    conversation = inbox.request_handoff(
        "openid-followup-draft-invalid", "请帮我查询物流信息。", "followup-valid-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    inbox.request_handoff(
        "openid-followup-draft-other", "请帮我查询物流信息。", "followup-other-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    url = f"/api/service-inbox/{conversation['id']}/todos/followup-draft"
    invalid_selections = [
        [],
        [""],
        ["   "],
        ["followup-valid-message", "followup-valid-message"],
        ["missing-message"],
        ["followup-other-message"],
    ]

    with TestClient(app) as client:
        responses = [
            client.post(
                url,
                json={"source_message_ids": selection},
                headers=AUTH_HEADERS,
            )
            for selection in invalid_selections
        ]

    assert [response.status_code for response in responses] == [422] * len(invalid_selections)


def test_message_context_endpoint_returns_exact_bounded_source_context_and_is_read_only(tmp_path):
    app = _create_app(tmp_path)
    inbox = app.state.service_inbox
    conversation = inbox.request_handoff(
        "openid-message-context", "更早的客户消息", "context-before",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    inbox.append_customer_message(
        "openid-message-context", "被引用的客户原文", "context-source",
        "2026-12-15T00:01:00Z", "gh-test",
    )
    inbox.claim(conversation["id"], "小张")
    inbox.record_sent_reply(
        conversation["id"], "小张", "客服跟进回复", "微信公众号客服",
        "context-operator", "2026-12-15T00:02:00Z",
    )
    inbox.append_customer_message(
        "openid-message-context", "更晚的客户消息", "context-after",
        "2026-12-15T00:03:00Z", "gh-test",
    )
    original_state = inbox._store.read()

    with TestClient(app) as client:
        response = client.get(
            f"/api/service-inbox/{conversation['id']}/messages/context-source/context",
            params={"before": 1, "after": 2}, headers=AUTH_HEADERS,
        )
        operator_response = client.get(
            f"/api/service-inbox/{conversation['id']}/messages/context-operator/context",
            params={"before": 0, "after": 0}, headers=AUTH_HEADERS,
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["conversation_id"] == conversation["id"]
    assert payload["message_id"] == "context-source"
    assert [item["message_id"] for item in payload["messages"]] == [
        "context-before", "context-source", "context-operator", "context-after",
    ]
    assert [item["is_source"] for item in payload["messages"]] == [False, True, False, False]
    assert payload["messages"][1] == {
        "message_id": "context-source",
        "role": "customer",
        "sender": "客户",
        "created_at": "2026-12-15T00:01:00+00:00",
        "text": "被引用的客户原文",
        "is_source": True,
    }
    assert payload["messages"][2]["sender"] == "客服（小张）"
    assert payload["has_more_before"] is False
    assert payload["has_more_after"] is False
    assert operator_response.status_code == 200
    assert operator_response.json()["messages"] == [{
        "message_id": "context-operator",
        "role": "operator",
        "sender": "客服（小张）",
        "created_at": "2026-12-15T00:02:00+00:00",
        "text": "客服跟进回复",
        "is_source": True,
    }]
    assert operator_response.json()["has_more_before"] is True
    assert operator_response.json()["has_more_after"] is True
    assert inbox._store.read() == original_state

    restarted_app = _create_app(tmp_path)
    with TestClient(restarted_app) as client:
        restarted_response = client.get(
            f"/api/service-inbox/{conversation['id']}/messages/context-source/context",
            params={"before": 0, "after": 0}, headers=AUTH_HEADERS,
        )

    assert restarted_response.status_code == 200
    assert restarted_response.json()["messages"][0]["text"] == "被引用的客户原文"
    assert inbox._store.read() == original_state


def test_message_context_endpoint_requires_authentication_and_returns_chinese_404s(tmp_path):
    app = _create_app(tmp_path)
    conversation = app.state.service_inbox.request_handoff(
        "openid-message-context-404", "相同的正文", "existing-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    other_conversation = app.state.service_inbox.request_handoff(
        "openid-message-context-other", "相同的正文", "other-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )
    url = f"/api/service-inbox/{conversation['id']}/messages/existing-message/context"

    with TestClient(app) as client:
        unauthorized = client.get(url)
        missing_message = client.get(
            f"/api/service-inbox/{conversation['id']}/messages/not-present/context",
            headers=AUTH_HEADERS,
        )
        cross_conversation = client.get(
            f"/api/service-inbox/{other_conversation['id']}/messages/existing-message/context",
            headers=AUTH_HEADERS,
        )
        missing_conversation = client.get(
            "/api/service-inbox/not-present/messages/existing-message/context",
            headers=AUTH_HEADERS,
        )

    assert unauthorized.status_code == 401
    for response in (missing_message, cross_conversation, missing_conversation):
        assert response.status_code == 404
        assert "未找到" in response.json()["detail"]


def test_message_context_endpoint_validates_context_counts(tmp_path):
    app = _create_app(tmp_path)
    conversation = app.state.service_inbox.request_handoff(
        "openid-message-context-limit", "原文", "context-limit-message",
        "2026-12-15T00:00:00Z", "gh-test",
    )

    with TestClient(app) as client:
        response = client.get(
            f"/api/service-inbox/{conversation['id']}/messages/context-limit-message/context",
            params={"before": 101}, headers=AUTH_HEADERS,
        )

    assert response.status_code == 422
