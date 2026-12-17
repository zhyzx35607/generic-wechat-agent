from __future__ import annotations

import csv
import io

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


_CSV_HEADERS = [
    "会话ID",
    "微信用户标识",
    "所属平台",
    "会话状态",
    "创建时间",
    "最近活动时间",
    "消息数量",
    "消息记录",
]
_AUTH_HEADERS = {"Authorization": "Bearer test-token"}


def _conversation(identifier: str, status: str, created_at: str) -> dict:
    return {
        "id": identifier,
        "follower_id": f"openid-{identifier}",
        "platform": "gh_demo_account",
        "status": status,
        "created_at": created_at,
        "last_message_at": created_at,
        "updated_at": created_at,
        "messages": [{
            "role": "customer",
            "text": f"消息-{identifier}",
            "created_at": created_at,
        }],
    }


def _client_with_conversations(
    tmp_path,
    conversations: list[dict],
    *,
    access_token: str | None = None,
):
    config = Config(state_dir=tmp_path / "state")
    app = create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir, responder=lambda *_: "测试回复"),
        access_token=access_token,
    )
    app.state.service_inbox._store.write({
        "conversations": conversations,
        "message_ids": {},
    })
    return app


def _csv_rows(response) -> list[list[str]]:
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_service_inbox_csv_filters_inclusive_shanghai_date_bounds_and_status(tmp_path):
    conversations = [
        _conversation("before", "closed", "2026-03-31T15:59:59+00:00"),
        _conversation("start-edge", "pending", "2026-03-31T16:00:00+00:00"),
        _conversation("inside", "closed", "2026-04-01T06:00:00+00:00"),
        _conversation("end-edge", "closed", "2026-04-02T15:59:59+00:00"),
        _conversation("after", "closed", "2026-04-02T16:00:00+00:00"),
    ]
    app = _client_with_conversations(tmp_path, conversations)

    with TestClient(app) as client:
        date_filtered = client.get(
            "/api/service-inbox/export.csv",
            params={"start_date": "2026-04-01", "end_date": "2026-04-02"},
        )
        status_filtered = client.get(
            "/api/service-inbox/export.csv",
            params={
                "start_date": "2026-04-01",
                "end_date": "2026-04-02",
                "status": "closed",
            },
        )

    assert date_filtered.status_code == 200
    assert date_filtered.content.startswith(b"\xef\xbb\xbf")
    assert date_filtered.headers["content-type"].startswith("text/csv")
    date_rows = _csv_rows(date_filtered)
    assert date_rows[0] == _CSV_HEADERS
    assert {row[0] for row in date_rows[1:]} == {"start-edge", "inside", "end-edge"}

    status_rows = _csv_rows(status_filtered)
    assert status_filtered.status_code == 200
    assert {row[0] for row in status_rows[1:]} == {"inside", "end-edge"}
    assert all(row[3] == "已关闭" for row in status_rows[1:])
    end_edge_row = next(row for row in status_rows[1:] if row[0] == "end-edge")
    assert end_edge_row[6] == "1"
    assert "消息-end-edge" in end_edge_row[7]


def test_service_inbox_csv_returns_not_found_when_filters_match_no_conversations(tmp_path):
    app = _client_with_conversations(
        tmp_path,
        [_conversation("existing", "pending", "2026-04-01T06:00:00+00:00")],
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/service-inbox/export.csv",
            params={
                "start_date": "2026-04-02",
                "end_date": "2026-04-02",
                "status": "closed",
            },
        )

    assert response.status_code == 404
    assert isinstance(response.json().get("detail"), str)
    assert response.json()["detail"]


def test_service_inbox_markdown_requires_auth_and_exports_selected_messages(tmp_path):
    conversations = [
        {
            "id": "conversation-selected",
            "follower_id": "openid-selected",
            "messages": [
                {
                    "role": "customer",
                    "text": "范围外开始",
                    "created_at": "2026-04-01T15:59:59+00:00",
                },
                {
                    "role": "customer",
                    "text": "当天结束",
                    "created_at": "2026-04-02T15:59:59+00:00",
                },
                {
                    "role": "operator",
                    "operator": "小李",
                    "text": "处理中",
                    "created_at": "2026-04-02 10:00:00 Asia/Shanghai",
                },
                {
                    "role": "customer",
                    "text": "次日边界外",
                    "created_at": "2026-04-02T16:00:00+00:00",
                },
                {
                    "role": "customer",
                    "text": "当天开始",
                    "created_at": "2026-04-01T16:00:00+00:00",
                },
            ],
        },
        {
            "id": "conversation-other",
            "follower_id": "openid-other",
            "messages": [{
                "role": "customer",
                "text": "其他会话内容",
                "created_at": "2026-04-02T03:00:00+00:00",
            }],
        },
    ]
    app = _client_with_conversations(tmp_path, conversations, access_token="test-token")

    with TestClient(app) as client:
        path = "/api/service-inbox/conversation-selected/export.md"
        unauthorized = client.get(path, params={"start": "2026-04-02", "end": "2026-04-02"})
        response = client.get(
            path,
            params={"start": "2026-04-02", "end": "2026-04-02"},
            headers=_AUTH_HEADERS,
        )

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert (
        'attachment; filename="service-conversation-conversation-selected.md"'
        in response.headers["content-disposition"]
    )
    assert "# 客服会话记录" in response.text
    assert "会话 ID：`conversation-selected`" in response.text
    assert "微信用户：`openid-selected`" in response.text
    assert "范围外开始" not in response.text
    assert "次日边界外" not in response.text
    assert "其他会话内容" not in response.text
    assert "当天开始" in response.text
    assert "处理中" in response.text
    assert "当天结束" in response.text
    assert response.text.index("当天开始") < response.text.index("处理中") < response.text.index("当天结束")


def test_service_inbox_markdown_returns_empty_message_for_empty_range(tmp_path):
    app = _client_with_conversations(
        tmp_path,
        [_conversation("conversation-empty", "closed", "2026-04-01T15:59:59+00:00")],
        access_token="test-token",
    )

    with TestClient(app) as client:
        response = client.get(
            "/api/service-inbox/conversation-empty/export.md",
            params={"start": "2026-04-02", "end": "2026-04-02"},
            headers=_AUTH_HEADERS,
        )

    assert response.status_code == 200
    assert response.text == "所选会话在指定时间范围内没有消息。"


def test_service_inbox_markdown_rejects_reversed_dates_and_missing_conversation(tmp_path):
    app = _client_with_conversations(
        tmp_path,
        [_conversation("conversation-existing", "closed", "2026-04-02T00:00:00+00:00")],
        access_token="test-token",
    )

    with TestClient(app) as client:
        reversed_dates = client.get(
            "/api/service-inbox/conversation-existing/export.md",
            params={"start": "2026-04-03", "end": "2026-04-02"},
            headers=_AUTH_HEADERS,
        )
        missing = client.get(
            "/api/service-inbox/missing/export.md",
            headers=_AUTH_HEADERS,
        )

    assert reversed_dates.status_code == 422
    assert "开始时间不能晚于结束时间" in reversed_dates.json()["detail"]
    assert missing.status_code == 404
    assert "未找到" in missing.json()["detail"]
