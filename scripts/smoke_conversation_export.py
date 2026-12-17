#!/usr/bin/env python3
"""通过真实 CLI 子进程和本地 HTTP 服务验证会话导出与搜索导出。"""

from __future__ import annotations

from datetime import datetime, timezone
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
sys.path.insert(0, str(ROOT))

from generic_wechat_agent.service_inbox import ServiceInboxStore  # noqa: E402


SEARCH_TERM = "SMOKE-EXPORT-DATE-7F3A"
NO_MATCH_TERM = "SMOKE-EXPORT-NO-MATCH-9C2D"
CONTACT = "openid-smoke-cli-export"
OTHER_CONTACT = "openid-smoke-other-export"
PLATFORM = "gh-smoke-conversation-export"
START_DATE = "2026-12-01"
END_DATE = "2026-12-01"
ACCESS_TOKEN = "local-conversation-export-smoke-token"

BEFORE_TIME = "2026-11-30T23:59:59+08:00"
START_BOUNDARY_TIME = "2026-12-01T00:00:00+08:00"
MIDDLE_TIME = "2026-12-01T09:05:00+08:00"
END_BOUNDARY_TIME = "2026-12-01T23:59:59+08:00"
AFTER_TIME = "2026-12-02T00:00:00+08:00"
OTHER_CONTACT_TIME = "2026-12-01T12:00:00+08:00"

BEFORE_TEXT = f"日期范围外开始前消息：{SEARCH_TERM}。"
START_BOUNDARY_TEXT = f"日期范围起点边界消息：{SEARCH_TERM}。"
MIDDLE_TEXT = f"日期范围内消息：{SEARCH_TERM}。"
END_BOUNDARY_TEXT = f"日期范围终点边界消息：{SEARCH_TERM}。"
AFTER_TEXT = f"日期范围外结束后消息：{SEARCH_TERM}。"
OTHER_CONTACT_TEXT = f"其他联系人隔离消息：{SEARCH_TERM}。"
OTHER_CONVERSATION_TEXT = f"同联系人其他会话隔离消息：{SEARCH_TERM}。"

CLI_NO_MATCH_MESSAGE = (
    "没有找到匹配消息。请检查关键词、会话、发送者和时间范围；也可省略关键词，仅按筛选条件搜索。"
)
API_NO_MATCH_MESSAGE = "没有找到匹配消息。请检查筛选条件，或尝试其他关键词。"

SERVER = r'''
from pathlib import Path

import uvicorn

from G4W.core.config import Config
from G4W.web.app import create_app


state_dir = Path(__import__("os").environ["G4W_STATE_DIR"])
app = create_app(config=Config(state_dir=state_dir), access_token=__import__("os").environ["G4W_WEB_TOKEN"])

uvicorn.run(
    app,
    host="127.0.0.1",
    port=int(__import__("os").environ["G4W_SMOKE_PORT"]),
    log_level="critical",
)
'''


def utc_timestamp(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec="seconds")


def seed_conversation(state_dir: Path) -> str:
    store = ServiceInboxStore(state_dir)
    primary_messages = [
        ("smoke-export-before", BEFORE_TEXT, BEFORE_TIME),
        ("smoke-export-start-boundary", START_BOUNDARY_TEXT, START_BOUNDARY_TIME),
        ("smoke-export-middle", MIDDLE_TEXT, MIDDLE_TIME),
        ("smoke-export-end-boundary", END_BOUNDARY_TEXT, END_BOUNDARY_TIME),
        ("smoke-export-after", AFTER_TEXT, AFTER_TIME),
    ]
    for index, (message_id, text, occurred_at) in enumerate(primary_messages):
        if index == 0:
            primary_conversation = store.request_handoff(
                CONTACT, text, message_id, occurred_at, PLATFORM,
            )
        else:
            store.append_customer_message(CONTACT, text, message_id, occurred_at, PLATFORM)
    primary_conversation_id = primary_conversation["id"]
    store.finish(primary_conversation_id)
    store.request_handoff(
        CONTACT,
        OTHER_CONVERSATION_TEXT,
        "smoke-export-other-conversation",
        MIDDLE_TIME,
        PLATFORM,
    )
    store.request_handoff(
        OTHER_CONTACT,
        OTHER_CONTACT_TEXT,
        "smoke-export-other-contact",
        OTHER_CONTACT_TIME,
        PLATFORM,
    )
    return primary_conversation_id


