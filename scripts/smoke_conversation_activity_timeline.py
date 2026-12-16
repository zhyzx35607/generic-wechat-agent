#!/usr/bin/env python3
"""用隔离的会话数据验证活动时间线 CLI 和 HTTP API。"""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from G4W.core.config import Config  # noqa: E402
from G4W.web.app import create_app  # noqa: E402
from generic_wechat_agent.service_inbox import ServiceInboxStore  # noqa: E402


ACCESS_TOKEN = "conversation-activity-smoke-token"
CONTACT = "wx-smoke-activity-customer"
OPERATOR = "烟测客服"
START_DATE = "2026-12-09"
END_DATE = "2026-12-10"
CUSTOMER_LABEL = f"客户（{CONTACT}）"
OPERATOR_LABEL = f"客服（{OPERATOR}）"


def seed_conversation(state_dir: Path) -> str:
    inbox = ServiceInboxStore(state_dir)
    conversation = inbox.request_handoff(
        CONTACT, "边界前消息。", "activity-before",
        "2026-12-08T15:59:00+00:00", "gh-smoke-activity",
    )
    inbox.append_customer_message(
        CONTACT, "起始日边界消息。", "activity-start-boundary",
        "2026-12-08T16:00:00+00:00", "gh-smoke-activity",
    )
    inbox.claim(conversation["id"], OPERATOR)
    inbox.record_sent_reply(
        conversation["id"], OPERATOR, "客服回复。", "gh-smoke-activity",
        "activity-operator", "2026-12-09T04:00:00+00:00",
    )
    inbox.append_customer_message(
        CONTACT, "结束日边界消息。", "activity-end-boundary",
        "2026-12-10T15:59:00+00:00", "gh-smoke-activity",
    )
    inbox.append_customer_message(
        CONTACT, "边界后消息。", "activity-after",
        "2026-12-10T16:00:00+00:00", "gh-smoke-activity",
    )
    return conversation["id"]


