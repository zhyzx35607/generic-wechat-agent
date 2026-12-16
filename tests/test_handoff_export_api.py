from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


ACCESS_TOKEN = "handoff-export-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {ACCESS_TOKEN}"}


def _create_app(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    return create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir),
        access_token=ACCESS_TOKEN,
    )


def test_handoff_api_requires_authentication_and_returns_chinese_404(tmp_path):
    app = _create_app(tmp_path)

    with TestClient(app) as client:
        preview_unauthorized = client.post(
            "/api/service-inbox/missing/handoff/preview", json={},
        )
        export_unauthorized = client.post(
            "/api/service-inbox/missing/handoff/export",
            json={"digest": "0" * 64},
        )
        preview_missing = client.post(
            "/api/service-inbox/missing/handoff/preview",
            headers=AUTH_HEADERS,
            json={},
        )
        export_missing = client.post(
            "/api/service-inbox/missing/handoff/export",
            headers=AUTH_HEADERS,
            json={"digest": "0" * 64},
        )

    assert preview_unauthorized.status_code == 401
    assert export_unauthorized.status_code == 401
    assert preview_missing.status_code == 404
    assert "未找到" in preview_missing.json()["detail"]
    assert export_missing.status_code == 404
    assert "未找到" in export_missing.json()["detail"]


def test_handoff_preview_and_export_match_and_leave_conversations_unchanged(tmp_path):
    app = _create_app(tmp_path)
    inbox = app.state.service_inbox
    selected = inbox.request_handoff(
        "openid-selected-handoff",
        "请帮我查询订单 SELECTED-HANDOFF-MESSAGE，联系电话 13800138000",
        "selected-handoff-message",
        "2026-12-15T00:00:00Z",
        "gh-test",
    )
    unrelated = inbox.request_handoff(
        "openid-unrelated-handoff",
        "请帮我查询订单 UNRELATED-HANDOFF-MESSAGE",
        "unrelated-handoff-message",
        "2026-12-15T00:01:00Z",
        "gh-test",
    )
    original_state = inbox._store.read()
    preview_path = f"/api/service-inbox/{selected['id']}/handoff/preview"
    export_path = f"/api/service-inbox/{selected['id']}/handoff/export"

    with TestClient(app) as client:
        preview_response = client.post(
            preview_path, headers=AUTH_HEADERS, json={},
        )
        preview = preview_response.json()
        export_response = client.post(
            export_path,
            headers=AUTH_HEADERS,
            json={"digest": preview["digest"]},
        )

    assert preview_response.status_code == 200
    assert preview["conversation_id"] == selected["id"]
    assert preview["redacted"] is True
    assert "客户标识：已脱敏" in preview["markdown"]
    assert f"会话标识：{selected['id']}" in preview["markdown"]
    assert "内容：请帮我查询订单 SELECTED-HANDOFF-MESSAGE，联系电话 已脱敏" in preview["markdown"]
    assert "SELECTED-HANDOFF-MESSAGE" in preview["markdown"]
    assert "UNRELATED-HANDOFF-MESSAGE" not in preview["markdown"]
    assert unrelated["id"] not in preview["markdown"]
    assert "openid-selected-handoff" not in preview["markdown"]
    assert "13800138000" not in preview["markdown"]
    assert export_response.status_code == 200
    assert export_response.text == preview["markdown"]
    assert export_response.headers["content-type"].startswith("text/markdown")
    assert export_response.headers["content-disposition"].startswith("attachment;")
    assert "service-handoff.md" in export_response.headers["content-disposition"]
    assert selected["id"] not in export_response.headers["content-disposition"]
    assert "openid-selected-handoff" not in export_response.headers["content-disposition"]
    assert inbox._store.read() == original_state


def test_handoff_export_rejects_stale_digest(tmp_path):
    app = _create_app(tmp_path)
    conversation = app.state.service_inbox.request_handoff(
        "openid-stale-handoff",
        "用于摘要过期测试的会话内容",
        "stale-handoff-message",
        "2026-12-15T00:00:00Z",
        "gh-test",
    )
    path = f"/api/service-inbox/{conversation['id']}/handoff"

    with TestClient(app) as client:
        preview = client.post(
            f"{path}/preview", headers=AUTH_HEADERS, json={},
        ).json()
        app.state.service_inbox.append_customer_message(
            conversation["follower_id"],
            "摘要生成后新增的消息",
            "stale-handoff-new-message",
            "2026-12-15T00:01:00Z",
            "gh-test",
        )
        export_response = client.post(
            f"{path}/export",
            headers=AUTH_HEADERS,
            json={"digest": preview["digest"]},
        )

    assert export_response.status_code == 409
    assert "重新预览" in export_response.json()["detail"]
