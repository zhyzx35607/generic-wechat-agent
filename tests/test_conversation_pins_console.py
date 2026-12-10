from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_conversation_pin_and_read_actions_filter_and_persist(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir), access_token="")

    with TestClient(app) as client:
        conversation = app.state.service_inbox.request_handoff(
            "openid-follow-up", "请帮我确认订单进度。", "message-pin-1",
        )
        conversation_id = conversation["id"]

        pinned = client.post(f"/api/service-inbox/{conversation_id}/pin")
        unread = client.post(f"/api/service-inbox/{conversation_id}/mark-unread")
        assert pinned.status_code == unread.status_code == 200
        assert unread.json()["conversation"]["pinned"] is True
        assert unread.json()["conversation"]["unread"] is True

        filtered = client.get("/api/service-inbox", params={"read_status": "unread"}).json()
        assert [item["id"] for item in filtered["pinned_conversations"]] == [conversation_id]
        assert filtered["unread_count"] == 1
        inactive = client.get(
            "/api/service-inbox", params={"status": "active", "read_status": "unread"},
        ).json()
        assert inactive["pinned_conversations"] == []

        read = client.post(f"/api/service-inbox/{conversation_id}/mark-read")
        assert read.json()["conversation"]["unread"] is False

    restarted = create_app(config=config, runtime=PersonalRuntime(config.state_dir), access_token="")
    with TestClient(restarted) as client:
        stored = client.get(f"/api/service-inbox/{conversation_id}").json()["conversation"]
        assert stored["pinned"] is True
        assert stored["unread"] is False
        assert client.get("/api/service-inbox", params={"read_status": "read"}).json()["conversations"][0]["id"] == conversation_id
        assert client.post(f"/api/service-inbox/{conversation_id}/unpin").json()["conversation"]["pinned"] is False
