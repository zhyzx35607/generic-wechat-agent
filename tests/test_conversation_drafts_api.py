from datetime import datetime, timezone

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


class FakeResponse:
    status_code = 200

    def __init__(self, result):
        self.result = result

    def json(self):
        return self.result


def test_operator_drafts_filter_clear_and_follow_reply_result(tmp_path, monkeypatch):
    config = Config(
        state_dir=tmp_path / "state",
        wechat_app_id="test-app-id",
        wechat_app_secret="test-app-secret",
    )
    app = create_app(config=config, runtime=PersonalRuntime(config.state_dir))
    now = datetime.now(timezone.utc).isoformat()
    first = app.state.service_inbox.request_handoff(
        "openid-first", "第一条咨询", "message-first", now, "gh-test-account",
    )
    second = app.state.service_inbox.request_handoff(
        "openid-second", "第二条咨询", "message-second", now, "gh-test-account",
    )
    operator = "客服甲"
    other_operator = "客服乙"
    sent_payloads = []

    monkeypatch.setattr(
        "G4W.wechat.official_account.requests.get",
        lambda *args, **kwargs: FakeResponse({"access_token": "test-token", "expires_in": 7200}),
    )

    def send_ok(*args, **kwargs):
        sent_payloads.append(kwargs["json"])
        return FakeResponse({"errcode": 0, "errmsg": "ok", "msgid": "wx-message-first"})

    monkeypatch.setattr("G4W.wechat.official_account.requests.post", send_ok)

    with TestClient(app) as client:
        for conversation, text in ((first, "😀第一会话草稿"), (second, "第二会话草稿")):
            saved = client.put(
                f"/api/service-inbox/{conversation['id']}/draft",
                params={"operator": operator},
                json={"text": text, "selection_start": 2, "selection_end": 3},
            )
            assert saved.status_code == 200
            assert saved.json()["draft"]["status"] == "unsent"
            if conversation["id"] == first["id"]:
                assert saved.json()["draft"]["selection_start"] == 2
                assert saved.json()["draft"]["selection_end"] == 3

        alternate = client.put(
            f"/api/service-inbox/{first['id']}/draft",
            params={"operator": other_operator},
            json={"text": "另一客服的草稿"},
        )
        assert alternate.status_code == 200
        assert client.get(
            f"/api/service-inbox/{first['id']}/draft", params={"operator": other_operator},
        ).json()["draft"]["text"] == "另一客服的草稿"
        assert client.get(
            f"/api/service-inbox/{first['id']}/draft", params={"operator": operator},
        ).json()["draft"]["text"] == "😀第一会话草稿"

        owned = client.get("/api/conversation-drafts", params={"operator": operator}).json()["drafts"]
        assert {draft["conversation_id"] for draft in owned} == {first["id"], second["id"]}
        assert {draft["conversation_name"] for draft in owned} == {"openid-first", "openid-second"}
        other_owned = client.get(
            "/api/conversation-drafts", params={"operator": other_operator},
        ).json()["drafts"]
        assert [draft["conversation_id"] for draft in other_owned] == [first["id"]]
        assert {
            item["id"] for item in client.get(
                "/api/service-inbox", params={"has_draft": "true", "operator": operator},
            ).json()["conversations"]
        } == {first["id"], second["id"]}
        assert [item["id"] for item in client.get(
            "/api/service-inbox", params={"has_draft": "true", "operator": other_operator},
        ).json()["conversations"]] == [first["id"]]

        assert client.delete(
            f"/api/service-inbox/{first['id']}/draft", params={"operator": other_operator},
        ).status_code == 204
        assert client.get(
            f"/api/service-inbox/{first['id']}/draft", params={"operator": operator},
        ).json()["draft"] is not None

        client.put(
            f"/api/service-inbox/{first['id']}/draft",
            params={"operator": other_operator},
            json={"text": "客服乙仍在编辑的草稿"},
        )

        claimed = client.post(f"/api/service-inbox/{first['id']}/claim", json={"operator": operator})
        assert claimed.status_code == 200
        sent = client.post(
            f"/api/service-inbox/{first['id']}/reply",
            json={"text": "可以，我来为您安排。", "operator": operator},
        )
        assert sent.status_code == 200 and sent.json()["sent"] is True
        assert sent_payloads[0]["touser"] == "openid-first"
        assert sent_payloads[0]["text"]["content"] == "可以，我来为您安排。"
        assert client.get(
            f"/api/service-inbox/{first['id']}/draft", params={"operator": operator},
        ).json()["draft"] is None
        assert client.get(
            f"/api/service-inbox/{second['id']}/draft", params={"operator": operator},
        ).json()["draft"]["text"] == "第二会话草稿"
        assert client.get(
            f"/api/service-inbox/{first['id']}/draft", params={"operator": other_operator},
        ).json()["draft"]["text"] == "客服乙仍在编辑的草稿"

        def send_failure(*args, **kwargs):
            return FakeResponse({"errcode": 40001, "errmsg": "invalid credential"})

        monkeypatch.setattr("G4W.wechat.official_account.requests.post", send_failure)
        assert client.post(
            f"/api/service-inbox/{second['id']}/claim", json={"operator": operator},
        ).status_code == 200
        failed = client.post(
            f"/api/service-inbox/{second['id']}/reply",
            json={"text": "尝试发送", "operator": operator},
        )
        assert failed.status_code == 502
        assert client.get(
            f"/api/service-inbox/{second['id']}/draft", params={"operator": operator},
        ).json()["draft"]["text"] == "第二会话草稿"
