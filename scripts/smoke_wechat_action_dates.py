#!/usr/bin/env python3
"""通过真实应用进程与本地 iLink fixture 验证群行动项日期及实际发送回复。"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
from unittest.mock import patch

import smoke_wechat_digest as replay_support
import smoke_wechat_long_action_delivery as long_delivery


TIMEZONE_NAME = "Asia/Shanghai"
GROUP_ID = "smoke-wechat-action-date-group"
COMMAND_SENDER_ID = "smoke-wechat-action-date-command-sender"
COMMAND_ID = "action-date-digest-command"
COMMAND_TIME = "2026-02-02T00:05:00+08:00"
DIGEST_COMMAND = "/群摘要 2026-01-31 2026-02-01"
MAX_CHUNK_CHARS = 3800
ACTION_CASES = (
    {
        "case": "跨月的明天交付",
        "messageId": "action-date-month-end",
        "sourceTime": "2026-01-31T23:50:00+08:00",
        "task": "完成月末交付",
        "owner": "合成成员甲",
        "deadline": "明天交付",
        "expectedDate": "2026-02-01",
    },
    {
        "case": "历史消息午夜前的今天",
        "messageId": "action-date-before-midnight",
        "sourceTime": "2026-01-31T23:59:00+08:00",
        "task": "提交午夜前检查表",
        "owner": "合成成员乙",
        "deadline": "今天",
        "expectedDate": "2026-01-31",
    },
    {
        "case": "历史消息午夜后的今天",
        "messageId": "action-date-after-midnight",
        "sourceTime": "2026-02-01T00:01:00+08:00",
        "task": "复核午夜后验收单",
        "owner": "合成成员丙",
        "deadline": "今天",
        "expectedDate": "2026-02-01",
    },
    {
        "case": "明确日期时间不改写",
        "messageId": "action-date-explicit",
        "sourceTime": "2026-02-01T09:00:00+08:00",
        "task": "提交明确日期的报告",
        "owner": "合成成员丁",
        "deadline": "2026-02-05 18:30",
    },
    {
        "case": "模糊日期保持不确定",
        "messageId": "action-date-ambiguous",
        "sourceTime": "2026-02-01T09:15:00+08:00",
        "task": "安排后续复盘",
        "owner": "合成成员戊",
        "deadline": "下周找时间",
        "uncertain": True,
    },
    {
        "case": "缺失消息时间不使用处理时间",
        "messageId": "action-date-missing-time",
        "sourceTime": None,
        "task": "补充缺失时间的交付说明",
        "owner": "合成成员己",
        "deadline": "明天交付",
        "uncertain": True,
    },
    {
        "case": "无效消息时间不使用处理时间",
        "messageId": "action-date-invalid-time",
        "sourceTime": None,
        "rawCreateTime": "invalid-synthetic-timestamp",
        "task": "补充无效时间的验收说明",
        "owner": "合成成员庚",
        "deadline": "明天交付",
        "uncertain": True,
    },
)
REDACTIONS = {
    GROUP_ID: "合成群组-日期验证",
    COMMAND_SENDER_ID: "合成成员-命令",
    COMMAND_ID: "合成消息-命令",
    replay_support.BOT_TOKEN: "[已脱敏凭证]",
    long_delivery.GROUP_ID: "合成群组-长回复验证",
    long_delivery.COMMAND_SENDER_ID: "合成成员-长回复命令",
}
for case_index, action_case in enumerate(ACTION_CASES, start=1):
    REDACTIONS[action_case["messageId"]] = f"合成消息-{case_index:02d}"
    REDACTIONS[f"smoke-wechat-action-date-sender-{case_index:02d}"] = f"合成成员-{case_index:02d}"


def _redact(text: str) -> str:
    text = re.sub(r"(?m)^📄 Markdown 导出路径：[^\n]*(?:\n|$)", "", text)
    for original, replacement in sorted(REDACTIONS.items(), key=lambda item: len(item[0]), reverse=True):
        text = text.replace(original, replacement)
    text = re.sub(r"smoke-wechat-long-action-sender-(\d+)", r"合成成员-长回复-\1", text)
    return text


def _redacted_input(message: dict) -> dict:
    redacted = deepcopy(message)
    redacted["context_token"] = "[已脱敏上下文]"
    return json.loads(_redact(json.dumps(redacted, ensure_ascii=False)))


def _source_text(case: dict) -> str:
    return f"行动项：{case['task']}。负责人：{case['owner']}。期限：{case['deadline']}。"


def _source_message(case: dict, index: int) -> dict:
    message = replay_support.raw_message(
        case["messageId"], GROUP_ID, _source_text(case), "2026-01-31",
        sender_id=f"smoke-wechat-action-date-sender-{index:02d}",
    )
    if case["sourceTime"] is None:
        message.pop("create_time_ms")
    else:
        message["create_time_ms"] = int(datetime.fromisoformat(case["sourceTime"]).timestamp() * 1000)
    if "rawCreateTime" in case:
        message["create_time_ms"] = case["rawCreateTime"]
    return message


def _protocol_text(call: dict) -> str:
    items = (call.get("request") or {}).get("item_list")
    assert isinstance(items, list) and len(items) == 1, call
    text_item = items[0].get("text_item") if isinstance(items[0], dict) else None
    assert isinstance(text_item, dict) and isinstance(text_item.get("text"), str), call
    return text_item["text"]


def _exchange(fixture, process, root: Path, message: dict) -> tuple[dict, str, dict]:
    event, delivery, _joined_text, calls = replay_support.send_and_wait(
        fixture, process, root, message, include_calls=True,
    )
    chunks = [_protocol_text(call) for call in calls]
    assert all(0 < len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks), [len(chunk) for chunk in chunks]
    payloads = []
    for index, chunk in enumerate(chunks, start=1):
        if len(chunks) == 1:
            payloads.append(chunk)
        else:
            header = f"（第 {index}/{len(chunks)} 段）\n"
            assert chunk.startswith(header), f"实际发送分段序号错误：{chunk[:80]!r}"
            payloads.append(chunk[len(header):])
    sent_reply = "".join(payloads)
    assert sent_reply == delivery["text"], "实际发送段落与完整 outbox 回复不一致"
    assert all(call.get("path") == "/ilink/bot/sendmessage" for call in calls), calls
    assert all(call["request"].get("context_token") == message["context_token"] for call in calls), calls
    return event, sent_reply, {
        "原始输入": _redacted_input(message),
        "事件类型": event["type"],
        "事件状态": event["status"],
        "发送状态": delivery["status"],
        "实际发送": [
            {
                "接口": call["path"],
                "接收者": _redact(call["request"]["to_user_id"]),
                "上下文": "[已脱敏上下文]",
                "HTTP状态": call["httpStatus"],
                "协议返回码": call["response"]["ret"],
                "正文": _redact(chunk),
            }
            for call, chunk in zip(calls, chunks, strict=True)
        ],
    }


def _assert_action(case: dict, index: int, sent_reply: str, timezone_name: str) -> dict:
    prefix = f"- {case['task']}；负责人：{case['owner']}；期限："
    matches = [line for line in sent_reply.splitlines() if line.startswith(prefix)]
    assert len(matches) == 1, f"行动项及负责人未唯一配对：{case['case']} -> {matches}"
    deadline, separator, source = matches[0][len(prefix):].partition("（来源：")
    assert separator, f"行动项缺少来源：{matches[0]}"
    assert f"消息 ID：`{case['messageId']}`" in source, source
    assert f"smoke-wechat-action-date-sender-{index:02d}" in source, source
    assert _source_text(case) in sent_reply, f"原文证据被改写或丢失：{case['case']}"
    if case["sourceTime"]:
        source_time = datetime.fromisoformat(case["sourceTime"])
        assert source_time.strftime("%Y-%m-%d %H:%M:%S") in source, source
    if case.get("uncertain") or (case.get("expectedDate") and timezone_name != TIMEZONE_NAME):
        assert case["deadline"] in deadline and "日期不确定" in deadline, deadline
        assert not re.search(r"\d{4}-\d{2}-\d{2}", deadline), f"不确定期限被补成具体日期：{deadline}"
    elif case.get("expectedDate"):
        expected = f"{case['deadline']}（{case['expectedDate']}）"
        assert deadline == expected, f"相对日期未按原消息时间解析：{deadline!r} != {expected!r}"
    else:
        assert deadline == case["deadline"], f"明确日期被改写：{deadline}"
    return {"场景": case["case"], "通过": True, "实际行动项": _redact(matches[0])}


def serve_application(root: Path, base_url: str, timezone_name: str) -> None:
    from G4W.core.config import Config

    class DateSmokeConfig(Config):
        def __init__(self, *args, **kwargs):
            kwargs["group_digest_timezone"] = timezone_name
            super().__init__(*args, **kwargs)

    with patch("G4W.core.config.Config", DateSmokeConfig):
        replay_support.serve_application(root, base_url)


def replay_dates(root: Path, timezone_name: str, cases: tuple[dict, ...]) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    processed_at = datetime.now(timezone.utc)
    try:
        assert processed_at > datetime.fromisoformat(COMMAND_TIME), "烟测应在固定历史命令时间之后执行"
        with log_path.open("w", encoding="utf-8") as log:
            environment = os.environ.copy()
            repo_root = str(Path(__file__).resolve().parents[1])
            pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = repo_root if not pythonpath else f"{repo_root}{os.pathsep}{pythonpath}"
            process = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).resolve()), "--work-dir", str(root),
                 "--service", base_url, "--timezone", timezone_name],
                stdout=log, stderr=subprocess.STDOUT, env=environment,
            )
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "日期烟测服务启动")
            exchanges = []
            for index, case in enumerate(cases, start=1):
                message = _source_message(case, index)
                event, _reply, evidence = _exchange(fixture, process, root, message)
                assert event["type"] == "wechat.user_message", event
                expected_time = (
                    datetime.fromisoformat(case["sourceTime"]).astimezone(timezone.utc).isoformat()
                    if case["sourceTime"] else ""
                )
                assert event["payload"].get("receivedAt") == expected_time, event["payload"]
                exchanges.append(evidence)

            command = replay_support.raw_message(
                COMMAND_ID, GROUP_ID, DIGEST_COMMAND, "2026-02-02", sender_id=COMMAND_SENDER_ID,
            )
            command["create_time_ms"] = int(datetime.fromisoformat(COMMAND_TIME).timestamp() * 1000)
            event, sent_reply, evidence = _exchange(fixture, process, root, command)
            assert event["type"] == "wechat.command", event
            expected_command_time = datetime.fromisoformat(COMMAND_TIME).astimezone(timezone.utc).isoformat()
            assert event["payload"].get("receivedAt") == expected_command_time, event["payload"]
            exchanges.append(evidence)
            assertions = [
                _assert_action(case, index, sent_reply, timezone_name)
                for index, case in enumerate(cases, start=1)
            ]
            if any(case["sourceTime"] is None for case in cases):
                assert re.search(r"(无法|不能|不确定)[^。\n]{0,40}(所选日期|日期范围)", sent_reply), (
                    "缺失时间的消息应保留，并说明无法判断是否在所选日期范围"
                )
            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "配置时区": timezone_name or "[未配置]",
                "实际处理时间UTC": processed_at.isoformat(),
                "固定历史命令时间": COMMAND_TIME,
                "逐项断言": assertions,
                "输入与实际发送证据": exchanges,
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(_redact(f"行动项日期烟测失败：{error}\n服务日志：\n{detail}")) from error
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        fixture.close()


def replay(root: Path) -> dict:
    dated = replay_dates(root / "dated", TIMEZONE_NAME, ACTION_CASES)
    missing_timezone = replay_dates(root / "missing-timezone", "", ACTION_CASES[:1])
    invalid_timezone = replay_dates(root / "invalid-timezone", "Invalid/Synthetic_Zone", ACTION_CASES[:1])
    long_root = root / "long-delivery"
    long_result = long_delivery.replay(long_root)
    long_chunks = [
        _protocol_text({"request": entry["body"]["msg"]})
        for entry in replay_support.read_json_lines(long_root / "protocol.jsonl")
        if entry.get("path") == "/ilink/bot/sendmessage"
        and entry.get("body", {}).get("msg", {}).get("context_token") == "context-long-action-digest-command"
    ]
    assert len(long_chunks) == long_result["protocolSegmentCount"], "长回复发送证据不完整"
    return {
        "日期与来源时间验证": dated,
        "未配置时区验证": missing_timezone,
        "无效时区验证": invalid_timezone,
        "长回复回归": {
            "行动项数": long_result["actionCount"],
            "完整回复字数": long_result["replyChars"],
            "实际发送分段数": long_result["protocolSegmentCount"],
            "分段长度": long_result["segmentLengths"],
            "分段顺序和完整正文已校验": long_result["orderedSegmentsPreserveFullReply"],
            "行动项与完整原文证据同段已校验": long_result["exactItemSourcePairingAndFullEvidenceVerified"],
            "实际发送回复": [_redact(chunk) for chunk in long_chunks],
        },
        "验证边界": (
            "已通过正式 getupdates → G4WService → /群摘要 → outbox → sendmessage 路径；"
            "普通消息的会话 agent 为确定性替身，iLink 为本地合成传输 fixture。"
            "未连接真实微信账号；本地 HTTP 200 / ret=0 不证明微信平台已接收或用户端可见，"
            "本结果不属于真实微信验收。原始输入中的身份、上下文凭证和导出路径已脱敏。"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--service", metavar="BASE_URL")
    parser.add_argument("--timezone", default=TIMEZONE_NAME)
    args = parser.parse_args()
    if args.service:
        if args.work_dir is None:
            parser.error("--service 模式必须同时提供 --work-dir")
        serve_application(args.work_dir, args.service, args.timezone)
        return 0
    if args.work_dir:
        print(json.dumps(replay(args.work_dir), ensure_ascii=False, indent=2))
        return 0
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-action-dates-", dir=temp_root) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
