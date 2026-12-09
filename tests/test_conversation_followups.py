from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app
from generic_wechat_agent.service_inbox import ServiceInboxStore


def test_follow_up_update_persists_filters_and_opens_original_thread(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        conversation = app.state.service_inbox.request_handoff(
            "openid-customer", "请问订单进度？", "message-1", 1_700_000_000, "gh-account",
        )
        app.state.service_inbox.append_customer_message(
            "openid-customer", "订单号是 A123。", "message-2", 1_700_000_010, "gh-account",
        )
        conversation_id = conversation["id"]
        other_conversation = app.state.service_inbox.request_handoff(
            "openid-other", "想了解营业时间。", "message-3", 1_700_000_020, "gh-account",
        )

        updated = client.patch(
            f"/api/service-inbox/{conversation_id}/follow-up",
            json={"status": "todo", "assignee": "小李", "note": "核实物流状态"},
        )
        assert updated.status_code == 200
        assert updated.json()["conversation"]["follow_up_status"] == "todo"
        finished = client.patch(
            f"/api/service-inbox/{other_conversation['id']}/follow-up",
            json={"status": "done"},
        )
        assert finished.status_code == 200

        todos = client.get("/api/service-inbox?follow_up_status=todo").json()["conversations"]
        completed_conversations = client.get(
            "/api/service-inbox?follow_up_status=done",
        ).json()["conversations"]
        assert [item["id"] for item in todos] == [conversation_id]
        assert [item["id"] for item in completed_conversations] == [other_conversation["id"]]

        original = client.get(f"/api/service-inbox/{todos[0]['id']}").json()["conversation"]
        assert [message["text"] for message in original["messages"]] == [
            "请问订单进度？", "订单号是 A123。",
        ]
        assert original["follow_up_assignee"] == "小李"
        assert original["follow_up_note"] == "核实物流状态"

    persisted = ServiceInboxStore(config.state_dir).get_conversation(conversation_id)
    assert persisted["follow_up_status"] == "todo"
    assert persisted["follow_up_assignee"] == "小李"
    assert persisted["follow_up_note"] == "核实物流状态"
