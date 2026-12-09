from __future__ import annotations

import xml.etree.ElementTree as ET
from hashlib import sha1

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_xml(content: str, message_id: str | None = None) -> bytes:
    message_id = message_id or sha1(content.encode()).hexdigest()
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", "openid_demo_user"),
        ("CreateTime", "1700000000"),
        ("MsgType", "text"),
        ("Content", content),
        ("MsgId", message_id),
    ):
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def wechat_reply(client: TestClient, text: str, message_id: str) -> str:
    response = client.post(
        "/wechat/callback",
        content=wechat_xml(text, message_id),
        headers={"Content-Type": "text/xml; charset=utf-8"},
    )
    assert response.status_code == 200
    return ET.fromstring(response.content).findtext("Content", default="")


def test_keyword_reply_management_preview_and_wechat_callback(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        assert client.get("/api/keyword-replies").json() == {"rules": []}

        created = client.post("/api/keyword-replies", json={
            "name": "营业时间",
            "keywords": ["营业时间"],
            "match_mode": "contains",
            "reply": "每天 9:00-18:00",
            "enabled": True,
        })
        assert created.status_code == 201
        rule_id = created.json()["id"]

        preview = client.post("/api/keyword-replies/preview", json={"text": "请问营业时间？"})
        assert preview.status_code == 200
        assert preview.json()["matched"] is True
        assert preview.json()["rule"]["id"] == rule_id
        assert preview.json()["match_mode"] == "contains"
        assert preview.json()["reply"] == "每天 9:00-18:00"
        assert wechat_reply(client, "请问营业时间？", "keyword-reply-1") == "每天 9:00-18:00"

        updated = client.patch(f"/api/keyword-replies/{rule_id}", json={
            "name": "营业时间精确问法",
            "keywords": ["几点开门"],
            "match_mode": "exact",
            "reply": "工作日 10:00 开门",
        })
        assert updated.status_code == 200
        assert updated.json()["match_mode"] == "exact"
        assert client.post(
            "/api/keyword-replies/preview", json={"text": "请问几点开门"},
        ).json()["matched"] is False
        exact_preview = client.post(
            "/api/keyword-replies/preview", json={"text": "几点开门"},
        ).json()
        assert exact_preview["matched"] is True
        assert exact_preview["reply"] == "工作日 10:00 开门"
        assert wechat_reply(client, "几点开门", "keyword-reply-2") == "工作日 10:00 开门"

        disabled = client.patch(f"/api/keyword-replies/{rule_id}", json={"enabled": False})
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert client.post(
            "/api/keyword-replies/preview", json={"text": "几点开门"},
        ).json()["matched"] is False
        disabled_reply = wechat_reply(client, "几点开门", "keyword-reply-disabled")
        assert disabled_reply != "工作日 10:00 开门"

        assert client.delete(f"/api/keyword-replies/{rule_id}").status_code == 204
        assert client.get("/api/keyword-replies").json() == {"rules": []}

        legacy_faq = {
            "groups": [{
                "name": "旧版 FAQ",
                "keywords": ["退款政策"],
                "answer": "请在订单页申请退款。",
            }],
        }
        assert client.put("/api/keyword-faq", json=legacy_faq).status_code == 200
        priority_rule = client.post("/api/keyword-replies", json={
            "name": "退款规则优先回复",
            "keywords": ["退款政策"],
            "match_mode": "exact",
            "reply": "请在小程序订单页查看退款进度。",
            "enabled": True,
        })
        assert priority_rule.status_code == 201
        assert wechat_reply(client, "退款政策", "keyword-replies-prioritize-faq") == (
            "请在小程序订单页查看退款进度。"
        )


def test_keyword_reply_preview_uses_unsaved_draft_in_rule_order(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        edited = client.post("/api/keyword-replies", json={
            "name": "准备编辑的规则",
            "keywords": ["运费"],
            "match_mode": "contains",
            "reply": "旧答复",
            "enabled": True,
        }).json()
        priority = client.post("/api/keyword-replies", json={
            "name": "后保存的匹配规则",
            "keywords": ["退款"],
            "match_mode": "contains",
            "reply": "已保存答复",
            "enabled": True,
        }).json()
        original_rules = client.get("/api/keyword-replies").json()["rules"]

        edited_preview = client.post("/api/keyword-replies/preview", json={
            "text": "退款",
            "rule_id": edited["id"],
            "draft": {
                "name": "准备编辑的规则",
                "keywords": ["退款"],
                "match_mode": "contains",
                "reply": "编辑草稿答复",
                "enabled": True,
            },
        }).json()
        assert edited_preview["matched"] is True
        assert edited_preview["draft"] is True
        assert edited_preview["rule"]["id"] == edited["id"]
        assert edited_preview["reply"] == "编辑草稿答复"

        new_preview = client.post("/api/keyword-replies/preview", json={
            "text": "退款",
            "draft": {
                "name": "新建草稿规则",
                "keywords": ["退款"],
                "match_mode": "contains",
                "reply": "新建草稿答复",
                "enabled": True,
            },
        }).json()
        assert new_preview["matched"] is True
        assert new_preview["draft"] is False
        assert new_preview["rule"]["id"] == priority["id"]
        assert new_preview["reply"] == "已保存答复"

        disabled_preview = client.post("/api/keyword-replies/preview", json={
            "text": "仅停用草稿关键词",
            "draft": {
                "name": "停用草稿规则",
                "keywords": ["仅停用草稿关键词"],
                "match_mode": "contains",
                "reply": "停用草稿答复",
                "enabled": False,
            },
        }).json()
        assert disabled_preview["matched"] is False
        assert disabled_preview["reply"] is None

        assert client.get("/api/keyword-replies").json()["rules"] == original_rules
