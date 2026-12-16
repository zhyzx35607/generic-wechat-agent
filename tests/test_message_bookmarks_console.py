from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_message_bookmark_api_uses_service_message_and_supports_tags_and_delete(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir), access_token="secret")
    conversation = app.state.service_inbox.request_handoff(
        "openid-bookmark-1", "请查询发票进度。", "message-bookmark-1",
    )
    app.state.service_inbox.append_customer_message(
        "openid-bookmark-1", "这是第二条真实消息。", "message-bookmark-2",
    )

    with TestClient(app) as client:
        assert client.get("/api/message-bookmarks").status_code == 401
        headers = {"Authorization": "Bearer secret"}
        created_first = client.post(
            "/api/message-bookmarks",
            headers=headers,
            json={
                "conversation_id": conversation["id"],
                "message_index": 0,
                "tags": ["urgent", "invoice"],
                "text": "客户端伪造文本不应进入收藏快照。",
            },
        )
        created_second = client.post(
            "/api/message-bookmarks",
            headers=headers,
            json={
                "conversation_id": conversation["id"],
                "message_index": 1,
                "tags": ["urgent"],
            },
        )
        assert created_first.status_code == created_second.status_code == 201
        first = created_first.json()
        second = created_second.json()
        assert first["text"] == "请查询发票进度。"
        assert first["message_id"] == "message-bookmark-1"
        assert first["tags"] == ["urgent", "invoice"]
        assert second["text"] == "这是第二条真实消息。"

        urgent = client.get("/api/message-bookmarks", headers=headers, params={"tag": "urgent"})
        assert {item["id"] for item in urgent.json()["bookmarks"]} == {first["id"], second["id"]}
        invoice = client.get(
            "/api/message-bookmarks",
            headers=headers,
            params=[("tag", "urgent"), ("tag", "invoice")],
        )
        assert [item["id"] for item in invoice.json()["bookmarks"]] == [first["id"]]

        updated = client.put(
            f"/api/message-bookmarks/{second['id']}",
            headers=headers,
            json={"tags": ["archived"]},
        )
        assert updated.status_code == 200
        assert updated.json()["tags"] == ["archived"]
        assert len(client.get(
            "/api/message-bookmarks", headers=headers, params={"tags": "archived"},
        ).json()["bookmarks"]) == 1
        assert client.delete(f"/api/message-bookmarks/{first['id']}", headers=headers).status_code == 204
        remaining = client.get("/api/message-bookmarks", headers=headers).json()["bookmarks"]
        assert [item["id"] for item in remaining] == [second["id"]]
