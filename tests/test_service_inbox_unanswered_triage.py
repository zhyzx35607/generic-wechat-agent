from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


ACCESS_TOKEN = "service-inbox-triage-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {ACCESS_TOKEN}"}


def _create_app(tmp_path):
    config = Config(state_dir=tmp_path / "state")
    return create_app(
        config=config,
        runtime=PersonalRuntime(config.state_dir),
        access_token=ACCESS_TOKEN,
    )


def test_service_inbox_unanswered_triage_sort_filter_fields_and_detail(
    tmp_path, monkeypatch,
):
    now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr("generic_wechat_agent.service_inbox.store.datetime", FrozenDateTime)

    app = _create_app(tmp_path)
    inbox = app.state.service_inbox

    def timestamp_ago(hours):
        return (now - timedelta(hours=hours)).isoformat(timespec="seconds")

    overdue = inbox.request_handoff(
        "openid-overdue", "较早仍未回复的问题", "triage-overdue",
        timestamp_ago(8), "gh-test",
    )
    boundary = inbox.request_handoff(
        "openid-boundary", "刚好达到阈值的问题", "triage-boundary",
        timestamp_ago(2), "gh-test",
    )
    recent = inbox.request_handoff(
        "openid-recent", "尚未达到阈值的问题", "triage-recent",
        timestamp_ago(1), "gh-test",
    )
    replied = inbox.request_handoff(
        "openid-replied", "已经回复的问题", "triage-replied",
        timestamp_ago(12), "gh-test",
    )
    inbox.claim(replied["id"], "小李")
    inbox.record_sent_reply(
        replied["id"], "小李", "已处理。", "微信公众号客服",
        "triage-reply", timestamp_ago(10),
    )

    with TestClient(app) as client:
        defaults = client.get("/api/service-inbox", headers=AUTH_HEADERS)
        recent_sort = client.get(
            "/api/service-inbox", params={"sort_by": "activity"}, headers=AUTH_HEADERS,
        )
        unanswered_sort = client.get(
            "/api/service-inbox", params={"sort_by": "unanswered"}, headers=AUTH_HEADERS,
        )
        threshold = client.get(
            "/api/service-inbox",
            params={"sort_by": "unanswered", "unanswered_over_hours": 2},
            headers=AUTH_HEADERS,
        )
        detail = client.get(
            f"/api/service-inbox/{overdue['id']}", headers=AUTH_HEADERS,
        )

    assert all(response.status_code == 200 for response in (
        defaults, recent_sort, unanswered_sort, threshold, detail,
    ))
    default_rows = defaults.json()["conversations"]
    recent_rows = recent_sort.json()["conversations"]
    assert [row["id"] for row in default_rows] == [
        recent["id"], boundary["id"], overdue["id"], replied["id"],
    ]
    assert [row["id"] for row in recent_rows] == [row["id"] for row in default_rows]

    unanswered_rows = unanswered_sort.json()["conversations"]
    assert [row["id"] for row in unanswered_rows] == [
        overdue["id"], boundary["id"], recent["id"], replied["id"],
    ]
    overdue_row, boundary_row, recent_row, replied_row = unanswered_rows
    for row in (overdue_row, boundary_row, recent_row, replied_row):
        assert "unanswered_since" in row
        assert "unanswered_seconds" in row

    assert overdue_row["unanswered_since"] == timestamp_ago(8)
    assert overdue_row["unanswered_seconds"] == 8 * 60 * 60
    assert boundary_row["unanswered_since"] == timestamp_ago(2)
    assert boundary_row["unanswered_seconds"] == 2 * 60 * 60
    assert recent_row["unanswered_since"] == timestamp_ago(1)
    assert recent_row["unanswered_seconds"] == 60 * 60
    assert replied_row["unanswered_since"] is None
    assert replied_row["unanswered_seconds"] is None

    threshold_rows = threshold.json()["conversations"]
    assert [row["id"] for row in threshold_rows] == [overdue["id"], boundary["id"]]
    assert all(row["unanswered_seconds"] >= 2 * 60 * 60 for row in threshold_rows)

    original = detail.json()["conversation"]
    assert original["id"] == overdue["id"]
    assert original["messages"][0]["text"] == "较早仍未回复的问题"
