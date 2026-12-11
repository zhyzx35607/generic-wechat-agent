from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_console_labels_filter_detail_and_persist_across_restart(tmp_path):
    state_dir = tmp_path / "state"
    config = Config(state_dir=state_dir)
    app = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")
    first = app.state.service_inbox.request_handoff("openid-label-1", "需要跟进", "message-label-1")
    second = app.state.service_inbox.request_handoff("openid-label-2", "其他咨询", "message-label-2")

    with TestClient(app) as client:
        page = client.get("/")
        script = client.get("/assets/console.js")
        assert page.status_code == script.status_code == 200
        assert 'id="service-inbox-panel"' in page.text
        assert "标签" in page.text
        assert 'id="service-inbox-label-filter" aria-label="按会话标签筛选" multiple' in page.text
        assert "/api/conversation-labels" in script.text
        assert 'params.append("label_id"' in script.text
        assert "/reply" in script.text

        created = client.post("/api/conversation-labels", json={"name": "待跟进"})
        assert created.status_code in (200, 201)
        label_id = created.json()["label"]["id"]
        updated = client.put(
            f"/api/conversation-labels/{label_id}", json={"name": "重点跟进"},
        )
        assert updated.status_code == 200
        assert updated.json()["label"]["name"] == "重点跟进"
        secondary = client.post("/api/conversation-labels", json={"name": "高优先级"})
        assert secondary.status_code in (200, 201)
        secondary_id = secondary.json()["label"]["id"]

        assigned = client.post(f"/api/service-inbox/{first['id']}/labels/{label_id}")
        assert assigned.status_code == 200
        assert any(item["id"] == label_id for item in assigned.json()["conversation"]["labels"])
        client.post(f"/api/service-inbox/{first['id']}/labels/{secondary_id}")
        client.post(f"/api/service-inbox/{second['id']}/labels/{label_id}")
        single_label = client.get("/api/service-inbox", params={"label_id": label_id})
        assert {row["id"] for row in single_label.json()["conversations"]} == {first["id"], second["id"]}
        both_labels = client.get(
            "/api/service-inbox",
            params=[("label_id", label_id), ("label_id", secondary_id)],
        )
        assert [row["id"] for row in both_labels.json()["conversations"]] == [first["id"]]
        detail = client.get(f"/api/service-inbox/{first['id']}").json()["conversation"]
        assert detail["id"] == first["id"]
        assert {label["id"] for label in detail["labels"]} == {label_id, secondary_id}

    restarted = create_app(config=config, runtime=PersonalRuntime(state_dir), access_token="")
    with TestClient(restarted) as client:
        assert {label["name"] for label in client.get("/api/conversation-labels").json()["labels"]} == {
            "重点跟进", "高优先级",
        }
        persisted = client.get(
            "/api/service-inbox",
            params=[("label_id", label_id), ("label_id", secondary_id)],
        )
        assert [row["id"] for row in persisted.json()["conversations"]] == [first["id"]]
        persisted_detail = client.get(f"/api/service-inbox/{first['id']}").json()["conversation"]
        assert {label["id"] for label in persisted_detail["labels"]} == {label_id, secondary_id}
        removed = client.delete(f"/api/service-inbox/{first['id']}/labels/{secondary_id}")
        assert removed.status_code == 200
        assert [label["id"] for label in removed.json()["conversation"]["labels"]] == [label_id]
        assert client.get(
            "/api/service-inbox",
            params=[("label_id", label_id), ("label_id", secondary_id)],
        ).json()["conversations"] == []
        removed = client.delete(f"/api/service-inbox/{first['id']}/labels/{label_id}")
        assert removed.status_code == 200
        assert removed.json()["conversation"]["labels"] == []
        remaining = client.get("/api/service-inbox", params={"label_id": label_id})
        assert [row["id"] for row in remaining.json()["conversations"]] == [second["id"]]
        deleted = client.delete(f"/api/conversation-labels/{label_id}")
        assert deleted.status_code == 200
        deleted_secondary = client.delete(f"/api/conversation-labels/{secondary_id}")
        assert deleted_secondary.status_code == 200
        assert client.get("/api/conversation-labels").json()["labels"] == []

