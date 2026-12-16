import json

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def _app(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    return create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir),
        access_token="test-token",
    )


def test_export_requires_auth_and_returns_json_and_markdown_attachments(tmp_path):
    app = _app(tmp_path)
    inbox = app.state.service_inbox
    inbox.request_handoff(
        "openid-alice", "较早前文", "export-1", "2026-12-09T10:00:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "紧邻前文", "export-2", "2026-12-09T10:01:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "命中关键字", "export-3", "2026-12-09T10:02:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "紧邻后文", "export-4", "2026-12-09T10:03:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "较远后文", "export-5", "2026-12-09T10:04:00+08:00", "gh-test",
    )

    with TestClient(app) as client:
        params = {
            "q": "关键字",
            "contact": "openid-alice",
            "context_before": 2,
            "context_after": 2,
        }
        assert client.get("/api/conversation-search/export", params=params).status_code == 401

        headers = {"Authorization": "Bearer test-token"}
        json_response = client.get(
            "/api/conversation-search/export",
            params={**params, "format": "json"},
            headers=headers,
        )
        markdown_response = client.get(
            "/api/conversation-search/export",
            params={**params, "format": "markdown"},
            headers=headers,
        )

    assert json_response.status_code == markdown_response.status_code == 200
    assert json_response.headers["content-type"].startswith("application/json")
    assert 'attachment; filename="conversation-search.json"' in json_response.headers["content-disposition"]
    json_payload = json.loads(json_response.text)
    assert json_payload["message"] == ""
    result = json_payload["results"][0]
    assert result["follower_id"] == "openid-alice"
    assert result["text"] == "命中关键字"
    assert result["message_index"] == 2
    assert [message["text"] for message in result["before"]] == ["较早前文", "紧邻前文"]
    assert [message["text"] for message in result["after"]] == ["紧邻后文", "较远后文"]

    assert markdown_response.headers["content-type"].startswith("text/markdown")
    assert 'attachment; filename="conversation-search.md"' in markdown_response.headers["content-disposition"]
    assert "# 微信会话搜索结果" in markdown_response.text
    assert "命中关键字" in markdown_response.text
    assert "前文消息 1" in markdown_response.text and "较早前文" in markdown_response.text
    assert "后文消息 2" in markdown_response.text and "较远后文" in markdown_response.text


def test_export_applies_contact_date_and_limit_filters(tmp_path):
    app = _app(tmp_path)
    inbox = app.state.service_inbox
    inbox.request_handoff(
        "openid-alice", "needle too early", "filter-1", "2026-12-08T10:00:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "needle first", "filter-2", "2026-12-09T09:00:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "needle second", "filter-3", "2026-12-09T10:00:00+08:00", "gh-test",
    )
    inbox.append_customer_message(
        "openid-alice", "needle too late", "filter-4", "2026-12-10T10:00:00+08:00", "gh-test",
    )
    inbox.request_handoff(
        "openid-bob", "needle other contact", "filter-5", "2026-12-09T11:00:00+08:00", "gh-test",
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/conversation-search/export",
            params={
                "q": "needle",
                "format": "json",
                "contact": "OPENID-ALICE",
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
                "limit": 1,
            },
            headers={"Authorization": "Bearer test-token"},
        )

    assert response.status_code == 200
    payload = json.loads(response.text)
    assert payload["message"] == ""
    assert payload["contact"] == "OPENID-ALICE"
    assert payload["start_time"] == "2026-12-09"
    assert payload["end_time"] == "2026-12-09"
    results = payload["results"]
    assert len(results) == 1
    assert results[0]["text"] == "needle second"
    assert results[0]["created_at"] == "2026-12-09T02:00:00+00:00"


def test_empty_export_includes_chinese_message_in_both_formats(tmp_path):
    app = _app(tmp_path)

    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test-token"}
        markdown = client.get(
            "/api/conversation-search/export",
            params={"q": "missing", "format": "markdown"},
            headers=headers,
        )
        json_response = client.get(
            "/api/conversation-search/export",
            params={"q": "missing", "format": "json"},
            headers=headers,
        )

    message = "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。"
    assert markdown.status_code == json_response.status_code == 200
    assert message in markdown.text
    assert json.loads(json_response.text) == {
        "query": "missing",
        "contact": "",
        "conversation": "",
        "sender": "",
        "start_time": "",
        "end_time": "",
        "results": [],
        "message": message,
    }
