#!/usr/bin/env python3
"""通过隔离的服务收件箱验证会话 CSV 导出 API。"""

from __future__ import annotations

import csv
import io
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from G4W.channels.runtime import PersonalRuntime
from G4W.core.config import Config
from G4W.web.app import create_app


ACCESS_TOKEN = "smoke-conversation-export-token"
PLATFORM = "gh-smoke-conversation-export"
EXPORT_PATH = "/api/service-inbox/export.csv"


def seed_conversations(store) -> dict[str, str]:
    fixtures = (
        ("active_start", "2024-04-30T00:00:00+08:00", "active", "范围首日边界会话"),
        ("active_end", "2024-05-01T23:59:59+08:00", "active", "范围末日边界会话"),
        ("pending_inside", "2024-05-01T12:00:00+08:00", "pending", "日期范围内待处理会话"),
        ("closed_inside", "2024-04-30T12:00:00+08:00", "closed", "日期范围内已关闭会话"),
        ("active_before", "2024-04-29T23:59:59+08:00", "active", "范围开始之前会话"),
        ("active_after", "2024-05-02T00:00:00+08:00", "active", "范围结束之后会话"),
    )
    conversation_ids = {}
    for key, created_at, status, text in fixtures:
        conversation = store.request_handoff(
            f"openid-smoke-export-{key}",
            text,
            f"smoke-export-{key}",
            created_at,
            PLATFORM,
        )
        if status in {"active", "closed"}:
            store.claim(conversation["id"], "烟测客服")
        if status == "closed":
            store.finish(conversation["id"])
        conversation_ids[key] = conversation["id"]
    return conversation_ids


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-conversation-export-smoke-") as temp_dir:
        state_dir = Path(temp_dir) / "state"
        config = Config(state_dir=state_dir)
        runtime = PersonalRuntime(state_dir)
        app = create_app(config=config, access_token=ACCESS_TOKEN, runtime=runtime)

        with TestClient(app) as client:
            conversation_ids = seed_conversations(app.state.service_inbox)
            before_export = app.state.service_inbox._store.read()

            unauthorized = client.get(
                EXPORT_PATH,
                params={
                    "start_date": "2024-04-30",
                    "end_date": "2024-05-01",
                    "status": "active",
                },
            )
            assert unauthorized.status_code == 401, "未认证的导出请求应被拒绝。"

            params = {
                "start_date": "2024-04-30",
                "end_date": "2024-05-01",
                "status": "active",
            }
            response = client.get(
                EXPORT_PATH,
                params=params,
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            )
            assert response.status_code == 200, (
                f"导出请求失败：{response.status_code} {response.text}"
            )
            disposition = response.headers.get("content-disposition", "").lower()
            assert "attachment" in disposition and ".csv" in disposition, (
                f"导出响应应提供 CSV 附件文件名：{disposition}"
            )
            assert response.content.startswith(b"\xef\xbb\xbf"), "CSV 文件应带 UTF-8 BOM。"

            csv_path = Path(temp_dir) / "service-inbox.csv"
            csv_path.write_bytes(response.content)
            csv_text = csv_path.read_text(encoding="utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(csv_text, newline="")))
            assert rows, "CSV 应包含筛选命中的会话。"
            expected_headers = [
                "会话ID", "微信用户标识", "所属平台", "会话状态", "创建时间",
                "最近活动时间", "消息数量", "消息记录",
            ]
            assert list(rows[0]) == expected_headers, f"CSV 表头不符：{list(rows[0])}"
            exported_ids = {row["会话ID"] for row in rows}
            expected_ids = {conversation_ids["active_start"], conversation_ids["active_end"]}
            assert exported_ids == expected_ids, f"日期与状态筛选结果错误：{exported_ids}"
            assert all(row["会话状态"] == "处理中" for row in rows)
            exported_text = "\n".join(row["消息记录"] for row in rows)
            assert "范围首日边界会话" in exported_text
            assert "范围末日边界会话" in exported_text
            for excluded_text in (
                "日期范围内待处理会话",
                "日期范围内已关闭会话",
                "范围开始之前会话",
                "范围结束之后会话",
            ):
                assert excluded_text not in csv_text, f"CSV 意外包含了筛选外会话：{excluded_text}"

            listing = client.get(
                "/api/service-inbox",
                params=params,
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            )
            assert listing.status_code == 200, (
                f"收件箱筛选请求失败：{listing.status_code} {listing.text}"
            )
            listed_ids = {item["id"] for item in listing.json()["conversations"]}
            assert listed_ids == expected_ids, f"列表与 CSV 筛选结果不一致：{listed_ids}"

            empty = client.get(
                EXPORT_PATH,
                params={
                    "start_date": "2024-06-01",
                    "end_date": "2024-06-02",
                    "status": "active",
                },
                headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            )
            assert empty.status_code == 404, f"无匹配会话应返回 404：{empty.status_code}"
            assert "没有符合筛选条件的会话" in empty.json().get("detail", ""), (
                f"无匹配响应应包含清晰提示：{empty.text}"
            )

            assert app.state.service_inbox._store.read() == before_export, (
                "CSV 导出和筛选请求不应修改服务会话内容或状态。"
            )

        print("会话 CSV 导出冒烟验证通过：认证、日期与状态筛选、中文编码、附件、空结果提示及存储只读均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
