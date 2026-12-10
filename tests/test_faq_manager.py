from __future__ import annotations

import xml.etree.ElementTree as ET
from hashlib import sha1

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_xml(text: str) -> bytes:
    message = ET.Element("xml")
    values = (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", "openid_demo_user"),
        ("CreateTime", "1700000000"),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", sha1(text.encode()).hexdigest()),
    )
    for name, value in values:
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def test_faq_manager_console_preview_persistence_and_wechat_reply(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        page = client.get("/faq-manager")
        assert page.status_code == 200
        assert "常见问题" in page.text

        draft = {
            "question": "营业时间",
            "keywords": ["营业时间", "几点营业"],
            "match_mode": "contains",
            "answer": "每天 9:00-18:00",
            "enabled": True,
        }
        draft_preview = client.post("/api/faq-manager/preview", json={
            "text": "请问营业时间？",
            "draft": draft,
        })
        assert draft_preview.json()["matched"] is True
        assert draft_preview.json()["draft"] is True
        assert draft_preview.json()["answer"] == "每天 9:00-18:00"

        created = client.post("/api/faq-manager/faqs", json=draft)
        assert created.status_code == 201
        faq_id = created.json()["id"]

        preview = client.post("/api/faq-manager/preview", json={
            "text": "请问营业时间？",
        })
        assert preview.json()["matched"] is True
        assert preview.json()["answer"] == "每天 9:00-18:00"

        disabled = client.patch(f"/api/faq-manager/faqs/{faq_id}", json={"enabled": False})
        assert disabled.status_code == 200
        assert client.post("/api/faq-manager/preview", json={
            "text": "几点营业",
        }).json()["matched"] is False
        assert client.patch(
            f"/api/faq-manager/faqs/{faq_id}", json={"enabled": True},
        ).json()["enabled"] is True
        updated = client.patch(f"/api/faq-manager/faqs/{faq_id}", json={
            "answer": "每天 10:00-19:00",
        })
        assert updated.json()["answer"] == "每天 10:00-19:00"

    reopened_app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    with TestClient(reopened_app) as client:
        saved = client.get("/api/faq-manager/faqs").json()["faqs"]
        assert len(saved) == 1
        assert saved[0]["answer"] == "每天 10:00-19:00"
        response = client.post(
            "/wechat/callback",
            content=wechat_xml("请问营业时间？"),
            headers={"Content-Type": "text/xml; charset=utf-8"},
        )
        assert response.status_code == 200
        assert ET.fromstring(response.content).findtext("Content") == "每天 10:00-19:00"
