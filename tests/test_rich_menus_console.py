from __future__ import annotations

import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def wechat_event(event: str, *, event_key: str = "") -> bytes:
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_demo_account"),
        ("FromUserName", "openid_demo_user"),
        ("CreateTime", "1700000000"),
        ("MsgType", "event"),
        ("Event", event),
        ("EventKey", event_key),
    ):
        ET.SubElement(message, name).text = value
    return ET.tostring(message, encoding="utf-8")


def test_console_menu_publish_and_real_wechat_click_callback(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    menu = {
        "buttons": [{
            "id": "help", "name": "帮助", "children": [
                {"id": "hours", "name": "营业时间", "action": {"type": "text", "value": "每天 9:00-18:00。"}},
                {"id": "website", "name": "服务介绍", "action": {"type": "url", "value": "https://example.com/service"}},
            ],
        }],
    }

    with TestClient(app) as client:
        saved = client.put("/api/rich-menus", json=menu)
        assert saved.status_code == 200
        assert saved.json()["menu"] == menu
        assert saved.json()["published_menu"] is None

        headers = {"Content-Type": "text/xml; charset=utf-8"}
        unpublished = client.post(
            "/wechat/callback", content=wechat_event("CLICK", event_key="g4w_rich_hours"), headers=headers,
        )
        assert unpublished.status_code == 200 and unpublished.text == "success"

        published = client.post("/api/rich-menus/publish")
        assert published.status_code == 200
        assert published.json()["published_menu"] == menu
        assert published.json()["wechat_synced"] is False
        assert client.get("/api/rich-menus").json()["published_menu"] == menu
        assert app.state.rich_menus.wechat_payload(menu) == {
            "button": [{"name": "帮助", "sub_button": [
                {"type": "click", "name": "营业时间", "key": "g4w_rich_hours"},
                {"type": "view", "name": "服务介绍", "url": "https://example.com/service"},
            ]}],
        }

        reply = client.post(
            "/wechat/callback", content=wechat_event("CLICK", event_key="g4w_rich_hours"), headers=headers,
        )
        assert reply.status_code == 200
        response_xml = ET.fromstring(reply.content)
        assert response_xml.findtext("ToUserName") == "openid_demo_user"
        assert response_xml.findtext("FromUserName") == "gh_demo_account"
        assert response_xml.findtext("Content") == "每天 9:00-18:00。"

        # WeChat opens VIEW URLs itself; a delivered VIEW event only needs ACK.
        view = client.post(
            "/wechat/callback", content=wechat_event("VIEW", event_key="https://example.com/service"),
            headers=headers,
        )
        assert view.status_code == 200 and view.text == "success"