def _subprocess_environment(state_dir: Path) -> dict[str, str]:
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PYTHONPATH")
        if key in os.environ
    }
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "TZ": "UTC",
    })
    return environment


def run_cli(
    state_dir: Path,
    export_path: Path,
    export_format: str,
    *,
    conversation: str,
    keyword: str = SEARCH_TERM,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "G4W",
            "search",
            "--keyword",
            keyword,
            "--conversation",
            conversation,
            "--contact",
            CONTACT,
            "--start-time",
            START_DATE,
            "--end-time",
            END_DATE,
            "--context-window",
            "0",
            "--export",
            str(export_path),
            "--export-format",
            export_format,
        ],
        cwd=ROOT,
        env=_subprocess_environment(state_dir),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def run_conversation_export_cli(
    state_dir: Path,
    export_path: Path,
    conversation_id: str,
    *,
    start: str = START_DATE,
    end: str = END_DATE,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "G4W",
            "export",
            "--conversation",
            conversation_id,
            "--start",
            start,
            "--end",
            end,
            "--output",
            str(export_path),
        ],
        cwd=ROOT,
        env=_subprocess_environment(state_dir),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def assert_cli_succeeded(result: subprocess.CompletedProcess[str], export_path: Path) -> None:
    assert result.returncode == 0, (
        f"CLI 搜索导出失败（exit={result.returncode}）：\n{result.stderr}\n{result.stdout}"
    )
    assert export_path.is_file(), f"CLI 未创建导出文件：{export_path}"
    assert "搜索结果已导出" in result.stdout, f"CLI 未报告导出成功：{result.stdout}"


def expected_result_texts() -> list[str]:
    return [END_BOUNDARY_TEXT, MIDDLE_TEXT, START_BOUNDARY_TEXT]


def expected_result_times() -> list[str]:
    return [
        utc_timestamp(END_BOUNDARY_TIME),
        utc_timestamp(MIDDLE_TIME),
        utc_timestamp(START_BOUNDARY_TIME),
    ]


def assert_result_content(results: list[dict], conversation_id: str) -> None:
    assert [result["text"] for result in results] == expected_result_texts(), (
        f"日期和联系人筛选结果错误：{results}"
    )
    assert [result["created_at"] for result in results] == expected_result_times(), (
        f"日期边界或结果排序错误：{results}"
    )
    for result in results:
        assert result["conversation_id"] == conversation_id
        assert result["follower_id"] == CONTACT
        assert result["platform"] == PLATFORM
        assert result["before"] == [], f"context_window=0 不应导出前文：{result}"
        assert result["after"] == [], f"context_window=0 不应导出后文：{result}"


def assert_filtered_texts(content: str, conversation_id: str) -> None:
    for text in expected_result_texts():
        assert text in content, f"导出内容缺少日期范围内消息：{text}"
    for text in (BEFORE_TEXT, AFTER_TEXT, OTHER_CONTACT_TEXT, OTHER_CONVERSATION_TEXT):
        assert text not in content, f"导出内容泄漏了被筛除的消息：{text}"
    for timestamp in expected_result_times():
        assert timestamp in content, f"导出内容缺少边界时间：{timestamp}"
    assert f"发送者：{CONTACT}" in content, f"导出内容缺少发送者：{CONTACT}"
    assert conversation_id in content, f"导出内容缺少会话 ID：{conversation_id}"


