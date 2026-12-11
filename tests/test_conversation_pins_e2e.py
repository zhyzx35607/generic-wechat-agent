from __future__ import annotations

import time
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def _wechat_text(text: str, follower_id: str, message_id: str) -> bytes:
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", follower_id),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id),
    ):
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def test_wechat_callback_pin_unread_refresh_and_reply(tmp_path, monkeypatch):
    config = Config(
        state_dir=tmp_path / "state",
        wechat_app_id="smoke-app-id",
        wechat_app_secret="smoke-app-secret",
    )
    runtime = PersonalRuntime(config.state_dir)
    app = create_app(config=config, runtime=runtime)
    sent_payloads = []

    class FakeResponse:
        status_code = 200

        def __init__(self, result):
            self.result = result

        def json(self):
            return self.result

    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.get",
        lambda *args, **kwargs: FakeResponse({"access_token": "smoke-token", "expires_in": 7200}),
    )
    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.post",
        lambda *args, **kwargs: (
            sent_payloads.append(kwargs["json"])
            or FakeResponse({"errcode": 0, "errmsg": "ok", "msgid": "smoke-reply-1"})
        ),
    )

    follower_id = "openid-smoke-follow-up"
    with TestClient(app) as client:
        callback = client.post(
            "/wechat/callback",
            content=_wechat_text("转人工", follower_id, "smoke-inbound-1"),
            headers={"Content-Type": "text/xml; charset=utf-8"},
        )
        assert callback.status_code == 200
        assert "已为您转交人工客服" in ET.fromstring(callback.content).findtext("Content", default="")

        conversations = client.get("/api/service-inbox?status=pending").json()["conversations"]
        conversation = next(item for item in conversations if item["follower_id"] == follower_id)
        conversation_id = conversation["id"]
        assert conversation["unread"] is True
        assert client.post(f"/api/service-inbox/{conversation_id}/pin").json()["conversation"]["pinned"] is True
        assert client.post(f"/api/service-inbox/{conversation_id}/mark-read").json()["conversation"]["unread"] is False
        assert client.post(f"/api/service-inbox/{conversation_id}/mark-unread").json()["conversation"]["unread"] is True

    refreshed_app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    with TestClient(refreshed_app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert 'id="service-inbox-pinned-list"' in page.text
        unread = client.get("/api/service-inbox", params={"read_status": "unread"}).json()
        refreshed = next(item for item in unread["conversations"] if item["id"] == conversation_id)
        assert refreshed["pinned"] is True and refreshed["unread"] is True
        assert unread["unread_count"] == 1

        detail = client.get(f"/api/service-inbox/{conversation_id}")
        assert detail.status_code == 200
        assert detail.json()["conversation"]["messages"][-1]["text"] == "转人工"

        assert client.post(f"/api/service-inbox/{conversation_id}/claim", json={}).status_code == 200
        reply = client.post(
            f"/api/service-inbox/{conversation_id}/reply", json={"text": "您好，我来为您查询。"},
        )
        assert reply.status_code == 200 and reply.json()["sent"] is True
        assert sent_payloads[-1]["touser"] == follower_id
        assert sent_payloads[-1]["text"]["content"] == "您好，我来为您查询。"
        assert reply.json()["conversation"]["unread"] is False
        assert reply.json()["conversation"]["pinned"] is True
        assert [message["role"] for message in reply.json()["conversation"]["messages"]] == [
            "customer", "operator",
        ]
        assert client.get("/api/service-inbox", params={"read_status": "unread"}).json()["unread_count"] == 0
        assert client.post(f"/api/service-inbox/{conversation_id}/unpin").json()["conversation"]["pinned"] is False
