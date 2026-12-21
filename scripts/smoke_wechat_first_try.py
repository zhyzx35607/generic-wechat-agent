#!/usr/bin/env python3
"""Smoke-test the user-facing local WeChat demo CLI and its captured sends."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time


REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_SCRIPT = REPO_ROOT / "scripts/demo_wechat_actions.py"
REPORT_DATE = "2026-12-20"
MAX_CHUNK_CHARS = 3800
ACTION_ITEMS = (
    {
        "message_id": "first-try-action-01",
        "sender_id": "first-try-sender-01",
        "task": "整理客户迁移检查表",
        "owner": "合成负责人甲",
        "deadline": "2026-12-24",
    },
    {
        "message_id": "first-try-action-02",
        "sender_id": "first-try-sender-02",
        "task": "复核数据回滚步骤",
        "owner": "合成负责人乙",
        "deadline": "2026-12-25",
    },
    {
        "message_id": "first-try-action-03",
        "sender_id": "first-try-sender-03",
        "task": "提交灰度验收记录",
        "owner": "合成负责人丙",
        "deadline": "2026-12-26",
    },
    {
        "message_id": "first-try-action-04",
        "sender_id": "first-try-sender-04",
        "task": "汇总上线风险清单",
        "owner": "合成负责人丁",
        "deadline": "2026-12-27",
    },
)


def _action_message(item: dict) -> dict:
    context = "背景说明：请核对版本、交接状态和风险清单，并逐项记录检查结果，确保后续同事可以复核。" * 45
    text = (
        f"行动项：{item['task']}。负责人：{item['owner']}。期限：{item['deadline']}。"
        f"{context}"
    )
    return {
        "message_id": item["message_id"],
        "group_id": "first-try-synthetic-group",
        "sender_id": item["sender_id"],
        "text": text,
        "date": REPORT_DATE,
        "hour": 9 + int(item["message_id"][-2:]),
    }


def _custom_messages() -> list[dict]:
    return [_action_message(item) for item in ACTION_ITEMS]


def _process_group_exists(process_id: int) -> bool:
    try:
        os.killpg(process_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop_process_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return

    if process.poll() is None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    deadline = time.monotonic() + 2
    while _process_group_exists(process.pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _process_group_exists(process.pid):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.wait(timeout=5)


def _run_demo(arguments: list[str], runtime_root: Path) -> dict:
    environment = os.environ.copy()
    environment["TMPDIR"] = str(runtime_root)
    environment["G4W_GROUP_DIGEST_TIMEZONE"] = "Asia/Shanghai"
    process = subprocess.Popen(
        ["python3", str(DEMO_SCRIPT), *arguments, "--json"],
        cwd=REPO_ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=90)
    except subprocess.TimeoutExpired as error:
        _stop_process_group(process)
        raise AssertionError("demo CLI 超过 90 秒未退出；已清理其进程组") from error

    linger_deadline = time.monotonic() + 2
    while _process_group_exists(process.pid) and time.monotonic() < linger_deadline:
        time.sleep(0.05)
    if _process_group_exists(process.pid):
        _stop_process_group(process)
        raise AssertionError("demo CLI 退出后仍有本地服务进程残留；已清理其进程组")
    assert process.returncode == 0, f"demo CLI 退出码为 {process.returncode}; stderr={stderr[-1000:]!r}"

    try:
        value = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise AssertionError("demo CLI 未输出有效 JSON") from error
    assert isinstance(value, dict), "demo CLI JSON 顶层必须是对象"
    assert isinstance(value.get("messages"), list), "demo CLI JSON 缺少 messages 数组"
    assert isinstance(value.get("sentTexts"), list), "demo CLI JSON 缺少 sentTexts 数组"
    assert all(isinstance(text, str) for text in value["sentTexts"]), value["sentTexts"]
    assert value["sentTexts"], "demo CLI 未捕获到实际发送文本"
    assert not list(runtime_root.iterdir()), f"demo CLI 留下本地运行文件：{list(runtime_root.iterdir())}"
    return value


def _verify_default(value: dict) -> dict:
    messages = value["messages"]
    assert len(messages) >= 2, messages
    assert all(isinstance(message.get("text"), str) and message["text"].strip() for message in messages), messages
    assert all(message.get("deliveryStatus") == "sent" for message in messages), messages
    actual_sends = "\n".join(value["sentTexts"])
    assert "群聊摘要" in actual_sends and "待办事项" in actual_sends, "默认体验未捕获摘要发送"
    source_messages = [message["text"] for message in messages if not message["text"].lstrip().startswith("/")]
    assert source_messages and all(source in actual_sends for source in source_messages), (
        "默认摘要未保留全部原始消息证据"
    )
    return {"messageCount": len(messages), "sendCount": len(value["sentTexts"]), "defaultDigestVerified": True}


def _digest_chunks(sent_texts: list[str]) -> list[str]:
    starts = []
    for index, text in enumerate(sent_texts):
        match = re.match(r"^（第 1/(\d+) 段）\r?\n", text)
        if match:
            starts.append((index, int(match.group(1))))
    assert len(starts) == 1, f"应唯一找到摘要首段，实际发送数：{len(sent_texts)}"
    start, total = starts[0]
    chunks = sent_texts[start:start + total]
    assert len(chunks) == total and start + total == len(sent_texts), (
        f"摘要分段必须连续且位于命令回复末尾：start={start}, total={total}, sends={len(sent_texts)}"
    )
    assert total >= 2, f"长摘要未拆成至少两段：{total}"
    for index, chunk in enumerate(chunks, start=1):
        header = f"（第 {index}/{total} 段）\n"
        assert chunk.startswith(header), f"分段顺序或序号错误：{chunk[:80]!r}"
        assert 0 < len(chunk) <= MAX_CHUNK_CHARS, f"分段长度超限：{len(chunk)}"
    return chunks


def _verify_custom(value: dict, inputs: list[dict]) -> dict:
    messages = value["messages"]
    assert len(messages) >= len(inputs), (len(messages), len(inputs))
    for actual, expected in zip(messages, inputs):
        for input_key, output_key in (
            ("message_id", "messageId"),
            ("group_id", "groupId"),
            ("sender_id", "senderId"),
            ("text", "text"),
        ):
            assert actual.get(output_key) == expected[input_key], (
                f"CLI 回显输入不匹配：{output_key}"
            )

    chunks = _digest_chunks(value["sentTexts"])
    payloads = [chunk.split("\n", 1)[1] for chunk in chunks]
    summary = "".join(payloads)
    assert "群聊摘要" in summary and "待办事项" in summary, "实际发送内容不是摘要"

    segment_indexes = []
    item_positions = []
    for item in ACTION_ITEMS:
        index = int(item["message_id"][-2:])
        source = next(message["text"] for message in inputs if message["message_id"] == item["message_id"])
        source_label = f"{REPORT_DATE} {9 + index:02d}:00:00 · {item['sender_id']} · 消息 ID：`{item['message_id']}`"
        item_line = f"- {item['task']}；负责人：{item['owner']}；期限：{item['deadline']}"
        paired_line = f"{item_line}（来源：{source_label}）"
        assert summary.count(paired_line) == 1, f"实际摘要缺少唯一行动项/来源配对：{item['task']}"
        assert source in summary, f"实际摘要缺少完整原文证据：{item['message_id']}"
        matching = [
            segment_index
            for segment_index, payload in enumerate(payloads)
            if paired_line in payload and source in payload
        ]
        assert len(matching) == 1, f"行动项与完整原文必须在同一段：{item['message_id']}"
        segment_indexes.append(matching[0])
        item_positions.append(summary.index(paired_line))

    assert segment_indexes == sorted(segment_indexes), segment_indexes
    assert item_positions == sorted(item_positions), item_positions
    return {
        "messageCount": len(messages),
        "sendCount": len(value["sentTexts"]),
        "summarySegmentCount": len(chunks),
        "segmentLengths": [len(chunk) for chunk in chunks],
        "orderedActionsAndSourcesVerified": True,
        "ownersAndConcreteDatesVerified": True,
        "fullRawEvidencePairedWithinSegments": True,
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-first-try-") as temporary_root:
        root = Path(temporary_root)
        runtime_root = root / "runtime"
        runtime_root.mkdir()
        input_path = root / "messages.json"
        custom_inputs = _custom_messages()
        input_path.write_text(json.dumps(custom_inputs, ensure_ascii=False, indent=2), encoding="utf-8")

        default_result = _run_demo([], runtime_root)
        default_report = _verify_default(default_result)
        custom_result = _run_demo(["--input", str(input_path)], runtime_root)
        custom_report = _verify_custom(custom_result, custom_inputs)

    print(json.dumps({"default": default_report, "inputFile": custom_report}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
