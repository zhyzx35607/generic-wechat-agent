from __future__ import annotations

import time

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_console_schedules_edits_cancels_and_sends_a_real_wechat_message(tmp_path, monkeypatch):
    config = Config(
        state_dir=tmp_path / "state",
        wechat_app_id="test-app-id",
        wechat_app_secret="test-app-secret",
    )
    runtime = PersonalRuntime(config.state_dir)
    app = create_app(config=config, runtime=runtime)
    app.state.service_inbox.request_handoff(
        "openid-scheduled", "请通知我活动安排", "scheduled-inbound", time.time(), "gh-demo",
    )
    sent_messages = []

    class WeChatResponse:
        status_code = 200

        def __init__(self, result):
            self.result = result

        def json(self):
            return self.result

    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.get",
        lambda *args, **kwargs: WeChatResponse({"access_token": "local-test-token", "expires_in": 7200}),
    )
    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.post",
        lambda *args, **kwargs: (
            sent_messages.append(kwargs["json"])
            or WeChatResponse({"errcode": 0, "errmsg": "ok", "msgid": "local-message-1"})
        ),
    )

    with TestClient(app) as client:
        users = client.get("/api/broadcast-users").json()["users"]
        target = next(user for user in users if user["id"] == "openid-scheduled")
        assert target["can_send"] is True
        payload = {
            "title": "周末活动提醒",
            "content": "周六下午三点见，期待与您相聚。",
            "recipients": [{"id": target["id"], "name": "活动用户"}],
            "send_at": time.time() + 3600,
        }

        past_schedule = client.post("/api/broadcast-schedules", json={**payload, "send_at": time.time() - 1})
        assert past_schedule.status_code == 422

        preview = client.post("/api/broadcast-schedules/preview", json=payload)
        assert preview.status_code == 200
        assert preview.json()["recipient_count"] == 1
        assert preview.json()["preview"]["content"] == payload["content"]

        created = client.post("/api/broadcast-schedules", json=payload)
        assert created.status_code == 201
        job = created.json()
        job_id = job["id"]
        assert job["status"] == "scheduled"

        edited = client.put(f"/api/broadcast-schedules/{job_id}", json={
            **payload,
            "title": "周末活动最终提醒",
            "content": "活动改到周六下午四点，期待与您相聚。",
            "send_at": time.time() + 1.5,
        })
        assert edited.status_code == 200

        cancelled = client.post("/api/broadcast-schedules", json={
            **payload,
            "title": "不应发送的提醒",
            "send_at": time.time() + 3600,
        })
        assert cancelled.status_code == 201
        cancelled_id = cancelled.json()["id"]
        assert client.post(f"/api/broadcast-schedules/{cancelled_id}/cancel").status_code == 200

        # TestClient runs the application's lifespan, so this verifies its real
        # polling worker dispatches a due notification without a manual trigger.
        deadline = time.monotonic() + 5
        sent_job = None
        while time.monotonic() < deadline:
            jobs = client.get("/api/broadcast-schedules").json()["schedules"]
            sent_job = next((item for item in jobs if item["id"] == job_id), None)
            if sent_job and sent_job["status"] in {"sent", "failed", "partial"}:
                break
            time.sleep(0.05)

        assert sent_messages == [{
            "touser": "openid-scheduled",
            "msgtype": "text",
            "text": {"content": "活动改到周六下午四点，期待与您相聚。"},
        }]
        assert sent_job is not None
        assert sent_job["status"] == "sent"
        assert sent_job["sent_count"] == 1
        assert sent_job["results"][0]["status"] == "sent"
        result_detail = client.get(f"/api/broadcast-schedules/{job_id}")
        assert result_detail.status_code == 200
        assert result_detail.json()["results"][0]["status"] == "sent"
        cancelled_job = next(item for item in jobs if item["id"] == cancelled_id)
        assert cancelled_job["status"] == "cancelled"
