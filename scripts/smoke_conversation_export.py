#!/usr/bin/env python3
"""通过真实 CLI 子进程验证会话搜索结果导出。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from generic_wechat_agent.service_inbox import ServiceInboxStore  # noqa: E402


SEARCH_TERM = "SMOKE-EXPORT-ORDER-7F3A"
CONTACT = "openid-smoke-cli-export"
PLATFORM = "gh-smoke-cli-export"
MATCH_TIME = "2026-12-01T09:05:00+00:00"
MATCH_TEXT = f"请查询 {SEARCH_TERM} 的物流进度。"
BEFORE_TEXT = [f"命中前上下文消息 {index}。" for index in range(1, 6)]
AFTER_TEXT = [f"命中后上下文消息 {index}。" for index in range(1, 6)]


def seed_conversation(state_dir: Path) -> None:
    store = ServiceInboxStore(state_dir)
    first_time = datetime.fromisoformat(MATCH_TIME) - timedelta(minutes=5)
    messages = [*BEFORE_TEXT, MATCH_TEXT, *AFTER_TEXT]
    for index, text in enumerate(messages):
        occurred_at = (first_time + timedelta(minutes=index)).isoformat()
        message_id = f"smoke-cli-export-{index}"
        if index == 0:
            store.request_handoff(
                CONTACT, text, message_id, occurred_at, PLATFORM,
            )
        else:
            store.append_customer_message(
                CONTACT, text, message_id, occurred_at, PLATFORM,
            )


def run_search(state_dir: Path, export_path: Path, export_format: str) -> subprocess.CompletedProcess[str]:
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PYTHONPATH")
        if key in os.environ
    }
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "TZ": "UTC",
    })
    return subprocess.run(
        [
            sys.executable, "-m", "G4W", "search",
            "--keyword", SEARCH_TERM,
            "--export", str(export_path),
            "--export-format", export_format,
        ],
        cwd=ROOT,
        env=environment,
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


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-export-smoke-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        seed_conversation(state_dir)

        markdown_path = scratch / "search-results.md"
        markdown_cli = run_search(state_dir, markdown_path, "markdown")
        assert_cli_succeeded(markdown_cli, markdown_path)
        markdown = markdown_path.read_text(encoding="utf-8")
        assert SEARCH_TERM in markdown, "Markdown 导出未包含关键词命中。"
        assert MATCH_TEXT in markdown, "Markdown 导出未包含命中消息原文。"
        assert CONTACT in markdown, "Markdown 导出未包含命中消息发送者。"
        assert "2026-12-01" in markdown and "09:05" in markdown, (
            "Markdown 导出未包含命中消息时间。"
        )
        for text in BEFORE_TEXT + AFTER_TEXT:
            assert text in markdown, f"默认上下文应导出命中前后各五条消息：{text}"

        json_path = scratch / "search-results.json"
        json_cli = run_search(state_dir, json_path, "json")
        assert_cli_succeeded(json_cli, json_path)
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        results = payload.get("results") if isinstance(payload, dict) else payload
        assert isinstance(results, list) and len(results) == 1, (
            f"JSON 应只包含一条关键词命中：{payload}"
        )
        match = results[0]
        assert match["text"] == MATCH_TEXT
        assert match["created_at"] == MATCH_TIME
        assert match["sender"] == CONTACT
        assert [message["text"] for message in match["before"]] == BEFORE_TEXT, (
            f"JSON 命中前上下文不符：{match.get('before')}"
        )
        assert [message["text"] for message in match["after"]] == AFTER_TEXT, (
            f"JSON 命中后上下文不符：{match.get('after')}"
        )

        print("会话搜索 CLI 导出冒烟验证通过：隔离状态、关键词、默认五条前后文及 Markdown/JSON 回读均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
