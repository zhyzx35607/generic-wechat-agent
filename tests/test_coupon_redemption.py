from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_xml(sender: str, text: str, message_id: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"), ("FromUserName", sender),
        ("CreateTime", "1700000000"), ("MsgType", "text"),
        ("Content", text), ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8")


def callback(client: TestClient, sender: str, text: str, message_id: str, host: str = "testserver") -> str:
    response = client.post(
        "/wechat/callback", content=wechat_xml(sender, text, message_id),
        headers={"Content-Type": "text/xml; charset=utf-8", "Host": host},
    )
    assert response.status_code == 200
    return ET.fromstring(response.content).findtext("Content", default="")


def campaign_body(keyword: str, ends_at: datetime | None = None) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "name": "咖啡立减券",
        "keyword": keyword,
        "valid_from": (now - timedelta(minutes=1)).isoformat(),
        "valid_until": (ends_at or now + timedelta(hours=1)).isoformat(),
        "instructions": "到店出示二维码，由店员扫码核销。",
    }


def test_wechat_claim_personal_page_staff_scan_repeat_privacy_and_expiry(tmp_path, monkeypatch):
    monkeypatch.setenv("G4W_PUBLIC_BASE_URL", "http://testserver")
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, access_token="coupon-owner-token", runtime=PersonalRuntime(config.state_dir))
    admin = {"Authorization": "Bearer coupon-owner-token"}
    with TestClient(app) as client:
        assert client.get("/api/coupons").status_code == 401
        created = client.post("/api/coupons", headers=admin, json=campaign_body("咖啡券"))
        assert created.status_code == 201
        summary = client.get("/api/coupons", headers=admin).json()
        assert summary["claimed_count"] == 0
        assert summary["campaigns"][0]["keyword"] == "咖啡券"

        reply_a = callback(client, "openid-a", "咖啡券", "claim-a", host="attacker.example")
        link_a = reply_a.rsplit("\n", 1)[-1].split("：", 1)[-1]
        coupon_url_a = urlparse(link_a)
        coupon_id_a = coupon_url_a.path.rsplit("/", 1)[-1]
        ticket_a = parse_qs(coupon_url_a.query)["ticket"][0]
        assert "已为您领取" in reply_a
        assert "http://testserver/" in link_a and "attacker.example" not in link_a
        assert client.get(link_a).status_code == 200
        detail_url_a = f"/api/coupons/{coupon_id_a}/detail?ticket={ticket_a}"
        detail = client.get(detail_url_a).json()
        assert detail["status"] == "unused"
        assert detail["status_label"] == "未使用"
        qr = client.get(f"/api/coupons/{coupon_id_a}/qr.svg?ticket={ticket_a}")
        assert qr.status_code == 200 and b"<svg" in qr.content
        assert "优惠券" in client.get("/coupon-redemption").text

        redeemed = client.post("/api/coupons/redeem", headers=admin, json={"ticket": ticket_a})
        assert redeemed.status_code == 200
        assert redeemed.json()["already_redeemed"] is False
        assert client.get(detail_url_a).json()["status"] == "redeemed"
        repeated = client.post("/api/coupons/redeem", headers=admin, json={"ticket": ticket_a})
        assert repeated.json()["already_redeemed"] is True
        assert repeated.json()["coupon"]["used_at"] == redeemed.json()["coupon"]["used_at"]
        assert repeated.json()["coupon"]["staff_id"] == redeemed.json()["coupon"]["staff_id"]

        reply_b = callback(client, "openid-b", "咖啡券", "claim-b")
        link_b = reply_b.rsplit("\n", 1)[-1].split("：", 1)[-1]
        coupon_url_b = urlparse(link_b)
        ticket_b = parse_qs(coupon_url_b.query)["ticket"][0]
        assert coupon_url_b.path.rsplit("/", 1)[-1] != coupon_id_a
        assert client.get(f"/api/coupons/{coupon_id_a}/detail?ticket={ticket_b}").status_code == 403
        assert client.get(f"/api/coupons/{coupon_url_b.path.rsplit('/', 1)[-1]}/detail?ticket={ticket_b}").json()["status"] == "unused"
        summary = client.get("/api/coupons", headers=admin).json()
        assert summary["claimed_count"] == 2
        assert summary["redeemed_count"] == 1

        expiring = client.post(
            "/api/coupons", headers=admin,
            json=campaign_body("短效券", datetime.now(timezone.utc) + timedelta(seconds=5)),
        )
        assert expiring.status_code == 201
        expiring_reply = callback(client, "openid-c", "短效券", "claim-c")
        expiring_link = expiring_reply.rsplit("\n", 1)[-1].split("：", 1)[-1]
        expiring_url = urlparse(expiring_link)
        expiring_id = expiring_url.path.rsplit("/", 1)[-1]
        expiring_ticket = parse_qs(expiring_url.query)["ticket"][0]
        time.sleep(5.1)
        expired = client.get(f"/api/coupons/{expiring_id}/detail?ticket={expiring_ticket}")
        assert expired.json()["status"] == "expired"
        cannot_redeem = client.post("/api/coupons/redeem", headers=admin, json={"ticket": expiring_ticket})
        assert cannot_redeem.status_code == 400
        assert "已过期" in cannot_redeem.json()["detail"]


def test_coupon_links_fail_closed_without_trusted_public_base(tmp_path, monkeypatch):
    monkeypatch.delenv("G4W_PUBLIC_BASE_URL", raising=False)
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, access_token="coupon-owner-token", runtime=PersonalRuntime(config.state_dir))
    admin = {"Authorization": "Bearer coupon-owner-token"}
    with TestClient(app) as client:
        assert client.post("/api/coupons", headers=admin, json=campaign_body("安全测试券")).status_code == 201
        reply = callback(client, "openid-a", "安全测试券", "security-claim", host="attacker.example")
        assert "暂时无法领取" in reply
        assert "attacker.example" not in reply
        assert client.get("/api/coupons", headers=admin).json()["claimed_count"] == 0
