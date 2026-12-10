from urllib.parse import urlencode

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_authenticated_search_result_opens_its_message_in_the_console(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(
        config=config, runtime=PersonalRuntime(config.state_dir), access_token="test-token",
    )
    conversation = app.state.service_inbox.request_handoff(
        "openid-search-customer", "请帮我查询订单", "search-message-1",
        "2026-12-09T15:08:16+00:00", "gh-search-account",
    )
    app.state.service_inbox.append_customer_message(
        "openid-search-customer", "订单号是 TEST123，请帮忙查询。", "search-message-2",
        "2026-12-09T15:08:17+00:00", "gh-search-account",
    )

    with TestClient(app) as client:
        assert client.get("/api/conversation-search", params={"q": "TEST123"}).status_code == 401
        headers = {"Authorization": "Bearer test-token"}
        response = client.get(
            "/api/conversation-search", params={"q": "TEST123"}, headers=headers,
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["query"] == "TEST123"
        assert len(payload["results"]) == 1
        result = payload["results"][0]
        assert result["conversation_id"] == conversation["id"]
        assert (result["sender"], result["created_at"], result["message_index"]) == (
            "openid-search-customer", "2026-12-09T15:08:17+00:00", 1,
        )
        assert "TEST123" in result["snippet"]

        deep_link = "/?" + urlencode({
            "conversation": result["conversation_id"],
            "message_index": result["message_index"],
        })
        assert client.get(deep_link).status_code == 200
        detail_response = client.get(
            f"/api/service-inbox/{result['conversation_id']}", headers=headers,
        )
        assert detail_response.status_code == 200
        detail = detail_response.json()["conversation"]
        assert detail["id"] == result["conversation_id"]
        assert detail["messages"][result["message_index"]]["text"] == result["text"]
