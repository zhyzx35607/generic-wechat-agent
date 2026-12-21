#!/usr/bin/env python3
"""Verify numbered action-source lookup through the local WeChat demo CLI."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "scripts" / "demo_wechat_actions.py"
FIXTURE = ROOT / "examples" / "action_source_context" / "messages.json"
START_DATE = "2026-12-18"
END_DATE = "2026-12-20"


def run_demo(owner: str, start_date: str, end_date: str, lookup_number: int, input_path: Path = FIXTURE) -> dict:
    command = [
        sys.executable,
        str(DEMO),
        "--input",
        str(input_path),
        "--owner",
        owner,
        "--start-date",
        start_date,
        "--end-date",
        end_date,
        "--lookup-number",
        str(lookup_number),
        "--json",
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, (
        f"demo failed ({completed.returncode}): {completed.stderr}\n{completed.stdout}"
    )
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError(f"demo did not emit JSON: {completed.stdout}") from error
    assert isinstance(result, dict), result
    return result


def replies(result: dict) -> list[str]:
    output = [text for text in result.get("sentTexts", []) if isinstance(text, str)]
    for message in result.get("messages", []):
        if isinstance(message, dict) and isinstance(message.get("reply"), str):
            output.append(message["reply"])
    return output


def action_list(result: dict) -> str:
    matches = [
        text for text in replies(result)
        if "## 待办事项" in text and "回查编号：" in text
    ]
    assert matches, "JSON output did not include the filtered numbered action list"
    return matches[0]


def lookup_reply(result: dict) -> str:
    reply = result.get("lookupReply")
    assert isinstance(reply, str) and reply, f"JSON output is missing lookupReply: {result.keys()}"
    return reply


def assert_lookup(
    result: dict,
    *,
    count: int,
    lookup_number: int,
    ordered_source_ids: tuple[str, ...],
    source_id: str,
    source_sender: str,
    source_timestamp: str,
    source_text: str,
    previous_id: str,
    previous_sender: str,
    previous_timestamp: str,
    previous_text: str,
    next_id: str,
    next_sender: str,
    next_timestamp: str,
    next_text: str,
    excluded_ids: tuple[str, ...] = (),
) -> None:
    listing = action_list(result)
    numbered_items = [
        line for line in listing.splitlines()
        if line.startswith("- ") and "（来源：" in line
    ]
    assert len(numbered_items) == count, numbered_items
    listed_numbers = re.findall(r"回查编号：(\d+)", listing)
    assert listed_numbers == [str(number) for number in range(1, count + 1)], listing
    assert len(ordered_source_ids) == len(numbered_items), ordered_source_ids
    for line, expected_source_id in zip(numbered_items, ordered_source_ids, strict=True):
        assert expected_source_id in line, f"numbered action points to the wrong source: {line}"

    lookup = lookup_reply(result)
    assert f"- 待办编号：{lookup_number}" in lookup, lookup
    source_label = f"{source_timestamp} · {source_sender} · 消息 ID：`{source_id}`"
    previous_label = f"### 上一条 · {previous_timestamp} · {previous_sender} · 消息 ID：`{previous_id}`"
    next_label = f"### 下一条 · {next_timestamp} · {next_sender} · 消息 ID：`{next_id}`"
    for expected in (
        source_label,
        source_text,
        previous_label,
        previous_text,
        next_label,
        next_text,
    ):
        assert expected in lookup, f"lookup reply is missing exact source/context text: {expected!r}\n{lookup}"
    for excluded_id in excluded_ids:
        assert excluded_id not in lookup, f"out-of-scope source leaked into lookup: {excluded_id}\n{lookup}"


def assert_mixed_group_rejected() -> None:
    messages = json.loads(FIXTURE.read_text(encoding="utf-8"))
    messages.append({
        "group_id": "other-synthetic-group",
        "sender_id": "synthetic-outsider",
        "message_id": "synthetic-other-group-action",
        "date": "2026-12-19",
        "hour": 12,
        "text": "行动项：其他群的内容不得进入回查。负责人：合成负责人甲。期限：明天。",
    })
    with tempfile.TemporaryDirectory(prefix="g4w-action-source-context-") as temporary_directory:
        input_path = Path(temporary_directory) / "mixed-groups.json"
        input_path.write_text(json.dumps(messages, ensure_ascii=False), encoding="utf-8")
        completed = subprocess.run(
            [
                sys.executable,
                str(DEMO),
                "--input",
                str(input_path),
                "--owner",
                "姓名:合成负责人甲",
                "--start-date",
                START_DATE,
                "--end-date",
                END_DATE,
                "--lookup-number",
                "2",
                "--json",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
    assert completed.returncode != 0, "demo unexpectedly accepted mixed-group input"
    assert "消息必须属于同一个群" in completed.stderr, completed.stderr


def main() -> int:
    owner_a = run_demo("姓名:合成负责人甲", START_DATE, END_DATE, 2)
    assert_lookup(
        owner_a,
        count=2,
        lookup_number=2,
        ordered_source_ids=("synthetic-action-source-002", "synthetic-action-source-008"),
        source_id="synthetic-action-source-008",
        source_sender="synthetic-member-a",
        source_timestamp="2026-12-20 10:00:00",
        source_text="行动项：核对发布清单。负责人：合成负责人甲。期限：后天。",
        previous_id="synthetic-action-context-007",
        previous_sender="synthetic-member-a",
        previous_timestamp="2026-12-20 09:00:00",
        previous_text="讨论：昨天的检查结果已单独记录，今天确认新的清单状态。",
        next_id="synthetic-action-context-009",
        next_sender="synthetic-member-b",
        next_timestamp="2026-12-20 11:00:00",
        next_text="补充：本条核对结果只关联今天的来源消息。",
        excluded_ids=("synthetic-action-source-002", "synthetic-action-source-005"),
    )

    with tempfile.TemporaryDirectory(prefix="g4w-action-source-reordered-") as temporary_directory:
        reordered_path = Path(temporary_directory) / "reordered-messages.json"
        reordered_messages = json.loads(FIXTURE.read_text(encoding="utf-8"))
        reordered_path.write_text(
            json.dumps(list(reversed(reordered_messages)), ensure_ascii=False),
            encoding="utf-8",
        )
        reordered_owner_a = run_demo(
            "姓名:合成负责人甲", START_DATE, END_DATE, 2, input_path=reordered_path,
        )
    assert_lookup(
        reordered_owner_a,
        count=2,
        lookup_number=2,
        ordered_source_ids=("synthetic-action-source-002", "synthetic-action-source-008"),
        source_id="synthetic-action-source-008",
        source_sender="synthetic-member-a",
        source_timestamp="2026-12-20 10:00:00",
        source_text="行动项：核对发布清单。负责人：合成负责人甲。期限：后天。",
        previous_id="synthetic-action-context-007",
        previous_sender="synthetic-member-a",
        previous_timestamp="2026-12-20 09:00:00",
        previous_text="讨论：昨天的检查结果已单独记录，今天确认新的清单状态。",
        next_id="synthetic-action-context-009",
        next_sender="synthetic-member-b",
        next_timestamp="2026-12-20 11:00:00",
        next_text="补充：本条核对结果只关联今天的来源消息。",
        excluded_ids=("synthetic-action-source-002", "synthetic-action-source-005"),
    )

    owner_b = run_demo("姓名:合成负责人乙", "2026-12-19", "2026-12-19", 1)
    assert_lookup(
        owner_b,
        count=1,
        lookup_number=1,
        ordered_source_ids=("synthetic-action-source-005",),
        source_id="synthetic-action-source-005",
        source_sender="synthetic-member-b",
        source_timestamp="2026-12-19 10:00:00",
        source_text="行动项：核对发布清单。负责人：合成负责人乙。期限：明天。",
        previous_id="synthetic-action-context-004",
        previous_sender="synthetic-member-b",
        previous_timestamp="2026-12-19 09:00:00",
        previous_text="讨论：今天继续检查同名事项，负责人和原消息日期需要分别确认。",
        next_id="synthetic-action-context-006",
        next_sender="synthetic-member-a",
        next_timestamp="2026-12-19 11:00:00",
        next_text="补充：这条是负责人乙的核对记录，与昨天同名事项分开跟进。",
        excluded_ids=(
            "synthetic-action-source-002",
            "synthetic-action-context-003",
            "synthetic-action-context-007",
            "synthetic-action-source-008",
            "synthetic-action-context-009",
        ),
    )

    assert_mixed_group_rejected()
    print(json.dumps({
        "smoke": "wechat_action_source_context",
        "checks": [
            "owner-filtered numbering resolves to the exact source action",
            "reordered inputs keep chronological filtered numbering and source lookup aligned",
            "lookup includes exact sender, timestamp, message ID, and adjacent messages",
            "date-filtered lookup excludes messages outside the requested range",
            "mixed-group input is rejected before replay",
        ],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
