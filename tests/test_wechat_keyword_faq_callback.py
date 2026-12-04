from __future__ import annotations

import xml.etree.ElementTree as ET
from hashlib import sha1

from fastapi.testclient import TestClient
from generic_wechat_agent.order_lookup import publish_csv

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_xml(
    content: str, message_type: str = "text", message_id: str | None = None,
) -> bytes:
    message_id = message_id or sha1(f"{message_type}:{content}".encode()).hexdigest()
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", "openid_demo_user"),
        ("CreateTime", "1700000000"),
        ("MsgType", message_type),
        ("Content", content),
        ("MsgId", message_id),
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
        assert "营业时间" in content(client.post(
            "/wechat/callback", content=wechat_xml("/help", message_id="help-command"), headers=xml_headers,
        ))
        assert content(client.post(
            "/wechat/callback", content=wechat_xml("预约", message_id="appointment-help"), headers=xml_headers,
        )) == "目前还没有可预约的服务，请稍后再试。"
        assert "已退出预约" in content(client.post(
            "/wechat/callback", content=wechat_xml("0", message_id="appointment-exit"), headers=xml_headers,
        ))
        fallback = content(client.post(
            "/wechat/callback", content=wechat_xml("周边有没有停车场"), headers=xml_headers,
        ))
        assert "已为您转交人工客服" in fallback
        tickets = client.get("/api/faq-handoff/tickets").json()["tickets"]
        assert tickets[0]["question"] == "周边有没有停车场"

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


