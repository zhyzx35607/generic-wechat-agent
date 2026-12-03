from __future__ import annotations

import xml.etree.ElementTree as ET
from hashlib import sha1

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def test_console_mapping_publish_replacement_is_used_by_callback(tmp_path):
    config = Config(state_dir=tmp_path / "state", wechat_callback_token="test-callback-token")
    runtime = PersonalRuntime(config.state_dir, responder=lambda text, _facts: f"AI handled: {text}")
    app = create_app(config=config, runtime=runtime)
    headers = {"order_number": "ref", "phone_suffix": "tail", "status": "phase", "tracking_info": "shipment"}

    with TestClient(app) as client:
        assert client.get("/api/order-lookup").json() == {"active": False, "count": 0}
        first_csv = "ref,tail,phase,shipment\nA1001,4821,运输中,已到分拨中心\n"
        incomplete = client.post("/api/order-lookup/preview", json={"csv_text": first_csv})
        assert incomplete.json()["headers"] == ["ref", "tail", "phase", "shipment"]
        assert incomplete.json()["errors"]
        preview = client.post("/api/order-lookup/preview", json={"csv_text": first_csv, "mapping": headers})
        assert preview.status_code == 200
        assert preview.json()["preview"][0]["tracking_info"] == "已到分拨中心"
        assert client.post("/api/order-lookup/publish", json={"csv_text": first_csv, "mapping": headers}).json() == {
            "count": 1, "published": True,
        }

        replacement = "ref,tail,phase,shipment\nB2002,7304,待发货,尚未出库\n"
        client.post("/api/order-lookup/publish", json={"csv_text": replacement, "mapping": headers})
        assert client.get("/api/order-lookup").json() == {"active": True, "count": 1}

        def callback(text: str) -> str:
            xml = ET.Element("xml")
            for name, value in (("ToUserName", "gh_demo"), ("FromUserName", "follower"), ("MsgType", "text"), ("Content", text)):
                ET.SubElement(xml, name).text = value
            timestamp, nonce = "1700000000", "test-nonce"
            signature = sha1("".join(sorted((config.wechat_callback_token, timestamp, nonce))).encode()).hexdigest()
            response = client.post(
                f"/wechat/callback?signature={signature}&timestamp={timestamp}&nonce={nonce}",
                content=ET.tostring(xml),
                headers={"Content-Type": "text/xml"},
            )
            assert response.status_code == 200
            return ET.fromstring(response.content).findtext("Content", default="")

        assert "未找到匹配订单" in callback("查单 A1001 4821")
        assert "订单状态：待发货" in callback("查单 B2002 7304")
