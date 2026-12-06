from __future__ import annotations

import time
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def _wechat_xml(text: str, sender: str, message_id: str, created_at: int | None = None) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", sender),
        ("CreateTime", str(created_at or int(time.time()))),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8")


def _reply(client: TestClient, text: str, message_id: str) -> str:
    response = client.post(
        "/wechat/callback",
        content=_wechat_xml(text, "openid-customer", message_id),
        headers={"Content-Type": "text/xml; charset=utf-8"},
    )
    assert response.status_code == 200
    if response.text == "success":
        return response.text
    return ET.fromstring(response.content).findtext("Content", default="")


def test_wechat_handoff_pauses_auto_reply_and_console_sends_only_in_window(tmp_path, monkeypatch):
    config = Config(
        state_dir=tmp_path / "state",
        wechat_app_id="test-app-id",
        wechat_app_secret="test-app-secret",
    )
    runtime = PersonalRuntime(config.state_dir, responder=lambda _text, _facts: "机器人答复")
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
        lambda *args, **kwargs: FakeResponse({"access_token": "test-token", "expires_in": 7200}),
    )
    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.post",
        lambda *args, **kwargs: (
            sent_payloads.append(kwargs["json"])
            or FakeResponse({"errcode": 0, "errmsg": "ok", "msgid": "wx-message-1"})
        ),
    )

    with TestClient(app) as client:
        resource = client.post("/api/resources", json={
            "name": "入门手册",
            "description": "服务介绍",
            "keyword": "入门手册",
            "download_url": "https://example.com/guide.pdf",
        }).json()
        assert client.post(f"/api/resources/{resource['id']}/publish").status_code == 200

        queue_reply = _reply(client, "转人工", "handoff-1")
        assert "已为您转交人工客服" in queue_reply and "排队序号" in queue_reply
        pending = client.get("/api/service-inbox?status=pending").json()["conversations"]
        assert len(pending) == 1 and pending[0]["follower_id"] == "openid-customer"
        conversation_id = pending[0]["id"]
        assert client.post(f"/api/service-inbox/{conversation_id}/claim", json={}).status_code == 200

        app.state.service_inbox.append_customer_message(
            "openid-customer", "此前补充的问题", "old-follow-up", time.time() - 49 * 60 * 60,
            "gh_demo_account",
        )
        detail = client.get(f"/api/service-inbox/{conversation_id}").json()["conversation"]
        assert detail["reply_available"] is False
        assert "48 小时" in detail["reply_reason"]
        expired = client.post(
            f"/api/service-inbox/{conversation_id}/reply", json={"text": "暂时无法发送"},
        )
        assert expired.status_code == 409 and not sent_payloads

        assert _reply(client, "今天可以办理吗？", "active-follow-up") == "success"
        oversized = client.post(
            f"/api/service-inbox/{conversation_id}/reply", json={"text": "客" * 683},
        )
        assert oversized.status_code == 422 and not sent_payloads
        sent = client.post(
            f"/api/service-inbox/{conversation_id}/reply", json={"text": "可以，我来为您安排。"},
        )
        assert sent.status_code == 200 and sent.json()["sent"] is True
        assert sent_payloads[-1]["touser"] == "openid-customer"
        assert sent_payloads[-1]["text"]["content"] == "可以，我来为您安排。"
        detail = sent.json()["conversation"]
        assert detail["messages"][-1]["delivery_status"] == "sent"
        assert client.post(f"/api/service-inbox/{conversation_id}/finish").status_code == 200
        assert client.get("/api/service-inbox?status=closed").json()["conversations"][0]["id"] == conversation_id

        assert "下载链接：https://example.com/guide.pdf" in _reply(client, "入门手册", "resource-1")
        assert "请回复 1–5 分" in _reply(client, "评价", "rating-1")
        assert "请补充一句感受" in _reply(client, "5", "rating-2")
        assert "感谢您的评价" in _reply(client, "很满意", "rating-3")
        assert _reply(client, "预约", "appointment-1") == "目前还没有可预约的服务，请稍后再试。"
