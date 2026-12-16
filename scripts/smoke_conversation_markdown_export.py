#!/usr/bin/env python3
"""通过隔离的本地 HTTP 服务验证筛选会话消息 Markdown 导出。"""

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
ACCESS_TOKEN = "local-conversation-export-smoke-token"
PLATFORM = "gh-smoke-conversation-export"
SERVER = r"""
import os
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ["G4W_STATE_DIR"])
app = create_app(config=Config(state_dir=state_dir))
inbox = app.state.service_inbox
selected = inbox.request_handoff(
    "openid-smoke-export-selected", "范围外开始之前的合成消息。",
    "smoke-export-before", "2024-04-29T23:59:59+08:00", "gh-smoke-conversation-export",
)
inbox.append_customer_message(
    "openid-smoke-export-selected", "范围内较晚的合成消息。",
    "smoke-export-middle", "2024-05-01T12:34:56+08:00", "gh-smoke-conversation-export",
)
inbox.append_customer_message(
    "openid-smoke-export-selected", "范围首日边界消息。",
    "smoke-export-start-boundary", "2024-04-30T00:00:00+08:00", "gh-smoke-conversation-export",
)
inbox.append_customer_message(
    "openid-smoke-export-selected", "范围外结束之后的合成消息。",
    "smoke-export-after", "2024-05-02T00:00:00+08:00", "gh-smoke-conversation-export",
)
inbox.claim(selected["id"], "烟测客服")
inbox.record_sent_reply(
    selected["id"], "烟测客服", "范围末日边界回复", "gh-smoke-conversation-export",
    platform_message_id="smoke-export-end-boundary",
    sent_at="2024-05-01T23:59:59+08:00",
)
inbox.request_handoff(
    "openid-smoke-export-other", "其他会话的隔离干扰消息。",
    "smoke-export-other", "2024-05-01T15:00:00+08:00", "gh-smoke-conversation-export",
)

uvicorn.run(
    app, host="127.0.0.1", port=int(os.environ["G4W_SMOKE_PORT"]), log_level="critical",
)
"""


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


def stop_server(process: subprocess.Popen, log) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log.close()


def request(base: str, path: str, *, authenticated: bool = True):
    headers = {}
    if authenticated:
        headers["Authorization"] = f"Bearer {ACCESS_TOKEN}"
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.headers, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8", errors="replace")


def request_path(path: str, **params) -> str:
    return f"{path}?{urllib.parse.urlencode(params)}"


def wait_for_server(process: subprocess.Popen, base: str, scratch: Path) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log_tail = (scratch / "server.log").read_text(
                encoding="utf-8", errors="replace",
            )[-5000:]
            raise RuntimeError(f"隔离的本地应用未能启动：\n{log_tail}")
        try:
            status, _, health = request(base, "/health", authenticated=False)
            if status == 200 and json.loads(health).get("status") == "ok":
                return
        except (OSError, TimeoutError, urllib.error.URLError, json.JSONDecodeError):
            time.sleep(0.1)
    raise RuntimeError("隔离的本地应用启动超时。")


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-export-smoke-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        port = reserve_port()
        base = f"http://127.0.0.1:{port}"
        process, log = start_server(state_dir, port, scratch)
        try:
            wait_for_server(process, base, scratch)
            status, _, _ = request(
                base,
                request_path("/api/conversation-search/export", format="markdown"),
                authenticated=False,
            )
            assert status == 401, f"未认证的导出请求应返回 HTTP 401，实际为 {status}。"

            state = json.loads((state_dir / "service-inbox.json").read_text(encoding="utf-8"))
            selected_id = next(
                row["id"] for row in state["conversations"]
                if row["follower_id"] == "openid-smoke-export-selected"
            )

            filters = {
                "conversation": selected_id,
                "sender": "openid-smoke-export-selected",
                "start_time": "2024-04-30",
                "end_time": "2024-05-01",
                "context_window": 0,
            }
            status, _, search_body = request(
                base, request_path("/api/conversation-search", **filters),
            )
            assert status == 200, f"筛选查询失败：HTTP {status} {search_body}"
            search_results = json.loads(search_body)["results"]
            assert [result["text"] for result in search_results] == [
                "范围内较晚的合成消息。",
                "范围首日边界消息。",
            ], f"会话、发送者和日期组合筛选结果错误：{search_results}"
            expected_times = [result["created_at"] for result in search_results]

            status, headers, response_body = request(
                base,
                request_path("/api/conversation-search/export", **filters, format="markdown"),
            )
            assert status == 200, f"筛选 Markdown 导出失败：HTTP {status} {response_body}"
            assert headers.get_content_type() == "text/markdown"
            exported_file = scratch / "筛选会话消息.md"
            exported_file.write_text(response_body, encoding="utf-8")
            markdown = exported_file.read_text(encoding="utf-8")
            assert [
                result["text"] in markdown for result in search_results
            ] == [True, True], "导出文件应包含筛选查询的全部命中消息。"
            assert "发送者：openid-smoke-export-selected" in markdown
            assert all(timestamp in markdown for timestamp in expected_times)
            assert "范围外开始之前的合成消息" not in markdown
            assert "范围外结束之后的合成消息" not in markdown
            assert "范围末日边界回复" not in markdown
            assert "其他会话的隔离干扰消息" not in markdown

            empty_filters = {
                **filters,
                "start_time": "2024-06-01",
                "end_time": "2024-06-02",
            }
            status, _, empty_body = request(
                base,
                request_path("/api/conversation-search/export", **empty_filters, format="markdown"),
            )
            assert status == 200
            assert "没有找到匹配消息。" in empty_body, f"无匹配导出应给出提示：{empty_body}"
        finally:
            stop_server(process, log)

    print("会话 Markdown 导出 HTTP 冒烟验证通过：真实服务、组合筛选、文件内容、时间与发送者、隔离及空结果提示均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