def assert_conversation_export_content(content: str, conversation_id: str) -> None:
    assert "# 客服会话记录" in content, f"会话导出缺少 Markdown 标题：{content}"
    assert f"会话 ID：`{conversation_id}`" in content
    assert f"微信用户：`{CONTACT}`" in content
    for text in expected_result_texts():
        assert text in content, f"会话导出缺少范围内消息：{text}"
    for timestamp in (
        "2026-12-01 00:00:00",
        "2026-12-01 09:05:00",
        "2026-12-01 23:59:59",
    ):
        assert timestamp in content, f"会话导出缺少消息时间：{timestamp}"
    assert content.count("· 客户") == 3, f"会话导出的发送者信息不完整：{content}"
    for text in (BEFORE_TEXT, AFTER_TEXT, OTHER_CONTACT_TEXT, OTHER_CONVERSATION_TEXT):
        assert text not in content, f"会话导出包含被筛除消息：{text}"


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_server(state_dir: Path, port: int, scratch: Path):
    environment = _subprocess_environment(state_dir)
    environment.update({
        "G4W_WEB_TOKEN": ACCESS_TOKEN,
        "G4W_WEBHOOK_TOKEN": "",
        "G4W_SMOKE_PORT": str(port),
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
    request_object = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(request_object, timeout=5) as response:
            return response.status, response.headers, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read().decode("utf-8", errors="replace")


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


def assert_cli_exports(scratch: Path, state_dir: Path, conversation_id: str) -> None:
    conversation_markdown_path = scratch / "conversation-results.md"
    conversation_cli = run_conversation_export_cli(
        state_dir, conversation_markdown_path, conversation_id,
    )
    assert conversation_cli.returncode == 0, (
        f"CLI 会话导出失败（exit={conversation_cli.returncode}）："
        f"\n{conversation_cli.stderr}\n{conversation_cli.stdout}"
    )
    assert conversation_markdown_path.is_file(), "CLI 会话导出未创建 Markdown 文件。"
    assert "会话记录已导出到" in conversation_cli.stdout
    assert_conversation_export_content(
        conversation_markdown_path.read_text(encoding="utf-8"), conversation_id,
    )

    empty_markdown_path = scratch / "conversation-no-match.md"
    empty_cli = run_conversation_export_cli(
        state_dir,
        empty_markdown_path,
        conversation_id,
        start="2026-12-03",
        end="2026-12-03",
    )
    assert empty_cli.returncode == 0, (
        f"CLI 会话无匹配导出失败（exit={empty_cli.returncode}）："
        f"\n{empty_cli.stderr}\n{empty_cli.stdout}"
    )
    assert empty_markdown_path.read_text(encoding="utf-8") == "所选会话在指定时间范围内没有消息。"

    markdown_path = scratch / "cli-results.md"
    markdown_cli = run_cli(
        state_dir, markdown_path, "markdown", conversation=conversation_id,
    )
    assert_cli_succeeded(markdown_cli, markdown_path)
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "# 微信会话搜索结果" in markdown
    assert_filtered_texts(markdown, conversation_id)
    assert CONTACT in markdown
    assert "前文\n（无）" in markdown and "后文\n（无）" in markdown

    json_path = scratch / "cli-results.json"
    json_cli = run_cli(state_dir, json_path, "json", conversation=conversation_id)
    assert_cli_succeeded(json_cli, json_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert isinstance(payload, list), f"CLI JSON 导出应为结果数组：{payload}"
    assert_result_content(payload, conversation_id)

    no_match_path = scratch / "cli-no-match.json"
    no_match_cli = run_cli(
        state_dir,
        no_match_path,
        "json",
        conversation=conversation_id,
        keyword=NO_MATCH_TERM,
    )
    assert no_match_cli.returncode == 0, (
        f"CLI 无匹配搜索失败（exit={no_match_cli.returncode}）："
        f"\n{no_match_cli.stderr}\n{no_match_cli.stdout}"
    )
    assert CLI_NO_MATCH_MESSAGE in no_match_cli.stdout, (
        f"CLI 无匹配提示不符：{no_match_cli.stdout}"
    )
    assert not no_match_path.exists(), "CLI 无匹配时不应创建导出文件。"


def assert_api_exports(base: str, conversation_id: str) -> None:
    direct_export_path = f"/api/service-inbox/{conversation_id}/export.md"
    direct_export_params = {"start": START_DATE, "end": END_DATE}
    status, _, body = request(
        base,
        request_path(direct_export_path, **direct_export_params),
        authenticated=False,
    )
    assert status == 401, f"未认证的会话导出 API 应返回 HTTP 401，实际为 {status}：{body}"

    status, headers, markdown = request(
        base,
        request_path(direct_export_path, **direct_export_params),
    )
    assert status == 200, f"API 会话 Markdown 导出失败：HTTP {status} {markdown}"
    assert headers.get_content_type() == "text/markdown"
    assert f'attachment; filename="service-conversation-{conversation_id}.md"' in headers.get(
        "Content-Disposition", ""
    )
    assert_conversation_export_content(markdown, conversation_id)

    status, _, empty_markdown = request(
        base,
        request_path(
            direct_export_path,
            start="2026-12-03",
            end="2026-12-03",
        ),
    )
    assert status == 200, f"API 会话无匹配导出失败：HTTP {status} {empty_markdown}"
    assert empty_markdown == "所选会话在指定时间范围内没有消息。"

    filters = {
        "q": SEARCH_TERM,
        "contact": CONTACT,
        "conversation": conversation_id,
        "start_time": START_DATE,
        "end_time": END_DATE,
        "context_window": 0,
        "limit": 100,
    }
    status, _, body = request(
        base,
        request_path("/api/conversation-search", **filters),
    )
    assert status == 200, f"API 筛选查询失败：HTTP {status} {body}"
    search_payload = json.loads(body)
    assert search_payload["query"] == SEARCH_TERM
    assert search_payload["contact"] == CONTACT
    assert search_payload["conversation"] == conversation_id
    assert search_payload["start_time"] == START_DATE
    assert search_payload["end_time"] == END_DATE
    assert search_payload["message"] == ""
    assert_result_content(search_payload["results"], conversation_id)

    status, _, body = request(
        base,
        request_path(
            "/api/conversation-search",
            **{**filters, "q": NO_MATCH_TERM},
        ),
    )
    assert status == 200, f"API 无匹配查询失败：HTTP {status} {body}"
    search_payload = json.loads(body)
    assert search_payload["results"] == []
    assert search_payload["message"] == API_NO_MATCH_MESSAGE

    status, _, body = request(
        base,
        request_path("/api/conversation-search/export", **filters, format="markdown"),
        authenticated=False,
    )
    assert status == 401, f"未认证的 API 导出请求应返回 HTTP 401，实际为 {status}：{body}"

    status, headers, markdown = request(
        base,
        request_path("/api/conversation-search/export", **filters, format="markdown"),
    )
    assert status == 200, f"API Markdown 导出失败：HTTP {status} {markdown}"
    assert headers.get_content_type() == "text/markdown"
    assert 'attachment; filename="conversation-search.md"' in headers.get(
        "Content-Disposition", ""
    )
    assert "# 微信会话搜索结果" in markdown
    assert_filtered_texts(markdown, conversation_id)

    status, headers, body = request(
        base,
        request_path("/api/conversation-search/export", **filters, format="json"),
    )
    assert status == 200, f"API JSON 导出失败：HTTP {status} {body}"
    assert headers.get_content_type() == "application/json"
    assert 'attachment; filename="conversation-search.json"' in headers.get(
        "Content-Disposition", ""
    )
    payload = json.loads(body)
    assert payload["query"] == SEARCH_TERM
    assert payload["contact"] == CONTACT
    assert payload["conversation"] == conversation_id
    assert payload["start_time"] == START_DATE
    assert payload["end_time"] == END_DATE
    assert payload["message"] == ""
    assert_result_content(payload["results"], conversation_id)

    no_match_filters = {
        **filters,
        "q": NO_MATCH_TERM,
    }
    status, _, markdown = request(
        base,
        request_path(
            "/api/conversation-search/export",
            **no_match_filters,
            format="markdown",
        ),
    )
    assert status == 200, f"API Markdown 无匹配请求失败：HTTP {status} {markdown}"
    assert API_NO_MATCH_MESSAGE in markdown, f"API Markdown 无匹配提示不符：{markdown}"

    status, _, body = request(
        base,
        request_path(
            "/api/conversation-search/export",
            **no_match_filters,
            format="json",
        ),
    )
    assert status == 200, f"API JSON 无匹配请求失败：HTTP {status} {body}"
    payload = json.loads(body)
    assert payload["results"] == []
    assert payload["message"] == API_NO_MATCH_MESSAGE


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-export-smoke-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        primary_conversation_id = seed_conversation(state_dir)
        assert_cli_exports(scratch, state_dir, primary_conversation_id)

        port = reserve_port()
        base = f"http://127.0.0.1:{port}"
        process, log = start_server(state_dir, port, scratch)
        try:
            wait_for_server(process, base, scratch)
            assert_api_exports(base, primary_conversation_id)
        finally:
            stop_server(process, log)

    print(
        "会话导出冒烟验证通过：真实 CLI/API、直接会话 Markdown 导出、日期边界、"
        "联系人和会话隔离、搜索导出及无匹配提示均正常。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
