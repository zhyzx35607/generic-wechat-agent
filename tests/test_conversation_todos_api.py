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
