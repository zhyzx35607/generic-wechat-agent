#!/usr/bin/env python3
"""通过隔离的本地 HTTP 应用验证会话消息的组合筛选。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "local-conversation-message-search-smoke-token"
SENDER = "wx-smoke-message-search-customer"
SERVER = r"""
import os
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ["G4W_STATE_DIR"])
app = create_app(config=Config(state_dir=state_dir))
inbox = app.state.service_inbox

primary = inbox.request_handoff(
    "wx-smoke-message-search-customer", "日期范围外的前置消息。",
    "message-search-before", "2026-12-08T15:59:00+00:00", "gh-smoke-message-search",
)
inbox.append_customer_message(
    "wx-smoke-message-search-customer", "筛选命中消息一。",
    "message-search-match-1", "2026-12-09T09:10:00+00:00", "gh-smoke-message-search",
)
inbox.append_customer_message(
    "wx-smoke-message-search-customer", "筛选命中消息二。",
    "message-search-match-2", "2026-12-09T09:40:00+00:00", "gh-smoke-message-search",
)
inbox.claim(primary["id"], "烟测客服")
inbox.record_sent_reply(
    primary["id"], "烟测客服", "不同发送者的客服消息。", "gh-smoke-message-search",
    "message-search-operator", "2026-12-09T09:25:00+00:00",
)
inbox.append_customer_message(
    "wx-smoke-message-search-customer", "日期范围外的后续消息。",
    "message-search-after", "2026-12-10T00:05:00+00:00", "gh-smoke-message-search",
)

inbox.request_handoff(
    "wx-smoke-message-search-other", "其他会话中的同日消息。",
    "message-search-other", "2026-12-09T09:20:00+00:00", "gh-smoke-message-search",
)

uvicorn.run(
    app, host="127.0.0.1", port=int(os.environ["G4W_SMOKE_PORT"]), log_level="critical",
)
"""


def request(base: str, path: str, *, authenticated: bool = True):
    headers = {}
    if authenticated:
        headers["Authorization"] = f"Bearer {ACCESS_TOKEN}"
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status = response.status
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read().decode("utf-8", errors="replace")

    try:
        result = json.loads(body)
    except json.JSONDecodeError:
        result = body
    return status, result


def request_path(path: str, **params) -> str:
    return f"{path}?{urllib.parse.urlencode(params)}"


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_server(state_dir: Path, port: int, scratch: Path):
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
        if key in os.environ
    }
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": ACCESS_TOKEN,
        "G4W_WEBHOOK_TOKEN": "",
        "G4W_SMOKE_PORT": str(port),
        "TZ": "UTC",
    })
    log = (scratch / "server.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-c", SERVER],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, log


def wait_for_server(process: subprocess.Popen, base: str, scratch: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log_tail = (scratch / "server.log").read_text(
                encoding="utf-8", errors="replace",
            )[-5000:]
            raise RuntimeError(f"隔离的本地应用未能启动：\n{log_tail}")
        try:
            status, health = request(base, "/health", authenticated=False)
            if status == 200 and health.get("status") == "ok":
                return
        except (OSError, TimeoutError, urllib.error.URLError):
            time.sleep(0.1)
    raise RuntimeError("隔离的本地应用启动超时。")


def stop_server(process: subprocess.Popen, log) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log.close()


def require_status(status: int, expected: int, action: str) -> None:
    assert status == expected, f"{action}应返回 HTTP {expected}，实际为 {status}。"


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-message-search-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        port = reserve_port()
        base = f"http://127.0.0.1:{port}"
        process, log = start_server(state_dir, port, scratch)
        try:
            wait_for_server(process, base, scratch)
            state_path = state_dir / "service-inbox.json"
            original_state = state_path.read_bytes()
            stored = json.loads(original_state)["conversations"]
            primary = next(
                row for row in stored if row["follower_id"] == SENDER
            )
            conversation_id = primary["id"]
            base_filters = {
                "conversation": conversation_id,
                "sender": SENDER,
                "start_time": "2026-12-09",
                "end_time": "2026-12-09",
            }

            status, filtered = request(
                base,
                request_path("/api/conversation-search", **base_filters),
            )
            require_status(status, 200, "会话、发送者和日期组合筛选")
            assert filtered["query"] == "", f"省略 q 时 query 应为空：{filtered}"
            assert filtered["conversation"] == conversation_id
            assert filtered["sender"] == SENDER
            assert filtered["start_time"] == "2026-12-09"
            assert filtered["end_time"] == "2026-12-09"
            results = filtered["results"]
            assert [row["text"] for row in results] == [
                "筛选命中消息二。", "筛选命中消息一。",
            ], f"组合筛选应只返回目标会话中日期范围内的两条客户消息：{results}"
            assert all(row["conversation_id"] == conversation_id for row in results)
            assert all(row["sender"] == SENDER and row["role"] == "customer" for row in results)

            exact_filters = {
                **base_filters,
                "start_time": "2026-12-09T09:10:00+00:00",
                "end_time": "2026-12-09T09:10:00+00:00",
            }
            status, unique = request(
                base,
                request_path("/api/conversation-search", **exact_filters),
            )
            require_status(status, 200, "精确时间唯一命中")
            assert len(unique["results"]) == 1, f"精确时间应唯一命中：{unique}"
            match = unique["results"][0]
            assert match["text"] == "筛选命中消息一。"
            assert match["conversation_id"] == conversation_id
            assert match["sender"] == SENDER
            assert match["created_at"] == "2026-12-09T09:10:00+00:00"

            status, empty = request(
                base,
                request_path(
                    "/api/conversation-search",
                    **base_filters,
                    q="本地烟测中不存在的消息内容",
                ),
            )
            require_status(status, 200, "无匹配搜索")
            assert empty["results"] == [], f"不存在的消息不应命中：{empty}"
            assert "没有找到匹配消息" in empty.get("message", ""), (
                f"无结果时应返回中文提示：{empty}"
            )
            assert state_path.read_bytes() == original_state, (
                "消息搜索筛选不应修改临时 service-inbox 存储。"
            )

            print(
                "会话消息搜索 HTTP 冒烟验证通过：真实临时 store、会话/发送者/日期组合、"
                "q 省略、多条及唯一命中和中文无结果提示均正常。"
            )
            return 0
        finally:
            stop_server(process, log)


if __name__ == "__main__":
    raise SystemExit(main())