def run_cli(
    state_dir: Path,
    conversation_id: str,
    *arguments: str,
    start_date: str = START_DATE,
    end_date: str = END_DATE,
) -> subprocess.CompletedProcess[str]:
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PYTHONPATH")
        if key in os.environ
    }
    environment.update({"G4W_STATE_DIR": str(state_dir), "TZ": "UTC"})
    return subprocess.run(
        [
            sys.executable, "-m", "G4W", "activity",
            "--conversation", conversation_id,
            "--start-date", start_date,
            "--end-date", end_date,
            *arguments,
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def assert_summary(summary: dict, conversation_id: str) -> None:
    assert summary["conversation_id"] == conversation_id
    assert summary["start_date"] == START_DATE
    assert summary["end_date"] == END_DATE
    assert summary["total_messages"] == 3, f"日期筛选结果不符：{summary}"
    assert summary["days"] == [
        {
            "date": START_DATE,
            "message_count": 2,
            "senders": {CUSTOMER_LABEL: 1, OPERATOR_LABEL: 1},
        },
        {
            "date": END_DATE,
            "message_count": 1,
            "senders": {CUSTOMER_LABEL: 1},
        },
    ], f"逐日统计或发送者分布不符：{summary}"
    assert summary["sender_totals"] == {CUSTOMER_LABEL: 2, OPERATOR_LABEL: 1}
    assert summary["message"] == ""


def assert_empty_summary(summary: dict, conversation_id: str) -> None:
    assert summary["conversation_id"] == conversation_id
    assert summary["start_date"] == "2026-12-12"
    assert summary["end_date"] == "2026-12-13"
    assert summary["total_messages"] == 0
    assert summary["days"] == [
        {"date": "2026-12-12", "message_count": 0, "senders": {}},
        {"date": "2026-12-13", "message_count": 0, "senders": {}},
    ]
    assert summary["sender_totals"] == {}
    assert summary["message"] == "该会话在指定日期范围内没有消息。"


def read_csv(content: str) -> list[dict[str, str]]:
    rows = list(csv.DictReader(io.StringIO(content.removeprefix("\ufeff"))))
    assert rows, f"CSV 应包含逐日发送者统计：{content!r}"
    assert list(rows[0]) == ["日期", "消息数", "发送者", "发送者消息数", "提示"], (
        f"CSV 表头不符：{list(rows[0])}"
    )
    return rows


def assert_csv(rows: list[dict[str, str]]) -> None:
    actual = [
        (
            row["日期"],
            int(row["消息数"]),
            row["发送者"],
            int(row["发送者消息数"]),
            row["提示"],
        )
        for row in rows
    ]
    assert actual == [
        (START_DATE, 2, CUSTOMER_LABEL, 1, ""),
        (START_DATE, 2, OPERATOR_LABEL, 1, ""),
        (END_DATE, 1, CUSTOMER_LABEL, 1, ""),
    ], f"CSV 逐日发送者明细不符：{actual}"


def assert_empty_csv(rows: list[dict[str, str]]) -> None:
    actual = [
        (
            row["日期"],
            int(row["消息数"]),
            row["发送者"],
            int(row["发送者消息数"]),
            row["提示"],
        )
        for row in rows
    ]
    assert actual == [
        ("2026-12-12", 0, "", 0, "所选日期范围内没有消息。"),
        ("2026-12-13", 0, "", 0, "所选日期范围内没有消息。"),
    ], f"CSV 无消息日期逐日行不符：{actual}"


def request_api(
    base_url: str,
    path: str,
    params: dict[str, str],
    headers: dict[str, str],
) -> tuple[int, str]:
    request = Request(
        f"{base_url}{path}?{urlencode(params)}", headers=headers,
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, response.read().decode("utf-8-sig")
    except HTTPError as response:
        return response.code, response.read().decode("utf-8-sig")


def run_http_smoke(app, conversation_id: str, headers: dict[str, str]) -> None:
    import uvicorn

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"),
    )
    thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [listener]},
        name="conversation-activity-smoke-api",
        daemon=True,
    )
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while thread.is_alive() and not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started, "本地 HTTP API 服务未能在 10 秒内启动。"

        params = {
            "conversation_id": conversation_id,
            "start_date": START_DATE,
            "end_date": END_DATE,
        }
        status, body = request_api(
            base_url, "/api/conversation-activity", params, headers,
        )
        assert status == 200, body
        assert_summary(json.loads(body), conversation_id)

        status, body = request_api(
            base_url, "/api/conversation-activity/export.csv", params, headers,
        )
        assert status == 200, body
        assert_csv(read_csv(body))

        unknown_params = {
            **params,
            "conversation_id": "conversation-does-not-exist",
        }
        status, body = request_api(
            base_url, "/api/conversation-activity", unknown_params, headers,
        )
        assert status == 404, body
        assert "未找到咨询：conversation-does-not-exist" in body

        status, body = request_api(
            base_url,
            "/api/conversation-activity/export.csv",
            unknown_params,
            headers,
        )
        assert status == 404, body

        empty_params = {
            **params,
            "start_date": "2026-12-12",
            "end_date": "2026-12-13",
        }
        status, body = request_api(
            base_url, "/api/conversation-activity", empty_params, headers,
        )
        assert status == 200, body
        assert_empty_summary(json.loads(body), conversation_id)

        status, body = request_api(
            base_url,
            "/api/conversation-activity/export.csv",
            empty_params,
            headers,
        )
        assert status == 200, body
        assert_empty_csv(read_csv(body))
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive(), "本地 HTTP API 服务未能正常关闭。"


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-activity-smoke-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        conversation_id = seed_conversation(state_dir)

        csv_path = scratch / "activity.csv"
        cli = run_cli(state_dir, conversation_id, "--export-csv", str(csv_path))
        assert cli.returncode == 0, f"CLI 活动时间线失败：\n{cli.stderr}\n{cli.stdout}"
        assert START_DATE in cli.stdout and END_DATE in cli.stdout, (
            f"CLI 未输出逐日统计：{cli.stdout}"
        )
        assert CUSTOMER_LABEL in cli.stdout and OPERATOR_LABEL in cli.stdout, (
            f"CLI 未输出发送者分布：{cli.stdout}"
        )
        assert csv_path.is_file(), "CLI 未创建 CSV 文件。"
        assert_csv(read_csv(csv_path.read_text(encoding="utf-8")))

        headers = {"Authorization": f"Bearer {ACCESS_TOKEN}"}
        app = create_app(
            config=Config(state_dir=state_dir), access_token=ACCESS_TOKEN,
        )
        run_http_smoke(app, conversation_id, headers)

        zero_range_csv = scratch / "activity-empty.csv"
        no_match = run_cli(
            state_dir,
            conversation_id,
            "--export-csv",
            str(zero_range_csv),
            start_date="2026-12-12",
            end_date="2026-12-13",
        )
        assert no_match.returncode == 0, (
            f"无匹配查询失败：\n{no_match.stderr}\n{no_match.stdout}"
        )
        assert "所选会话和日期范围内没有消息。" in no_match.stdout, (
            f"CLI 未显示无匹配提示：{no_match.stdout}"
        )
        assert "2026-12-12：共 0 条消息" in no_match.stdout
        assert "2026-12-13：共 0 条消息" in no_match.stdout
        assert_empty_csv(read_csv(zero_range_csv.read_text(encoding="utf-8")))

        unknown_conversation = run_cli(
            state_dir,
            "conversation-does-not-exist",
            start_date="2026-12-12",
            end_date="2026-12-13",
        )
        assert unknown_conversation.returncode != 0, (
            "CLI 对未知会话应返回错误，但命令成功："
            f"\n{unknown_conversation.stdout}"
        )
        assert "未找到会话：conversation-does-not-exist" in unknown_conversation.stderr, (
            f"CLI 未说明未知会话：{unknown_conversation.stderr}"
        )

        print(
            "会话活动时间线冒烟验证通过：临时 store、上海时区日期筛选、"
            "逐日与发送者统计、CLI/API CSV 及无匹配提示均正常。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
