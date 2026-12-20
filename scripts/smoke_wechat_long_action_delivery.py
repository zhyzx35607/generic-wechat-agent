#!/usr/bin/env python3
"""Exercise long group-action delivery through G4WService and local iLink transport."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

import smoke_wechat_digest as replay_support


REPORT_DATE = "2026-12-20"
GROUP_ID = "smoke-wechat-long-action-group"
COMMAND_SENDER_ID = "smoke-wechat-long-action-command-sender"
ACTION_ITEMS = (
    {
        "messageId": "long-action-01",
        "senderId": "smoke-wechat-long-action-sender-01",
        "marker": "SMOKE-LONG-ACTION-ALPHA-51D2",
        "task": "整理客户迁移检查表",
        "owner": "林晓",
        "deadline": "2026-12-24",
    },
    {
        "messageId": "long-action-02",
        "senderId": "smoke-wechat-long-action-sender-02",
        "marker": "SMOKE-LONG-ACTION-BRAVO-83C4",
        "task": "复核数据回滚步骤",
        "owner": "周宁",
        "deadline": "2026-12-25",
    },
    {
        "messageId": "long-action-03",
        "senderId": "smoke-wechat-long-action-sender-03",
        "marker": "SMOKE-LONG-ACTION-CHARLIE-2AE7",
        "task": "提交灰度验收记录",
        "owner": "陈可欣",
        "deadline": "2026-12-26",
    },
    {
        "messageId": "long-action-04",
        "senderId": "smoke-wechat-long-action-sender-04",
        "marker": "SMOKE-LONG-ACTION-DELTA-6BF9",
        "task": "汇总上线风险清单",
        "owner": "赵启明",
        "deadline": "2026-12-27",
    },
)
MAX_CHUNK_CHARS = 3800


def _action_text(item: dict) -> str:
    repeated_context = "背景说明：请核对版本、交接状态和风险清单，并逐项记录检查结果，确保后续同事可以复核。" * 11
    return (
        f"{item['marker']} 行动项：{item['task']}。负责人：{item['owner']}。"
        f"期限：{item['deadline']}。{repeated_context}"
    )


def _outbox_delivery(root: Path, context_token: str) -> dict:
    messages = replay_support.read_json(root / "state/outbox.json", {}).get("messages", [])
    matches = [item for item in messages if item.get("contextToken") == context_token]
    assert len(matches) == 1, f"expected one outbox delivery for {context_token}: {matches}"
    return matches[0]


def _sent_text(call: dict) -> str:
    request = call.get("request") or {}
    items = request.get("item_list")
    assert isinstance(items, list) and len(items) == 1, call
    text_item = items[0].get("text_item") if isinstance(items[0], dict) else None
    assert isinstance(text_item, dict) and isinstance(text_item.get("text"), str), call
    return text_item["text"]


def _segment_payloads(chunks: list[str]) -> list[str]:
    total = len(chunks)
    payloads = []
    for index, chunk in enumerate(chunks, start=1):
        match = re.match(r"^（第 (\d+)/(\d+) 段）\r?\n", chunk)
        assert match, f"segment {index} is missing its sequence header: {chunk[:80]!r}"
        assert (int(match.group(1)), int(match.group(2))) == (index, total), chunk[:80]
        payloads.append(chunk[match.end():])
    return payloads


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = os.environ.copy()
            repo_root = str(Path(__file__).resolve().parents[1])
            pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = repo_root if not pythonpath else f"{repo_root}{os.pathsep}{pythonpath}"
            process = subprocess.Popen(
                [sys.executable, "-u", str(Path(replay_support.__file__).resolve()),
                 "--work-dir", str(root), "--service", base_url],
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "service startup")

            messages = [
                replay_support.raw_message(
                    item["messageId"], GROUP_ID, _action_text(item), REPORT_DATE, hour=9 + index,
                    sender_id=item["senderId"],
                )
                for index, item in enumerate(ACTION_ITEMS)
            ]
            for message in messages:
                event, delivery, _ = replay_support.send_and_wait(fixture, process, root, message)
                assert event["type"] == "wechat.user_message", event
                assert delivery.get("source") == "conductor", delivery

            command = replay_support.raw_message(
                "long-action-digest-command", GROUP_ID, f"/群摘要 {REPORT_DATE}", REPORT_DATE,
                hour=14, sender_id=COMMAND_SENDER_ID,
            )
            event, delivery, _reply, calls = replay_support.send_and_wait(
                fixture, process, root, command, include_calls=True,
            )
            assert event["type"] == "wechat.command", event
            assert delivery.get("source") == "command", delivery

            outbox_delivery = _outbox_delivery(root, command["context_token"])
            assert outbox_delivery.get("status") == "sent", outbox_delivery
            complete_reply = outbox_delivery.get("text")
            assert isinstance(complete_reply, str), outbox_delivery
            assert len(complete_reply) > MAX_CHUNK_CHARS, len(complete_reply)

            chunks = [_sent_text(call) for call in calls]
            assert len(chunks) >= 2, f"long digest was not split: {chunks}"
            assert all(0 < len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks), [len(chunk) for chunk in chunks]
            assert all(call.get("path") == "/ilink/bot/sendmessage" for call in calls), calls
            assert all(call.get("request", {}).get("to_user_id") == COMMAND_SENDER_ID for call in calls), calls
            assert all(call.get("request", {}).get("context_token") == command["context_token"] for call in calls), calls
            assert all(call.get("httpStatus") == 200 for call in calls), calls
            assert all((call.get("response") or {}).get("ret") == 0 for call in calls), calls
            payloads = _segment_payloads(chunks)
            assert "".join(payloads) == complete_reply, "protocol segments changed or omitted digest content"

            item_segment_indexes = []
            item_reply_positions = []
            for item in ACTION_ITEMS:
                source_label = (
                    f"{REPORT_DATE} {9 + ACTION_ITEMS.index(item):02d}:00:00 · {item['senderId']} · "
                    f"消息 ID：`{item['messageId']}`"
                )
                action_line = (
                    f"{item['task']}；负责人：{item['owner']}；期限：{item['deadline']}"
                )
                paired_line = f"- {action_line}（来源：{source_label}）"
                source_text = _action_text(item)
                assert complete_reply.count(paired_line) == 1, (
                    f"expected exactly one item/source pairing in complete reply: {paired_line}"
                )
                assert source_label in complete_reply, f"source evidence missing: {source_label}"
                assert source_text in complete_reply, f"full raw source message missing: {item['messageId']}"
                matching_segments = [
                    index for index, payload in enumerate(payloads)
                    if paired_line in payload and source_text in payload
                ]
                assert len(matching_segments) == 1, (
                    f"exact item/source pairing and full Chinese source evidence must share one segment: "
                    f"{item['messageId']} -> {matching_segments}"
                )
                item_segment_indexes.append(matching_segments[0])
                item_reply_positions.append(complete_reply.index(paired_line))

            assert item_segment_indexes == sorted(item_segment_indexes), item_segment_indexes
            assert item_reply_positions == sorted(item_reply_positions), item_reply_positions
            assert "群聊摘要" in complete_reply and "待办事项" in complete_reply, complete_reply[:300]

            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "date": REPORT_DATE,
                "groupId": GROUP_ID,
                "command": f"/群摘要 {REPORT_DATE}",
                "actionCount": len(ACTION_ITEMS),
                "replyChars": len(complete_reply),
                "protocolSegmentCount": len(chunks),
                "segmentLengths": [len(chunk) for chunk in chunks],
                "segmentSequenceVerified": True,
                "orderedSegmentsPreserveFullReply": True,
                "recipientAndContextTokenVerified": True,
                "actionSourceEvidenceVerified": True,
                "exactItemSourcePairingAndFullEvidenceVerified": True,
                "chineseItemsAndDigestSectionsVerified": True,
                "actionAndSourceEvidenceShareSegments": True,
                "boundary": (
                    "真实 G4WService 与微信消息轮询、群摘要命令、outbox 和发送协议路径；"
                    "会话 agent 使用确定性烟测替身，本地 iLink fixture 返回成功不证明微信平台已接收或用户端可见，"
                    "且未连接真实微信账号。"
                ),
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"Long action delivery replay failed: {error}\nService log:\n{detail}") from error
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        fixture.close()


def main() -> int:
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-long-action-", dir=temp_root) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
