from __future__ import annotations

import time
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def _wechat_xml(sender: str, message_id: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", sender),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", "转人工"),
        ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8")


def _create_conversation(client: TestClient, sender: str, message_id: str) -> dict:
    response = client.post(
        "/wechat/callback",
        content=_wechat_xml(sender, message_id),
        headers={"Content-Type": "text/xml; charset=utf-8"},
    )
    assert response.status_code == 200
    conversations = client.get("/api/service-inbox?status=pending").json()["conversations"]
    return next(item for item in conversations if item["follower_id"] == sender)


def test_followup_status_filter_jump_and_persistence(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))

    with TestClient(app) as client:
        pending = _create_conversation(client, "customer-pending", "followup-1")
        following = _create_conversation(client, "customer-following", "followup-2")

        saved = client.put(
            f"/api/service-inbox/{pending['id']}/followup",
            json={"status": "pending", "owner": "值班客服甲", "note": "明早回电确认订单。"},
        )
        assert saved.status_code == 200
        assert client.put(
            f"/api/service-inbox/{following['id']}/followup",
            json={"status": "following", "owner": "值班客服乙", "note": "已联系，等待用户回复。"},
        ).status_code == 200

        pending_list = client.get("/api/service-inbox?followup_status=pending").json()["conversations"]
        following_list = client.get("/api/service-inbox?followup_status=following").json()["conversations"]
        assert [item["id"] for item in pending_list] == [pending["id"]]
        assert [item["id"] for item in following_list] == [following["id"]]

        original = client.get(f"/api/service-inbox/{pending['id']}").json()["conversation"]
        assert original["id"] == pending["id"]
        assert original["follower_id"] == "customer-pending"
        assert original["followup_note"] == "明早回电确认订单。"

    restarted = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    with TestClient(restarted) as client:
        restored = client.get(f"/api/service-inbox/{pending['id']}").json()["conversation"]
        assert restored["followup_status"] == "pending"
        assert restored["followup_owner"] == "值班客服甲"
        assert restored["followup_note"] == "明早回电确认订单。"
