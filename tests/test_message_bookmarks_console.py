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
                "note": "等待客户补充发票号码。",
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
        assert first["note"] == "等待客户补充发票号码。"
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
            json={"tags": ["archived"], "note": "已处理。"},
        )
        assert updated.status_code == 200
        assert updated.json()["tags"] == ["archived"]
        assert updated.json()["note"] == "已处理。"
        assert len(client.get(
            "/api/message-bookmarks", headers=headers, params={"tags": "archived"},
        ).json()["bookmarks"]) == 1
        context = client.get(
            f"/api/message-bookmarks/{first['id']}/context",
            headers=headers,
            params={"window": 1},
        )
        assert context.status_code == 200
        assert context.json()["bookmark"]["id"] == first["id"]
        assert [message["text"] for message in context.json()["messages"]] == [
            "请查询发票进度。", "这是第二条真实消息。",
        ]
        app.state.service_inbox._store.write({"conversations": []})
        snapshots = client.get("/api/message-bookmarks", headers=headers)
        assert snapshots.status_code == 200
        assert {item["id"] for item in snapshots.json()["bookmarks"]} == {
            first["id"], second["id"],
        }
        snapshot = next(item for item in snapshots.json()["bookmarks"] if item["id"] == first["id"])
        assert snapshot["text"] == "请查询发票进度。"
        assert snapshot["note"] == "等待客户补充发票号码。"
        assert client.get(
            f"/api/message-bookmarks/{first['id']}/context", headers=headers,
        ).status_code == 404
        assert client.delete(f"/api/message-bookmarks/{first['id']}", headers=headers).status_code == 204
        remaining = client.get("/api/message-bookmarks", headers=headers).json()["bookmarks"]
        assert [item["id"] for item in remaining] == [second["id"]]


def test_message_bookmark_api_filters_by_conversation_sender_and_time(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(
        config=config, runtime=PersonalRuntime(config.state_dir), access_token="secret",
    )
    conversation = app.state.service_inbox.request_handoff(
        "openid-bookmark-filter", "客户消息。", "bookmark-filter-customer",
        "2026-12-09T08:00:00+00:00",
    )
    app.state.service_inbox.claim(conversation["id"], "客服甲")
    app.state.service_inbox.record_sent_reply(
        conversation["id"], "客服甲", "客服回复。", "微信公众号客服",
        sent_at="2026-12-09T09:00:00+00:00",
    )
    other_conversation = app.state.service_inbox.request_handoff(
        "openid-bookmark-other", "另一个会话。", "bookmark-filter-other",
        "2026-12-09T08:30:00+00:00",
    )
    customer_bookmark = app.state.message_bookmarks.create(conversation["id"], 0)
    operator_bookmark = app.state.message_bookmarks.create(conversation["id"], 1)
    other_bookmark = app.state.message_bookmarks.create(other_conversation["id"], 0)

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer secret"}
        by_conversation = client.get(
            "/api/message-bookmarks",
            headers=headers,
            params={"conversation_id": conversation["id"]},
        )
        by_sender = client.get(
            "/api/message-bookmarks",
            headers=headers,
            params={
                "sender": "客服甲",
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
            },
        )
        by_customer = client.get(
            "/api/message-bookmarks",
            headers=headers,
            params={"sender": conversation["follower_id"]},
        )
        empty = client.get(
            "/api/message-bookmarks",
            headers=headers,
            params={"sender": "不存在的发送者"},
        )

    assert by_conversation.status_code == by_sender.status_code == empty.status_code == 200
    assert {item["id"] for item in by_conversation.json()["bookmarks"]} == {
        customer_bookmark["id"], operator_bookmark["id"],
    }
    assert [item["id"] for item in by_sender.json()["bookmarks"]] == [operator_bookmark["id"]]
    assert by_customer.status_code == 200
    assert [item["id"] for item in by_customer.json()["bookmarks"]] == [customer_bookmark["id"]]
    assert other_bookmark["id"] not in {item["id"] for item in by_conversation.json()["bookmarks"]}
    assert empty.json() == {
        "bookmarks": [],
        "message": "没有找到匹配收藏。请检查会话、发送者和时间范围。",
    }
