from __future__ import annotations

import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_xml(content: str, follower: str, message_id: str) -> bytes:
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", follower),
        ("CreateTime", "1700000000"),
        ("MsgType", "text"),
        ("Content", content),
        ("MsgId", message_id),
    ):
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def callback(client: TestClient, text: str, follower: str, message_id: str) -> str:
    response = client.post(
        "/wechat/callback",
        content=wechat_xml(text, follower, message_id),
        headers={"Content-Type": "text/xml; charset=utf-8"},
    )
    assert response.status_code == 200
    return ET.fromstring(response.content).findtext("Content", default="")


def test_service_order_progress_is_bound_to_follower_and_persists(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    runtime = PersonalRuntime(config.state_dir, responder=lambda text, _facts: f"AI handled: {text}")
    app = create_app(config=config, runtime=runtime)

    with TestClient(app) as client:
        first = client.post("/api/service-orders", json={
            "customer_id": "openid-customer-a",
            "order_number": "SVC-A1001",
            "title": "空调维修",
            "expected_completion": "2026-12-18",
            "milestones": [{"title": "已受理", "status": "进行中"}],
        })
        second = client.post("/api/service-orders", json={
            "customer_id": "openid-customer-b",
            "order_number": "SVC-B2002",
            "title": "设备安装",
            "expected_completion": "2026-12-20",
            "milestones": [{"title": "已受理", "status": "进行中"}],
        })
        assert first.status_code == second.status_code == 201
        first_id = first.json()["id"]

        update = client.post(f"/api/service-orders/{first_id}/milestones", json={
            "title": "配件已到，安排上门",
            "status": "进行中",
        })
        assert update.status_code == 200
        edited = client.put(f"/api/service-orders/{first_id}", json={
            "customer_id": "openid-customer-a",
            "order_number": "SVC-A1001",
            "title": "空调维修（已校订）",
            "expected_completion": "2026-12-19",
            "milestones": [
                {"title": "已受理并完成初检", "status": "已完成"},
                update.json()["milestones"][-1],
            ],
        })
        assert edited.status_code == 200

        own_orders = callback(client, "订单进度", "openid-customer-a", "progress-a-list")
        assert "SVC-A1001" in own_orders and "空调维修（已校订）" in own_orders
        assert "安排上门" in own_orders and "SVC-B2002" not in own_orders
        assert "预计完成：2026-12-19" in own_orders

        own_order = callback(client, "订单进度 SVC-A1001", "openid-customer-a", "progress-a-detail")
        assert "配件已到，安排上门" in own_order
        assert "• 已受理并完成初检：已完成" in own_order
        invalid_command = callback(client, "订单进度 invalid extra", "openid-customer-a", "progress-invalid")
        assert "请发送「订单进度」" in invalid_command
        other_order = callback(client, "订单进度 SVC-A1001", "openid-customer-b", "progress-b-denied")
        assert "SVC-A1001" not in other_order and "空调维修" not in other_order
        assert callback(client, "价格", "openid-customer-a", "unrelated-message") == "AI handled: 价格"

        # A newly constructed app reads the same persisted owner-console records.
        restored_app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
        with TestClient(restored_app) as restored:
            orders = restored.get("/api/service-orders").json()["orders"]
            saved = next(order for order in orders if order["id"] == first_id)
            assert saved["customer_id"] == "openid-customer-a"
            assert saved["title"] == "空调维修（已校订）"
            assert saved["expected_completion"] == "2026-12-19"
            assert saved["milestones"][-1]["title"] == "配件已到，安排上门"
