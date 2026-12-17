#!/usr/bin/env python3
"""通过真实 CLI 子进程验证客服会话 JSONL 导出。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from generic_wechat_agent.service_inbox import ServiceInboxStore  # noqa: E402


CONTACT = "openid-smoke-jsonl-export"
OTHER_CONTACT = "openid-smoke-jsonl-other"
PLATFORM = "gh-smoke-conversation-jsonl-export"
START_DATE = "2026-12-01"
END_DATE = "2026-12-01"

BEFORE_TIME = "2026-11-30T23:59:59+08:00"
START_BOUNDARY_TIME = "2026-12-01T00:00:00+08:00"
MIDDLE_TIME = "2026-12-01T09:05:00+08:00"
END_BOUNDARY_TIME = "2026-12-01T23:59:59+08:00"
AFTER_TIME = "2026-12-02T00:00:00+08:00"

BEFORE_TEXT = "JSONL 范围外开始前消息。"
START_BOUNDARY_TEXT = "JSONL 范围起点边界消息。"
MIDDLE_TEXT = "JSONL 范围内消息。"
END_BOUNDARY_TEXT = "JSONL 范围终点边界消息。"
AFTER_TEXT = "JSONL 范围外结束后消息。"
OTHER_CONVERSATION_TEXT = "JSONL 其他会话干扰消息。"
OTHER_CONTACT_TEXT = "JSONL 其他联系人干扰消息。"

EXPECTED_MESSAGES = {
    "smoke-jsonl-start-boundary": (START_BOUNDARY_TEXT, START_BOUNDARY_TIME),
    "smoke-jsonl-middle": (MIDDLE_TEXT, MIDDLE_TIME),
    "smoke-jsonl-end-boundary": (END_BOUNDARY_TEXT, END_BOUNDARY_TIME),
}
REQUIRED_FIELDS = {
    "conversation_id",
    "follower_id",
    "platform",
    "message_id",
    "role",
    "created_at",
    "text",
    "sender",
}


def utc_timestamp(value: str) -> str:
    return (
        datetime.fromisoformat(value)
        .astimezone(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def seed_conversations(state_dir: Path) -> str:
    store = ServiceInboxStore(state_dir)
    messages = [
        ("smoke-jsonl-before", BEFORE_TEXT, BEFORE_TIME),
        ("smoke-jsonl-start-boundary", START_BOUNDARY_TEXT, START_BOUNDARY_TIME),
        ("smoke-jsonl-middle", MIDDLE_TEXT, MIDDLE_TIME),
        ("smoke-jsonl-end-boundary", END_BOUNDARY_TEXT, END_BOUNDARY_TIME),
        ("smoke-jsonl-after", AFTER_TEXT, AFTER_TIME),
    ]
    primary_conversation = None
    for index, (message_id, text, occurred_at) in enumerate(messages):
        if index == 0:
            primary_conversation = store.request_handoff(
                CONTACT, text, message_id, occurred_at, PLATFORM,
            )
        else:
            store.append_customer_message(CONTACT, text, message_id, occurred_at, PLATFORM)

    assert primary_conversation is not None
    primary_conversation_id = primary_conversation["id"]
    store.finish(primary_conversation_id)
    store.request_handoff(
        CONTACT,
        OTHER_CONVERSATION_TEXT,
        "smoke-jsonl-other-conversation",
        MIDDLE_TIME,
        PLATFORM,
    )
    store.request_handoff(
        OTHER_CONTACT,
        OTHER_CONTACT_TEXT,
        "smoke-jsonl-other-contact",
        MIDDLE_TIME,
        PLATFORM,
    )
    return primary_conversation_id


def subprocess_environment(state_dir: Path) -> dict[str, str]:
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PYTHONPATH")
        if key in os.environ
    }
    environment.update({"G4W_STATE_DIR": str(state_dir), "TZ": "UTC"})
    return environment


def run_export(
    state_dir: Path,
    output_path: Path,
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
            str(output_path),
            "--format",
            "jsonl",
        ],
        cwd=ROOT,
        env=subprocess_environment(state_dir),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def assert_export(output_path: Path, conversation_id: str) -> None:
    content = output_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert len(lines) == len(EXPECTED_MESSAGES), (
        f"JSONL 应恰有 {len(EXPECTED_MESSAGES)} 行范围内消息：{content}"
    )
    records = [json.loads(line) for line in lines]
    assert all(isinstance(record, dict) for record in records), (
        f"JSONL 每行应解析为对象：{records}"
    )
    assert all(REQUIRED_FIELDS <= record.keys() for record in records), (
        f"JSONL 字段不完整：{records}"
    )
    assert {record["message_id"] for record in records} == set(EXPECTED_MESSAGES), (
        f"日期边界或会话筛选结果错误：{records}"
    )
    for record in records:
        message_id = record["message_id"]
        expected_text, expected_time = EXPECTED_MESSAGES[message_id]
        assert record["conversation_id"] == conversation_id, record
        assert record["follower_id"] == CONTACT, record
        assert record["platform"] == PLATFORM, record
        assert record["role"] == "customer", record
        assert record["sender"] == CONTACT, record
        assert record["text"] == expected_text, record
        assert record["created_at"] == utc_timestamp(expected_time), record
    for excluded_text in (
        BEFORE_TEXT,
        AFTER_TEXT,
        OTHER_CONVERSATION_TEXT,
        OTHER_CONTACT_TEXT,
    ):
        assert excluded_text not in content, f"JSONL 导出包含被筛除消息：{excluded_text}"


def assert_cli_exports(scratch: Path, state_dir: Path, conversation_id: str) -> None:
    output_path = scratch / "conversation-results.jsonl"
    result = run_export(state_dir, output_path, conversation_id)
    assert result.returncode == 0, (
        f"CLI JSONL 导出失败（exit={result.returncode}）：\n{result.stderr}\n{result.stdout}"
    )
    assert output_path.is_file(), f"CLI 未创建 JSONL 导出文件：{output_path}"
    assert "会话记录已导出到" in result.stdout, f"CLI 未报告导出成功：{result.stdout}"
    assert_export(output_path, conversation_id)

    empty_path = scratch / "conversation-no-match.jsonl"
    empty_result = run_export(
        state_dir,
        empty_path,
        conversation_id,
        start="2026-12-03",
        end="2026-12-03",
    )
    assert empty_result.returncode == 0, (
        f"CLI 无匹配导出失败（exit={empty_result.returncode}）："
        f"\n{empty_result.stderr}\n{empty_result.stdout}"
    )
    assert "没有消息" in empty_result.stdout, f"CLI 未报告无匹配：{empty_result.stdout}"
    assert not empty_path.exists(), "CLI 无匹配时不应创建 JSONL 导出文件。"

    invalid_range_path = scratch / "conversation-invalid-range.jsonl"
    invalid_result = run_export(
        state_dir,
        invalid_range_path,
        conversation_id,
        start="2026-12-02",
        end="2026-12-01",
    )
    assert invalid_result.returncode != 0, "CLI 应拒绝起始日期晚于结束日期的范围。"
    assert "开始时间不能晚于结束时间" in invalid_result.stderr, (
        f"CLI 反向日期错误提示不符：{invalid_result.stderr}"
    )
    assert not invalid_range_path.exists(), "CLI 反向日期范围时不应创建导出文件。"


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-jsonl-export-smoke-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        conversation_id = seed_conversations(state_dir)
        assert_cli_exports(scratch, state_dir, conversation_id)

    print("客服会话 JSONL 导出冒烟验证通过：真实 CLI、消息日期边界、会话隔离与错误路径均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
