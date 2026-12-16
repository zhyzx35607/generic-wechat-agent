#!/usr/bin/env python3
"""在隔离的本地收件箱中验证计划跟进时间 API 与控制台入口。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-conversation-followup-smoke-") as temp_dir:
        state_dir = Path(temp_dir) / "state"
        config = Config(state_dir=state_dir)
        app = create_app(config=config, runtime=PersonalRuntime(state_dir))
        inbox = app.state.service_inbox
        now = datetime.now(timezone.utc).replace(microsecond=0)
        due_at = (now - timedelta(minutes=1)).isoformat()
        scheduled_at = (now + timedelta(days=1)).isoformat()
        due = inbox.request_handoff("openid-smoke-due", "已到期的合成跟进")
        scheduled = inbox.request_handoff("openid-smoke-scheduled", "未来的合成跟进")
        inbox.request_handoff("openid-smoke-unscheduled", "没有计划时间的合成会话")
        inbox.update_follow_up(due["id"], follow_up_due_at=due_at)
        inbox.update_follow_up(scheduled["id"], follow_up_due_at=scheduled_at)

        with TestClient(app) as client:
            due_rows = client.get("/api/service-inbox?follow_up_due=due")
            scheduled_rows = client.get("/api/service-inbox?follow_up_due=scheduled")
            assert due_rows.status_code == 200, f"到期筛选失败：{due_rows.text}"
            assert scheduled_rows.status_code == 200, f"未来筛选失败：{scheduled_rows.text}"
            assert [item["id"] for item in due_rows.json()["conversations"]] == [due["id"]]
            assert [item["id"] for item in scheduled_rows.json()["conversations"]] == [
                scheduled["id"],
            ]

            update_path = f"/api/service-inbox/{scheduled['id']}/follow-up"
            partial_update = client.patch(update_path, json={"note": "保留计划时间"})
            assert partial_update.status_code == 200, f"部分更新失败：{partial_update.text}"
            assert partial_update.json()["conversation"]["follow_up_due_at"] == scheduled_at

            naive_update = client.patch(
                update_path,
                json={"follow_up_due_at": "2026-12-17T09:30:00"},
            )
            assert naive_update.status_code == 422, "无时区计划时间应返回 HTTP 422。"

            clear_update = client.patch(update_path, json={"follow_up_due_at": None})
            assert clear_update.status_code == 200, f"清除计划时间失败：{clear_update.text}"
            assert clear_update.json()["conversation"]["follow_up_due_at"] is None
            remaining_due = client.get("/api/service-inbox?follow_up_due=due")
            remaining_scheduled = client.get("/api/service-inbox?follow_up_due=scheduled")
            assert [item["id"] for item in remaining_due.json()["conversations"]] == [due["id"]]
            assert remaining_scheduled.json()["conversations"] == []

            page = client.get("/")
            script = client.get("/assets/console.js")
            assert page.status_code == 200 and 'data-followup-due="due"' in page.text
            assert script.status_code == 200 and "follow_up_due: serviceFollowUpDue" in script.text
            assert 'followUpDueAt.type = "datetime-local"' in script.text
            assert "follow_up_due_at: followUpDueAt.value" in script.text

    print("会话计划跟进烟测通过：到期筛选、部分更新、时区校验、清除与控制台入口均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
