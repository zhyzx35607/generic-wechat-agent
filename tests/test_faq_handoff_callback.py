from __future__ import annotations

import xml.etree.ElementTree as ET
from hashlib import sha1

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def _wechat_xml(text: str, sender: str, message_id: str) -> bytes:
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", sender),
        ("CreateTime", "1700000000"),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id or sha1(text.encode()).hexdigest()),
    ):
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def _reply(response) -> str:
    assert response.status_code == 200
    return ET.fromstring(response.content).findtext("Content", default="")


def test_real_wechat_callback_answers_faq_and_routes_unresolved_chats(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    generated_questions = []

    def responder(text, _facts):
        generated_questions.append(text)
        return "Speculative answer"

    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir, responder=responder))

    with TestClient(app) as client:
        created = client.post("/api/faq-handoff/faqs", json={
            "category": "营业信息",
            "question": "你们几点营业？",
            "keywords": ["营业时间", "几点营业"],
            "answer": "每天 9:00 至 18:00。",
            "source_url": "https://example.com/hours",
            "effective_date": "2025-01-01",
        })
        assert created.status_code == 201
        faq_id = created.json()["id"]
        edited = client.patch(f"/api/faq-handoff/faqs/{faq_id}", json={"answer": "每日 9:00 至 18:00。"})
        assert edited.json()["answer"] == "每日 9:00 至 18:00。"
        assert client.post(f"/api/faq-handoff/faqs/{faq_id}/publish", json={}).json()["status"] == "published"
        assert client.put("/api/keyword-faq", json={
            "groups": [{"name": "Legacy hours", "keywords": ["几点营业"], "answer": "Legacy answer"}],
        }).status_code == 200

        headers = {"Content-Type": "text/xml; charset=utf-8"}

        def send(text: str, sender: str, message_id: str) -> str:
            return _reply(client.post(
                "/wechat/callback",
                content=_wechat_xml(text, sender, message_id),
                headers=headers,
            ))

        answer = send("你们几点营业？", "faq-customer", "faq-question")
        assert "每日 9:00 至 18:00。" in answer
        assert "https://example.com/hours" in answer
        assert "匹配置信度：高" in answer
        assert "人工客服" in answer

        low_reply = send("请问哪里可以停车？", "low-customer", "low-question")
        assert "已为您转交人工客服" in low_reply
        human_reply = send("人工", "human-customer", "human-request")
        assert "已为您转交人工客服" in human_reply
        assert generated_questions == []

        tickets = client.get("/api/faq-handoff/tickets").json()["tickets"]
        low_ticket = next(ticket for ticket in tickets if ticket["follower_id"] == "low-customer")
        assert low_ticket["reason"] == "low_confidence"
        assert low_ticket["confidence"] == "low"
        inbox = client.get("/api/service-inbox?status=pending").json()["conversations"]
        human_conversation = next(item for item in inbox if item["follower_id"] == "human-customer")
        assert human_conversation["messages"][0]["text"] == "人工"

        ticket_id = low_ticket["id"]
        assigned = client.patch(f"/api/faq-handoff/tickets/{ticket_id}", json={"assigned_to": "Operator A"})
        assert assigned.json()["status"] == "assigned"
        assert assigned.json()["assigned_to"] == "Operator A"
        note = client.post(f"/api/faq-handoff/tickets/{ticket_id}/notes", json={"text": "Check parking directions."})
        assert note.json()["notes"][0]["text"] == "Check parking directions."
        response = client.post(f"/api/faq-handoff/tickets/{ticket_id}/response", json={})
        assert response.json()["response"]
        assert response.json()["ticket"]["suggested_reply"] == response.json()["response"]
        assert any(item["id"] == ticket_id for item in client.get("/api/faq-handoff/tickets").json()["tickets"])
        assert client.patch(f"/api/faq-handoff/tickets/{ticket_id}", json={"status": "resolved"}).json()["status"] == "resolved"
        assert all(item["id"] != ticket_id for item in client.get("/api/faq-handoff/tickets").json()["tickets"])
        assert any(
            item["id"] == ticket_id
            for item in client.get("/api/faq-handoff/tickets?status=resolved").json()["tickets"]
        )

        assert client.post(f"/api/faq-handoff/faqs/{faq_id}/archive", json={}).json()["status"] == "archived"
        imported = client.post("/api/faq-handoff/faqs/import", json={
            "content": (
                "category,question,keywords,answer,source_url,effective_date\n"
                "联系,如何联系？,联系方式|电话,请查看联系页面。,https://example.com/contact,2025-01-01\n"
            ),
        })
        assert imported.status_code == 200
        assert imported.json()["imported"] == 1
        assert imported.json()["faqs"][0]["status"] == "draft"
