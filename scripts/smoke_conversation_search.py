#!/usr/bin/env python3
"""通过隔离的本地 HTTP 应用验证会话消息搜索及上下文回读。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "local-conversation-search-smoke-token"
SEARCH_TERM = "SEARCH-SMOKE-ALPHA-42"
SERVER = r"""
import os
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ["G4W_STATE_DIR"])
app = create_app(config=Config(state_dir=state_dir))
inbox = app.state.service_inbox

primary_id = "synthetic-search-primary"
primary = inbox.request_handoff(
    primary_id, "搜索会话的首条背景消息。", "search-primary-0",
    "2026-12-01T09:00:00+00:00", "gh-local-search",
)
inbox.append_customer_message(
    primary_id, "命中之前的上下文消息一。", "search-primary-1",
    "2026-12-01T09:01:00+00:00", "gh-local-search",
)
inbox.append_customer_message(
    primary_id, "请查询 SEARCH-SMOKE-ALPHA-42 的订单编号。", "search-primary-2",
    "2026-12-01T09:02:00+00:00", "gh-local-search",
)
inbox.append_customer_message(
    primary_id, "命中之后的上下文消息一。", "search-primary-3",
    "2026-12-01T09:03:00+00:00", "gh-local-search",
)
inbox.append_customer_message(
    primary_id, "再次提到 SEARCH-SMOKE-ALPHA-42 的后续记录。", "search-primary-4",
    "2026-12-01T09:04:00+00:00", "gh-local-search",
)
inbox.claim(primary["id"], "烟测客服")

secondary = inbox.request_handoff(
    "synthetic-search-secondary", "另一个联系人提到 SEARCH-SMOKE-ALPHA-42。",
    "search-secondary-0", "2026-12-01T09:05:00+00:00", "gh-local-search",
)

archived = inbox.request_handoff(
    "synthetic-search-archived", "已结束会话也记录 SEARCH-SMOKE-ALPHA-42。",
    "search-archived-0", "2026-12-01T08:59:00+00:00", "gh-local-search",
)
inbox.claim(archived["id"], "烟测客服")
inbox.finish(archived["id"])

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
            log_tail = (scratch / "server.log").read_text(encoding="utf-8", errors="replace")[-5000:]
            raise RuntimeError(f"隔离的本地应用未能启动：\n{log_tail}")
        try:
            status, health = request(base, "/health", authenticated=False)
            if status == 200 and health.get("status") == "ok":
                return
        except (OSError, TimeoutError, urllib.error.URLError):
            time.sleep(0.1)
    raise RuntimeError("隔离的本地应用启动超时。")


