from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app
from G4W.wechat.official_account import OfficialAccountCustomerService


def test_follow_up_due_dates_filter_pending_and_persist_on_restart(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    inbox = app.state.service_inbox
    now = datetime.now(timezone.utc).replace(microsecond=0)
    due_at = (now - timedelta(hours=1)).isoformat()
    scheduled_at = (now + timedelta(days=1)).isoformat()
    changed_scheduled_at = (now + timedelta(days=2)).isoformat()

    due_conversation = inbox.request_handoff(
        "openid-due", "请问订单进度？", "message-due", now.timestamp(), "gh-account",
    )
    scheduled_conversation = inbox.request_handoff(
        "openid-scheduled", "想了解营业时间。", "message-scheduled", now.timestamp(), "gh-account",
    )
    cleared_conversation = inbox.request_handoff(
        "openid-cleared", "咨询退货流程。", "message-cleared", now.timestamp(), "gh-account",
    )
    inbox.append_customer_message(
        "openid-due", "订单号是 A123。", "message-due-2", now.timestamp() + 1, "gh-account",
    )

    with TestClient(app) as client:
        due_update = client.patch(
            f"/api/service-inbox/{due_conversation['id']}/follow-up",
            json={"status": "todo", "assignee": "小李", "note": "核实物流状态", "follow_up_due_at": due_at},
        )
        assert due_update.status_code == 200
        assert due_update.json()["conversation"]["follow_up_status"] == "todo"
        scheduled_update = client.patch(
            f"/api/service-inbox/{scheduled_conversation['id']}/follow-up",
            json={"follow_up_due_at": scheduled_at},
        )
        assert scheduled_update.status_code == 200
        invalid_update = client.patch(
            f"/api/service-inbox/{scheduled_conversation['id']}/follow-up",
            json={"follow_up_due_at": "2026-12-17T09:30:00"},
        )
        assert invalid_update.status_code == 422
        cleared_update = client.patch(
            f"/api/service-inbox/{cleared_conversation['id']}/follow-up",
            json={"follow_up_due_at": due_at},
        )
        assert cleared_update.status_code == 200
        finished = client.patch(
            f"/api/service-inbox/{cleared_conversation['id']}/follow-up",
            json={"status": "done"},
        )
        assert finished.status_code == 200
        todos = client.get("/api/service-inbox?follow_up_status=todo").json()["conversations"]
        completed = client.get("/api/service-inbox?follow_up_status=done").json()["conversations"]
        assert {item["id"] for item in todos} == {due_conversation["id"], scheduled_conversation["id"]}
        assert [item["id"] for item in completed] == [cleared_conversation["id"]]

        due_rows = client.get("/api/service-inbox?follow_up_due=due").json()["conversations"]
        scheduled_rows = client.get(
            "/api/service-inbox?follow_up_due=scheduled",
        ).json()["conversations"]
        assert [item["id"] for item in due_rows] == [due_conversation["id"], cleared_conversation["id"]]
        assert [item["id"] for item in scheduled_rows] == [scheduled_conversation["id"]]
        assert set(item["id"] for item in due_rows).isdisjoint(
            item["id"] for item in scheduled_rows
        )

        pending_ids = {
            item["id"]
            for item in client.get("/api/service-inbox?status=pending").json()["conversations"]
        }
        assert scheduled_conversation["id"] not in pending_ids
        assert due_conversation["id"] in pending_ids
        assert cleared_conversation["id"] in pending_ids

        changed = client.patch(
            f"/api/service-inbox/{scheduled_conversation['id']}/follow-up",
            json={"follow_up_due_at": changed_scheduled_at},
        )
        assert changed.status_code == 200
        assert datetime.fromisoformat(
            changed.json()["conversation"]["follow_up_due_at"],
        ) == datetime.fromisoformat(changed_scheduled_at)

        cleared = client.patch(
            f"/api/service-inbox/{cleared_conversation['id']}/follow-up",
            json={"follow_up_due_at": None},
        )
        assert cleared.status_code == 200
        assert cleared.json()["conversation"]["follow_up_due_at"] is None
        assert [
            item["id"] for item in client.get(
                "/api/service-inbox?follow_up_due=due",
            ).json()["conversations"]
        ] == [due_conversation["id"]]

    refreshed_app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    with TestClient(refreshed_app) as client:
        scheduled = client.get(
            "/api/service-inbox?follow_up_due=scheduled",
        ).json()["conversations"]
        assert [item["id"] for item in scheduled] == [scheduled_conversation["id"]]
        assert datetime.fromisoformat(
            scheduled[0]["follow_up_due_at"],
        ) == datetime.fromisoformat(changed_scheduled_at)

        due_detail = client.get(f"/api/service-inbox/{due_conversation['id']}").json()["conversation"]
        cleared_detail = client.get(
            f"/api/service-inbox/{cleared_conversation['id']}",
        ).json()["conversation"]
        assert due_detail["follow_up_status"] == "todo"
        assert due_detail["follow_up_assignee"] == "小李"
        assert due_detail["follow_up_note"] == "核实物流状态"
        assert due_detail["follow_up_due_at"] == due_at
        assert cleared_detail["follow_up_due_at"] is None
        assert cleared_detail["follow_up_status"] == "done"
        assert [message["text"] for message in due_detail["messages"]] == [
            "请问订单进度？", "订单号是 A123。",
        ]
        assert [message["text"] for message in cleared_detail["messages"]] == ["咨询退货流程。"]


def test_reply_requires_active_conversation_and_clears_unanswered_wait(tmp_path, monkeypatch):
    config = Config(
        state_dir=tmp_path / "state",
        wechat_app_id="test-app-id",
        wechat_app_secret="test-app-secret",
    )
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    inbox = app.state.service_inbox
    now = datetime.now(timezone.utc).replace(microsecond=0)
    oldest = inbox.request_handoff(
        "openid-oldest", "最初的客户问题", "message-oldest",
        (now - timedelta(hours=3)).timestamp(), "gh-account",
    )
    planned_reply_due_at = (now + timedelta(days=1)).isoformat()
    inbox.update_follow_up(oldest["id"], follow_up_due_at=planned_reply_due_at)
    recent = inbox.request_handoff(
        "openid-recent", "较新的客户问题", "message-recent",
        (now - timedelta(hours=1)).timestamp(), "gh-account",
    )
    status_calls = []
    sent_messages = []

    def available_reply_status(self, last_customer_message_at, platform=""):
        status_calls.append((last_customer_message_at, platform))
        return {
            "available": True,
            "reason": "mock reply available",
            "window_seconds": 48 * 60 * 60,
            "window_expires_at": "",
            "permission_state": "available",
        }

    def send_text(self, follower_id, text):
        sent_messages.append((follower_id, text))
        return {"msgid": "mock-reply-id"}

    monkeypatch.setattr(OfficialAccountCustomerService, "reply_status", available_reply_status)
    monkeypatch.setattr(OfficialAccountCustomerService, "send_text", send_text)

    with TestClient(app) as client:
        rejected = client.post(
            f"/api/service-inbox/{oldest['id']}/reply", json={"text": "尚未领取的回复"},
        )
        assert rejected.status_code == 409
        assert sent_messages == []
        assert inbox.get_conversation(oldest["id"])["status"] == "pending"

        for conversation in (oldest, recent):
            claimed = client.post(
                f"/api/service-inbox/{conversation['id']}/claim", json={"operator": "小李"},
            )
            assert claimed.status_code == 200
            assert claimed.json()["conversation"]["status"] == "active"

        before_reply = client.get(
            "/api/service-inbox?status=active&sort_by=unanswered",
        ).json()["conversations"]
        assert [item["id"] for item in before_reply] == [oldest["id"], recent["id"]]
        assert before_reply[0]["unanswered_seconds"] >= 2 * 3600
        assert before_reply[1]["unanswered_seconds"] >= 50 * 60

        reply = client.post(
            f"/api/service-inbox/{oldest['id']}/reply", json={"text": "您好，我来为您查询。"},
        )
        assert reply.status_code == 200
        result = reply.json()
        assert result["sent"] is True
        assert result["conversation"]["status"] == "active"
        assert [message["role"] for message in result["conversation"]["messages"]] == [
            "customer", "operator",
        ]
        assert result["conversation"]["messages"][0]["text"] == "最初的客户问题"
        assert result["conversation"]["messages"][1]["text"] == "您好，我来为您查询。"
        assert result["conversation"]["follow_up_due_at"] == planned_reply_due_at
        assert sent_messages == [("openid-oldest", "您好，我来为您查询。")]
        assert status_calls

        after_reply = client.get(
            "/api/service-inbox?status=active&sort_by=unanswered",
        ).json()["conversations"]
        assert [item["id"] for item in after_reply] == [recent["id"], oldest["id"]]
        replied = next(item for item in after_reply if item["id"] == oldest["id"])
        assert replied["unanswered_since"] is None
        assert replied["unanswered_seconds"] is None