def test_xml_callback_completes_lead_and_owner_can_filter_update_and_export(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    form_config = {
        "forms": [{
            "id": "consult",
            "name": "咨询申请",
            "consent_text": "我同意为处理本次咨询收集并使用这些信息。",
            "fields": [
                {"key": "name", "label": "怎么称呼您", "required": True},
                {"key": "phone", "label": "联系电话", "required": True},
                {"key": "request_type", "label": "需求类型", "required": True},
                {"key": "preferred_time", "label": "方便联系时间", "required": False},
                {"key": "requirements", "label": "其他要求", "required": False},
            ],
        }],
        "keyword_triggers": [],
    }

    with TestClient(app) as client:
        assert client.put("/api/lead-capture/forms", json=form_config).status_code == 200
        assert client.put("/api/keyword-faq", json={
            "groups": [{
                "name": "预约咨询", "keywords": ["预约咨询"], "answer": "",
                "lead_form_id": "consult",
            }],
        }).status_code == 200
        headers = {"Content-Type": "text/xml; charset=utf-8"}

        def send(text: str, message_id: str) -> str:
            response = client.post(
                "/wechat/callback", content=wechat_xml(text, message_id=message_id), headers=headers,
            )
            return content(response)

        first_reply = send("我要预约咨询", "lead-1")
        assert "我同意为处理本次咨询" in first_reply
        assert send("我要预约咨询", "lead-1") == first_reply
        assert len(client.get("/api/leads").json()["leads"]) == 1
        assert "怎么称呼您" in send("同意", "lead-2")
        assert "联系电话" in send("王女士", "lead-3")
        assert "需求类型" in send("13800138000", "lead-4")
        assert "方便联系时间" in send("到店咨询", "lead-5")
        assert "其他要求" in send("周五下午", "lead-6")
        confirmation = send("需要无障碍停车位", "lead-7")
        assert "已收到您的需求" in confirmation
        assert "需要无障碍停车位" in confirmation

        saved = client.get("/api/leads?status=new").json()["leads"][0]
        assert saved["data"] == {
            "name": "王女士", "phone": "13800138000", "request_type": "到店咨询",
            "preferred_time": "周五下午", "requirements": "需要无障碍停车位",
        }
        assert saved["consent_text"] == form_config["forms"][0]["consent_text"]
        assert saved["consent_given"] is True
        assert len(saved["conversation_timestamps"]) == 7
        lead_id = saved["id"]

        menu = {
            "title": "访客帮助", "entry_keywords": ["访客帮助"], "welcome": "请选择服务。",
            "nodes": [{"number": "1", "label": "提交需求", "lead_form_id": "consult"}],
        }
        assert client.put("/api/service-menu", json=menu).status_code == 200
        assert "请选择服务" in send("访客帮助", "menu-1")
        assert "咨询申请" in send("1", "menu-2")
        incomplete = client.get("/api/leads?status=in_progress").json()["leads"]
        assert len(incomplete) == 1
        assert incomplete[0]["source_menu"] == "访客帮助 / 提交需求"

        updated = client.patch("/api/leads/" + lead_id, json={
            "status": "completed", "assigned_to": "客服甲", "tag": "预约",
        })
        assert updated.status_code == 200
        filters = {"status": "completed", "tag": "预约", "assignee": "客服甲"}
        filtered = client.get("/api/leads", params=filters)
        assert [lead["id"] for lead in filtered.json()["leads"]] == [lead_id]
        exported = client.get("/api/leads/export.csv", params={"status": "completed", "tag": "预约"})
        assert exported.status_code == 200
        assert "王女士" in exported.text
        assert "需要无障碍停车位" in exported.text
        assert "我同意为处理本次咨询" in exported.text


def test_xml_callback_order_lookup_requires_both_identifiers(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    runtime = PersonalRuntime(config.state_dir, responder=lambda text, _facts: f"AI handled: {text}")
    publish_csv(
        "订单号,手机尾号,订单状态,物流公司,运单号,物流信息,下一步,客服指引\n"
        "A1001,4821,已发货,顺丰,SF123,包裹已到杭州分拨中心,预计明日送达,回复客服联系商家。\n",
        state_dir=config.state_dir,
    )
    app = create_app(config=config, runtime=runtime)

    with TestClient(app) as client:
        headers = {"Content-Type": "text/xml; charset=utf-8"}
        settings = {
            "services": [{
                "id": "consultation", "name": "咨询服务", "description": "",
                "duration_minutes": 60, "active": True,
            }],
            "weekly_availability": {
                weekday: [{"start": "09:00", "end": "10:00"}]
                for weekday in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
            },
            "blackout_dates": [],
            "slot_capacity": 1,
            "confirmation_template": "预约成功：{service}，{date} {time}。",
        }
        assert client.put("/api/appointments/settings", json=settings).status_code == 200

        assert client.put("/api/lead-capture/forms", json={
            "forms": [{
                "id": "consult", "name": "咨询申请", "consent_text": "请确认提交咨询。",
                "fields": [{"key": "name", "label": "怎么称呼您", "required": True}],
            }],
            "keyword_triggers": [],
        }).status_code == 200
        assert client.put("/api/keyword-faq", json={
            "groups": [{
                "name": "咨询申请", "keywords": ["提交咨询"], "answer": "",
                "lead_form_id": "consult",
            }],
        }).status_code == 200

        def callback(text: str, message_id: str) -> str:
            return content(client.post(
                "/wechat/callback", content=wechat_xml(text, message_id=message_id), headers=headers,
            ))

        assert "订单号 手机尾号" in callback("查单", "lookup-help")
        assert "请确认提交咨询" in callback("提交咨询", "lookup-lead-start")
        successful = callback("查单 A1001 4821", "lookup-success")
        assert "订单状态：已发货" in successful
        assert "物流：顺丰，运单号 SF123，包裹已到杭州分拨中心" in successful
        assert "下一步：预计明日送达" in successful
        assert "未找到匹配订单" in callback("查单 A1001 9999", "lookup-mismatch")
        assert "怎么称呼您" in callback("同意", "lookup-lead-resume")
        assert "已收到您的需求" in callback("小王", "lookup-lead-complete")

        assert "1. 咨询服务" in callback("预约", "lookup-appointment-start")
        assert "订单状态：已发货" in callback("查单 A1001 4821", "lookup-during-appointment")
        assert "请选择预约服务" in callback("无效选择", "lookup-appointment-resume")
        assert "已退出预约" in callback("0", "lookup-appointment-exit")