def stop_server(process: subprocess.Popen, log) -> None:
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
    scratch = Path(tempfile.mkdtemp(prefix="g4w-conversation-search-", dir=temp_root))
    state_dir = scratch / "state"
    state_dir.mkdir()
    port = reserve_port()
    base = f"http://127.0.0.1:{port}"
    process, log = start_server(state_dir, port, scratch)
    try:
        wait_for_server(process, base, scratch)
        state_path = state_dir / "service-inbox.json"
        original_state = state_path.read_bytes()
        stored_conversations = json.loads(original_state)["conversations"]
        stored_by_contact = {row["follower_id"]: row for row in stored_conversations}
        primary = stored_by_contact["synthetic-search-primary"]
        secondary = stored_by_contact["synthetic-search-secondary"]
        archived = stored_by_contact["synthetic-search-archived"]

        status, _ = request(
            base, request_path("/api/conversation-search", q=SEARCH_TERM),
            authenticated=False,
        )
        require_status(status, 401, "未认证搜索请求")

        status, limited = request(
            base,
            request_path("/api/conversation-search", q=SEARCH_TERM, limit=2),
        )
        require_status(status, 200, "关键词搜索")
        limited_results = limited["results"]
        assert len(limited_results) == 2, f"搜索 limit 应限制为两条：{limited_results}"
        assert [
            (row["conversation_id"], row["message_index"])
            for row in limited_results
        ] == [(secondary["id"], 0), (primary["id"], 4)], (
            f"搜索结果应按消息时间倒序且遵守 limit：{limited_results}"
        )
        assert [row["status"] for row in limited_results] == ["pending", "active"]

        filtered_path = request_path(
            "/api/conversation-search",
            q=SEARCH_TERM,
            contact="synthetic-search-primary",
            start_time="2026-12-01T09:02:00+00:00",
            end_time="2026-12-01T09:02:00+00:00",
            context_window=2,
            limit=1,
        )
        status, filtered = request(base, filtered_path)
        require_status(status, 200, "联系人、时间和上下文筛选")
        assert filtered["query"] == SEARCH_TERM
        assert filtered["contact"] == "synthetic-search-primary"
        assert filtered["start_time"] == "2026-12-01T09:02:00+00:00"
        assert filtered["end_time"] == "2026-12-01T09:02:00+00:00"
        assert len(filtered["results"]) == 1, f"联系人和时间筛选结果错误：{filtered}"
        match = filtered["results"][0]
        matched_message = primary["messages"][2]
        assert match["conversation_id"] == primary["id"]
        assert match["message_index"] == 2
        assert match["follower_id"] == primary["follower_id"]
        assert match["platform"] == primary["platform"]
        assert match["status"] == primary["status"]
        assert match["sender"] == primary["follower_id"]
        assert match["role"] == matched_message["role"]
        assert match["text"] == matched_message["text"]
        assert match["created_at"] == matched_message["created_at"]
        assert match["snippet"] == matched_message["text"]
        assert match["before"] == [
            {**primary["messages"][0], "message_index": 0},
            {**primary["messages"][1], "message_index": 1},
        ], f"命中前文应与原始存储一致：{match['before']}"
        assert match["after"] == [
            {**primary["messages"][3], "message_index": 3},
            {**primary["messages"][4], "message_index": 4},
        ], f"命中后文应与原始存储一致：{match['after']}"

        status, detail_response = request(
            base, f"/api/service-inbox/{primary['id']}",
        )
        require_status(status, 200, "命中会话详情回读")
        detail = detail_response["conversation"]
        assert detail["id"] == primary["id"]
        assert detail["status"] == primary["status"]
        assert detail["messages"] == primary["messages"], (
            "搜索命中会话的详情消息应与原始 store 完整一致。"
        )
        assert detail["messages"][match["message_index"]] == matched_message

        cli_environment = {
            key: os.environ[key]
            for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
            if key in os.environ
        }
        cli_environment.update({"G4W_STATE_DIR": str(state_dir), "TZ": "UTC"})
        cli = subprocess.run(
            [
                sys.executable, "-m", "G4W", "search",
                "--keyword", SEARCH_TERM,
                "--contact", "synthetic-search-primary",
                "--start-time", "2026-12-01T09:02:00+00:00",
                "--end-time", "2026-12-01T09:02:00+00:00",
                "--context-window", "2",
                "--limit", "1",
            ],
            cwd=ROOT,
            env=cli_environment,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert cli.returncode == 0, f"真实 CLI 搜索失败：{cli.stderr}"
        assert "命中之前的上下文消息一。" in cli.stdout
        assert "请查询 SEARCH-SMOKE-ALPHA-42 的订单编号。" in cli.stdout
        assert "命中之后的上下文消息一。" in cli.stdout
        assert "消息第 3 条" in cli.stdout

        markdown_path = scratch / "conversation-search-results.md"
        markdown_cli = subprocess.run(
            [
                sys.executable, "-m", "G4W", "search",
                "--keyword", SEARCH_TERM,
                "--context-window", "0",
                "--export", str(markdown_path),
            ],
            cwd=ROOT,
            env=cli_environment,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert markdown_cli.returncode == 0, (
            f"真实 CLI 跨会话搜索导出失败：{markdown_cli.stderr}\n{markdown_cli.stdout}"
        )
        assert f"搜索结果已导出到：{markdown_path}" in markdown_cli.stdout
        markdown = markdown_path.read_text(encoding="utf-8")
        assert markdown.startswith("# 微信会话搜索结果")
        assert markdown.count("## 命中 ") == 4, (
            f"跨会话导出应包含四条命中消息：{markdown}"
        )
        for conversation in (primary, secondary, archived):
            assert conversation["id"] in markdown, (
                f"跨会话 Markdown 缺少会话 ID：{conversation['id']}"
            )
        for message_text in (
            "请查询 SEARCH-SMOKE-ALPHA-42 的订单编号。",
            "再次提到 SEARCH-SMOKE-ALPHA-42 的后续记录。",
            "另一个联系人提到 SEARCH-SMOKE-ALPHA-42。",
            "已结束会话也记录 SEARCH-SMOKE-ALPHA-42。",
        ):
            assert message_text in markdown, f"Markdown 导出缺少命中内容：{message_text}"
        for sender in (
            "synthetic-search-primary",
            "synthetic-search-secondary",
            "synthetic-search-archived",
        ):
            assert f"- 发送者：{sender}" in markdown, f"Markdown 导出缺少发送者：{sender}"
        for timestamp in (
            "2026-12-01T09:02:00+00:00",
            "2026-12-01T09:04:00+00:00",
            "2026-12-01T09:05:00+00:00",
            "2026-12-01T08:59:00+00:00",
        ):
            assert f"- 时间：{timestamp}" in markdown, f"Markdown 导出缺少时间：{timestamp}"

        status, empty = request(
            base,
            request_path("/api/conversation-search", q="NO-SUCH-SEARCH-SMOKE-TERM"),
        )
        require_status(status, 200, "无命中搜索")
        assert empty["results"] == []
        assert "没有找到匹配消息" in empty.get("message", ""), (
            f"空结果应返回中文提示：{empty}"
        )
        status, search_script = request(base, "/assets/conversation-search.js")
        require_status(status, 200, "搜索页面脚本")
        assert "没有找到匹配消息。请检查联系人和时间范围，或尝试其他关键词。" in search_script, (
            "搜索页面应呈现清晰的中文空结果提示。"
        )

        no_match_export_path = scratch / "conversation-search-no-match.md"
        no_match_cli = subprocess.run(
            [
                sys.executable, "-m", "G4W", "search",
                "--keyword", "NO-SUCH-SEARCH-SMOKE-TERM",
                "--export", str(no_match_export_path),
            ],
            cwd=ROOT,
            env=cli_environment,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert no_match_cli.returncode == 0, (
            f"真实 CLI 无匹配搜索失败：{no_match_cli.stderr}\n{no_match_cli.stdout}"
        )
        assert (
            "没有找到匹配消息。请检查关键词、会话、发送者和时间范围；也可省略关键词，仅按筛选条件搜索。"
            in no_match_cli.stdout
        ), f"CLI 无结果时应给出中文提示：{no_match_cli.stdout}"
        assert not no_match_export_path.exists(), "CLI 无匹配时不应创建 Markdown 导出文件。"

        assert state_path.read_bytes() == original_state, (
            "搜索、命中详情回读和空结果检查不应修改 service-inbox.json。"
        )
        print(
            "会话搜索冒烟验证通过：API 与真实 CLI 搜索、跨会话 Markdown 导出、"
            "时间/联系人筛选、前后文、中文无结果提示及 store 字节只读均正常。"
        )
        return 0
    finally:
        stop_server(process, log)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
