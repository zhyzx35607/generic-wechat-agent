from __future__ import annotations

import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_xml(content: str, message_type: str = "text") -> bytes:
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", "openid_demo_user"),
        ("CreateTime", "1700000000"),
        ("MsgType", message_type),
        ("Content", content),
        ("MsgId", "1000000000000000001"),
    ):
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def content(response) -> str:
    assert response.status_code == 200
    return ET.fromstring(response.content).findtext("Content", default="")


def test_xml_callback_faq_help_reload_fallback_and_existing_routes(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    runtime = PersonalRuntime(config.state_dir, responder=lambda text, _facts: f"AI handled: {text}")
    app = create_app(config=config, runtime=runtime)

    with TestClient(app) as client:
        faq = {
            "groups": [{
                "name": "营业时间",
                "keywords": ["营业时间", "几点开门"],
                "answer": "每天 9:00-18:00",
            }],
        }
        assert client.put("/api/keyword-faq", json=faq).status_code == 200
        preview = client.post("/api/keyword-faq/preview", json={**faq, "text": "几点开门"})
        assert preview.json() == {
            "reply": "每天 9:00-18:00", "matched": True, "group": "营业时间",
        }

        xml_headers = {"Content-Type": "text/xml; charset=utf-8"}
        assert content(client.post(
            "/wechat/callback", content=wechat_xml("请问营业时间是什么？"), headers=xml_headers,
        )) == "每天 9:00-18:00"
        assert "营业时间" in content(client.post(
            "/wechat/callback", content=wechat_xml("帮助"), headers=xml_headers,
        ))
        assert content(client.post(
            "/wechat/callback", content=wechat_xml("周边有没有停车场"), headers=xml_headers,
        )) == "AI handled: 周边有没有停车场"

        faq["groups"][0]["answer"] = "更新后：10:00-19:00"
        assert client.put("/api/keyword-faq", json=faq).status_code == 200
        assert content(client.post(
            "/wechat/callback", content=wechat_xml("几点开门"), headers=xml_headers,
        )) == "更新后：10:00-19:00"

        event = client.post(
            "/wechat/callback", content=wechat_xml("图片", "image"), headers=xml_headers,
        )
        assert event.status_code == 200 and event.text == "success"
        assert client.get("/health").json() == {"status": "ok"}
        existing_chat = client.post("/api/chat", json={"text": "普通网页消息", "message_id": "web-1"})
        assert existing_chat.status_code == 200
        assert existing_chat.json()["reply"] == "AI handled: 普通网页消息"
