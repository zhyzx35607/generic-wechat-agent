#!/usr/bin/env python3
"""通过隔离的本地收件箱数据验证未回复会话分诊 API 与控制台入口。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "smoke-unanswered-triage-token"
PLATFORM = "gh-smoke-unanswered-triage"
AUTH_HEADERS = {"Authorization": f"Bearer {ACCESS_TOKEN}"}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(
    base_url: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    req = urllib.request.Request(base_url + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} 返回 HTTP {error.code}: {detail}") from error


def json_request(base_url: str, path: str, *, headers: dict[str, str]) -> dict:
    status, body = request(base_url, path, headers=headers)
    try:
        result = json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"GET {path} 未返回 JSON：{body.decode(errors='replace')}") from error
    if status != 200:
        raise RuntimeError(f"GET {path} 返回 HTTP {status}：{result}")
    return result


def seed_conversations(state_dir: Path) -> dict[str, dict]:
    sys.path.insert(0, str(ROOT))
    from generic_wechat_agent.service_inbox.store import ServiceInboxStore

    store = ServiceInboxStore(state_dir)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    def timestamp_ago(hours: int) -> str:
        return (now - timedelta(hours=hours)).isoformat(timespec="seconds")

    oldest = store.request_handoff(
        "openid-triage-oldest",
        "等待最久的合成问题",
        "triage-oldest",
        timestamp_ago(8),
        PLATFORM,
    )
    boundary = store.request_handoff(
        "openid-triage-boundary",
        "刚好达到阈值的合成问题",
        "triage-boundary",
        timestamp_ago(2),
        PLATFORM,
    )
    recent = store.request_handoff(
        "openid-triage-recent",
        "尚未达到阈值的合成问题",
        "triage-recent",
        timestamp_ago(1),
        PLATFORM,
    )
    replied = store.request_handoff(
        "openid-triage-replied",
        "已经回复的合成问题",
        "triage-replied",
        timestamp_ago(12),
        PLATFORM,
    )
    store.claim(replied["id"], "烟测客服")
    store.record_sent_reply(
        replied["id"],
        "烟测客服",
        "已处理。",
        PLATFORM,
        platform_message_id="triage-reply",
        sent_at=timestamp_ago(10),
    )
    closed = store.request_handoff(
        "openid-triage-closed",
        "已经结束的合成问题",
        "triage-closed",
        timestamp_ago(14),
        PLATFORM,
    )
    store.finish(closed["id"])
    return {
        "oldest": oldest,
        "boundary": boundary,
        "recent": recent,
        "replied": replied,
        "closed": closed,
    }


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def start_server(state_dir: Path, log_path: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("G4W_")
    }
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": ACCESS_TOKEN,
    })
    with log_path.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "G4W",
                "web",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(
                    "G4W 进程提前退出，启动日志：\n"
                    + log_path.read_text(encoding="utf-8", errors="replace")
                )
            try:
                status, _ = request(base_url, "/health")
                if status == 200:
                    return process, base_url
            except (OSError, urllib.error.URLError):
                time.sleep(0.2)
    except Exception:
        stop_server(process)
        raise
    stop_server(process)
    raise RuntimeError(
        "等待 G4W 启动超时，启动日志：\n"
        + log_path.read_text(encoding="utf-8", errors="replace")
    )


def verify_console_assets(base_url: str) -> None:
    page_status, page = request(base_url, "/")
    script_status, script = request(base_url, "/assets/console.js")
    stylesheet_status, stylesheet = request(base_url, "/assets/console.css")
    page_text = page.decode("utf-8")
    script_text = script.decode("utf-8")
    stylesheet_text = stylesheet.decode("utf-8")
    assert page_status == 200, f"控制台首页加载失败：{page_status}"
    assert script_status == 200, f"控制台脚本加载失败：{script_status}"
    assert stylesheet_status == 200, f"控制台样式加载失败：{stylesheet_status}"

    assert 'id="service-inbox-sort"' in page_text, "首页缺少未回复排序控件。"
    assert 'id="service-inbox-unanswered-hours"' in page_text, "首页缺少未回复时长筛选控件。"
    assert '"service-inbox-reply-input"' in script_text, "控制台缺少既有人工回复输入入口。"
    assert '"/reply"' in script_text, "控制台既有人工回复请求入口缺失。"
    assert "sort_by: serviceInboxSort," in script_text, "排序控件未连接到 API 参数。"
    assert 'params.set("unanswered_over_hours", String(unansweredHours))' in script_text, (
        "时长筛选未连接到 API 参数。"
    )
    assert "conversation.unanswered_seconds" in script_text, "会话卡片未读取未回复时长。"
    assert "serviceInboxWaitDuration(conversation.unanswered_seconds)" in script_text, (
        "会话卡片未格式化等待时长。"
    )
    assert "open.addEventListener(\"click\", async () =>" in script_text, (
        "会话卡片缺少详情点击入口。"
    )
    assert (
        "if (await selectServiceInboxConversation(conversation.id)) "
        "await loadServiceInboxDetail();"
    ) in script_text, "会话卡片未通过原有选择函数打开详情。"
    assert '"/api/service-inbox/" + encodeURIComponent(conversationId)' in script_text, (
        "原会话详情加载未连接到会话详情 API。"
    )
    assert ".service-inbox-card-wait" in stylesheet_text, "等待时长徽标样式缺失。"


def run_smoke(state_dir: Path, log_path: Path) -> None:
    conversations = seed_conversations(state_dir)
    process, base_url = start_server(state_dir, log_path)
    try:
        sorted_result = json_request(
            base_url,
            "/api/service-inbox?sort_by=unanswered",
            headers=AUTH_HEADERS,
        )
        rows = sorted_result["conversations"]
        ids = [row["id"] for row in rows]
        expected_wait_order = [
            conversations["oldest"]["id"],
            conversations["boundary"]["id"],
            conversations["recent"]["id"],
        ]
        assert ids[:3] == expected_wait_order, f"未回复等待顺序错误：{ids}"
        rows_by_id = {row["id"]: row for row in rows}
        expected_waits = {
            conversations["oldest"]["id"]: 8 * 60 * 60,
            conversations["boundary"]["id"]: 2 * 60 * 60,
            conversations["recent"]["id"]: 60 * 60,
        }
        for conversation_id, seconds in expected_waits.items():
            row = rows_by_id[conversation_id]
            actual_seconds = row["unanswered_seconds"]
            assert seconds <= actual_seconds < seconds + 300, (
                f"会话 {conversation_id} 等待秒数超出预期：{actual_seconds}"
            )
            assert row["unanswered_since"], f"会话 {conversation_id} 缺少等待起始时间。"
        for key in ("replied", "closed"):
            row = rows_by_id[conversations[key]["id"]]
            assert row["unanswered_since"] is None, f"{key}会话不应有等待起始时间。"
            assert row["unanswered_seconds"] is None, f"{key}会话不应累计未回复时长。"

        threshold_result = json_request(
            base_url,
            "/api/service-inbox?sort_by=unanswered&unanswered_over_hours=2",
            headers=AUTH_HEADERS,
        )
        threshold_ids = [row["id"] for row in threshold_result["conversations"]]
        assert threshold_ids == expected_wait_order[:2], (
            f"阈值边界应包含 2 小时会话并排除较新的会话：{threshold_ids}"
        )

        oldest_id = conversations["oldest"]["id"]
        detail_result = json_request(
            base_url,
            f"/api/service-inbox/{oldest_id}",
            headers=AUTH_HEADERS,
        )
        detail = detail_result["conversation"]
        assert detail["id"] == oldest_id, "详情 API 未返回排序第一的最久未回复会话。"
        assert detail["follower_id"] == "openid-triage-oldest"
        assert detail["messages"][-1]["text"] == "等待最久的合成问题"

        verify_console_assets(base_url)
    finally:
        stop_server(process)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-unanswered-triage-smoke-") as temp_dir:
        scratch = Path(temp_dir)
        run_smoke(scratch / "state", scratch / "server.log")
    print(
        "未回复会话分诊 HTTP 烟测通过：排序、阈值边界、等待字段、原会话详情及控制台入口均正常。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
