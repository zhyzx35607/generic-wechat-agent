#!/usr/bin/env python3
"""通过隔离的本地收件箱数据验证会话 Markdown 导出 API。"""

from __future__ import annotations

import tempfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


ACCESS_TOKEN = "smoke-conversation-export-token"
PLATFORM = "gh-smoke-conversation-export"


def seed_conversations(store) -> tuple[str, str]:
    selected = store.request_handoff(
        "openid-smoke-export-selected",
        "范围外开始之前的合成消息",
        "smoke-export-before",
        "2024-04-29T23:59:59+08:00",
        PLATFORM,
    )
    store.append_customer_message(
        "openid-smoke-export-selected",
        "范围内较晚的合成消息",
        "smoke-export-middle",
        "2024-05-01T12:34:56+08:00",
        PLATFORM,
    )
    store.append_customer_message(
        "openid-smoke-export-selected",
        "范围首日边界消息",
        "smoke-export-start-boundary",
        "2024-04-30T00:00:00+08:00",
        PLATFORM,
    )
    store.append_customer_message(
        "openid-smoke-export-selected",
        "范围外结束之后的合成消息",
        "smoke-export-after",
        "2024-05-02T00:00:00+08:00",
        PLATFORM,
    )
    store.claim(selected["id"], "烟测客服")
    store.record_sent_reply(
        selected["id"],
        "烟测客服",
        "范围末日边界回复",
        PLATFORM,
        platform_message_id="smoke-export-end-boundary",
        sent_at="2024-05-01T23:59:59+08:00",
    )

    other = store.request_handoff(
        "openid-smoke-export-other",
        "其他会话的隔离干扰消息",
        "smoke-export-other",
        "2024-05-01T15:00:00+08:00",
        PLATFORM,
    )
    return selected["id"], other["id"]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-conversation-export-smoke-") as temp_dir:
        state_dir = Path(temp_dir) / "state"
        config = Config(state_dir=state_dir)
        runtime = PersonalRuntime(state_dir)
        app = create_app(config=config, access_token=ACCESS_TOKEN, runtime=runtime)

        with TestClient(app) as client:
            selected_id, other_id = seed_conversations(app.state.service_inbox)
            assert selected_id != other_id, "两条合成会话应有独立 ID。"

            export_path = f"/api/service-inbox/{selected_id}/export.md"
            unauthorized = client.get(
                export_path,
                params={"start": "2024-04-30", "end": "2024-05-01"},
            )
            assert unauthorized.status_code == 401, "未认证的导出请求应被拒绝。"

            response = client.get(
                export_path,
                params={"start": "2024-04-30", "end": "2024-05-01"},
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            )
            assert response.status_code == 200, f"导出请求失败：{response.status_code} {response.text}"
            disposition = response.headers.get("content-disposition", "").lower()
            assert "attachment" in disposition and ".md" in disposition, (
                f"导出响应应提供 Markdown 附件文件名：{disposition}"
            )

            markdown = response.text
            expected_messages = (
                "范围首日边界消息",
                "范围内较晚的合成消息",
                "范围末日边界回复",
            )
            positions = [markdown.find(message) for message in expected_messages]
            assert all(position >= 0 for position in positions), (
                f"导出缺少范围内消息：{positions}\n{markdown}"
            )
            assert positions == sorted(positions), f"导出消息顺序错误：{positions}\n{markdown}"
            assert "范围外开始之前的合成消息" not in markdown
            assert "范围外结束之后的合成消息" not in markdown
            assert "其他会话的隔离干扰消息" not in markdown
            assert "2024-04-30 00:00:00" in markdown, "导出应包含首日边界时间。"
            assert "2024-05-01 23:59:59" in markdown, "导出应包含末日边界时间。"
            assert "烟测客服" in markdown, "导出应保留客服发送者信息。"

            empty = client.get(
                export_path,
                params={"start": "2024-06-01", "end": "2024-06-02"},
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            )
            assert empty.status_code == 200, f"空范围请求失败：{empty.status_code} {empty.text}"
            assert "所选会话在指定时间范围内没有消息。" in empty.text

        print("会话 Markdown 导出冒烟验证通过：认证、日期筛选与边界、顺序、发送者、隔离及空范围提示均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
