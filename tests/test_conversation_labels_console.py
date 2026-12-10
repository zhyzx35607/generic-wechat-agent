from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_console_labels_filter_detail_and_persist_across_restart(tmp_path):
    state_dir = tmp_path / "state"
    config = Config(state_dir=state_dir)
    app = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")
    first = app.state.service_inbox.request_handoff("openid-label-1", "需要跟进", "message-label-1")
    app.state.service_inbox.request_handoff("openid-label-2", "其他咨询", "message-label-2")

    with TestClient(app) as client:
        page = client.get("/")
        script = client.get("/assets/console.js")
        assert page.status_code == script.status_code == 200
        assert 'id="service-inbox-panel"' in page.text
        assert "标签" in page.text
        assert "/api/conversation-labels" in script.text
        assert "label_id" in script.text
        assert "/reply" in script.text

        created = client.post("/api/conversation-labels", json={"name": "待跟进"})
        assert created.status_code in (200, 201)
        label_id = created.json()["label"]["id"]
        updated = client.put(
            f"/api/conversation-labels/{label_id}", json={"name": "重点跟进"},
        )
        assert updated.status_code == 200
        assert updated.json()["label"]["name"] == "重点跟进"

        assigned = client.post(f"/api/service-inbox/{first['id']}/labels/{label_id}")
        assert assigned.status_code == 200
        assert any(item["id"] == label_id for item in assigned.json()["conversation"]["labels"])
        filtered = client.get("/api/service-inbox", params={"label_id": label_id})
        assert [row["id"] for row in filtered.json()["conversations"]] == [first["id"]]
        assert client.get(f"/api/service-inbox/{first['id']}").json()["conversation"]["id"] == first["id"]

    restarted = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")
    with TestClient(restarted) as client:
        assert client.get("/api/conversation-labels").json()["labels"][0]["name"] == "重点跟进"
        persisted = client.get("/api/service-inbox", params={"label_id": label_id})
        assert [row["id"] for row in persisted.json()["conversations"]] == [first["id"]]
        removed = client.delete(f"/api/service-inbox/{first['id']}/labels/{label_id}")
        assert removed.status_code == 200
        assert removed.json()["conversation"]["labels"] == []
        assert client.get("/api/service-inbox", params={"label_id": label_id}).json()["conversations"] == []
        deleted = client.delete(f"/api/conversation-labels/{label_id}")
        assert deleted.status_code == 200
        assert client.get("/api/conversation-labels").json()["labels"] == []

