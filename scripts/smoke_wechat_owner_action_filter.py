#!/usr/bin/env python3
"""Replay owner-filtered group digests through a real service and local iLink HTTP."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import smoke_wechat_digest as replay_support
from G4W.wechat.weixin_delivery import has_structural_markdown, strip_sentence_tail_chinese_full_stops


TIMEZONE_NAME = "Asia/Shanghai"
REPORT_DATE = "2026-12-17"
LONG_DATE = "2026-12-18"
COMMAND_DATE = "2026-12-20"
GROUP_ID = "smoke-wechat-owner-filter-group"
OTHER_GROUP_ID = "smoke-wechat-owner-filter-other-group"
MEMBER_A = "member-a"
MEMBER_B = "member-b"
MEMBER_C = "member-c"
MEMBER_D = "member-d"
MEMBERS = (
    (MEMBER_A, "合成成员甲"),
    (MEMBER_B, "合成成员乙"),
    (MEMBER_C, "同名合成成员"),
    (MEMBER_D, "同名合成成员"),
)
MAX_CHUNK_CHARS = 3800


@dataclass(frozen=True)
class ActionCase:
    key: str
    task: str
    owner: str
    author_id: str
    source_time: str
    deadline: str = "2026-12-22"
    expected_deadline: str = "2026-12-22"
    context: str = "这是仅用于本地回放的合成任务证据。"
    group_id: str = GROUP_ID

    @property
    def message_id(self) -> str:
        return f"owner-source-{self.key}"

    @property
    def source_text(self) -> str:
        owner_field = f"负责人：{self.owner}。" if self.owner else ""
        return (
            f"合成证据[{self.key}] 行动项：{self.task}。{owner_field}"
            f"期限：{self.deadline}。{self.context}"
        )

    def message(self) -> dict:
        message = replay_support.raw_message(
            self.message_id, self.group_id, self.source_text, self.source_time[:10],
            sender_id=self.author_id,
        )
        message["create_time_ms"] = int(datetime.fromisoformat(self.source_time).timestamp() * 1000)
        return message


ACTION_CASES = (
    ActionCase(
        key="a-id", task="整理甲的交付检查表", owner=f"ID:{MEMBER_A}", author_id=MEMBER_B,
        source_time="2026-12-17T23:50:00+08:00", deadline="明天",
        expected_deadline="明天（2026-12-18）",
    ),
    ActionCase(
        key="a-name", task="复核甲的灰度验收单", owner="合成成员甲", author_id=MEMBER_B,
        source_time="2026-12-17T10:00:00+08:00",
    ),
    ActionCase(
        key="b-id", task="提交乙的回滚记录", owner=f"ID:{MEMBER_B}", author_id=MEMBER_A,
        source_time="2026-12-17T11:00:00+08:00",
    ),
    ActionCase(
        key="b-name", task="核对乙的排班清单", owner="合成成员乙", author_id=MEMBER_A,
        source_time="2026-12-17T12:00:00+08:00",
    ),
    ActionCase(
        key="unassigned", task="等待安排的检查任务", owner="", author_id=MEMBER_A,
        source_time="2026-12-17T13:00:00+08:00",
    ),
    ActionCase(
        key="duplicate-name", task="待确认同名负责人的清单", owner="同名合成成员", author_id=MEMBER_B,
        source_time="2026-12-17T14:00:00+08:00",
    ),
    ActionCase(
        key="c-id", task="提交同名甲的明确交付", owner=f"ID:{MEMBER_C}", author_id=MEMBER_B,
        source_time="2026-12-17T15:00:00+08:00",
    ),
    ActionCase(
        key="d-id", task="提交同名乙的明确交付", owner=f"ID:{MEMBER_D}", author_id=MEMBER_A,
        source_time="2026-12-17T16:00:00+08:00",
    ),
    ActionCase(
        key="unknown-name", task="确认外部协作验收结果", owner="外部合成协作人", author_id=MEMBER_A,
        source_time="2026-12-17T17:00:00+08:00",
    ),
)
SCOPE_CASES = (
    ActionCase(
        key="other-group", task="其他群的不可见任务", owner=f"ID:{MEMBER_A}", author_id=MEMBER_B,
        source_time="2026-12-17T09:00:00+08:00", group_id=OTHER_GROUP_ID,
    ),
    ActionCase(
        key="older-date", task="日期范围外的不可见任务", owner=f"ID:{MEMBER_A}", author_id=MEMBER_B,
        source_time="2026-12-16T09:00:00+08:00",
    ),
)
LONG_CONTEXT = "合成复核背景：核对每个交接步骤、版本编号和验收状态，逐项记录检查结果并保留回查信息。" * 12
LONG_CASES = tuple(
    ActionCase(
        key=f"long-a-{index:02d}", task=f"完成甲的长清单核查第{index:02d}项",
        owner=f"ID:{MEMBER_A}", author_id=MEMBER_B,
        source_time=f"{LONG_DATE}T{8 + index:02d}:00:00+08:00",
        deadline="明天", expected_deadline="明天（2026-12-19）", context=LONG_CONTEXT,
    )
    for index in range(1, 8)
)
LONG_EXCLUDED = ActionCase(
    key="long-b-excluded", task="长清单中属于乙的不可见任务", owner=f"ID:{MEMBER_B}",
    author_id=MEMBER_A, source_time=f"{LONG_DATE}T08:00:00+08:00", context=LONG_CONTEXT,
)


def _sanitize(value, root: Path):
    if isinstance(value, dict):
        return {
            key: (
                "[已脱敏上下文]" if key in {"context_token", "contextToken"}
                else "[合成发送标识]" if key in {"client_id", "clientId"}
                else _sanitize(item, root)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize(item, root) for item in value]
    if isinstance(value, str):
        return value.replace(str(root), "[临时工作目录]").replace(
            replay_support.BOT_TOKEN, "[已脱敏凭证]",
        )
    return value


def _protocol_text(call: dict) -> str:
    items = (call.get("request") or {}).get("item_list")
    assert isinstance(items, list) and len(items) == 1, call
    assert items[0].get("type") == 1, call
    text_item = items[0].get("text_item")
    assert isinstance(text_item, dict) and isinstance(text_item.get("text"), str), call
    return text_item["text"]


def _exchange(fixture, process, root: Path, case: str, message: dict) -> tuple[str, list[str], dict]:
    event, delivery, _joined_text, calls = replay_support.send_and_wait(
        fixture, process, root, message, include_calls=True,
    )
    command = message["item_list"][0]["text_item"]["text"].startswith("/")
    assert event["type"] == ("wechat.command" if command else "wechat.user_message"), event
    expected_time = datetime.fromtimestamp(message["create_time_ms"] / 1000, timezone.utc).isoformat()
    assert event["payload"].get("receivedAt") == expected_time, event
    assert fixture.consumed_count(message["message_id"]) == 1, message
    chunks = [_protocol_text(call) for call in calls]
    assert 1 <= len(chunks) <= 10, len(chunks)
    assert all(0 < len(chunk) <= MAX_CHUNK_CHARS for chunk in chunks), [len(chunk) for chunk in chunks]
    payloads = []
    for index, chunk in enumerate(chunks, start=1):
        if len(chunks) == 1:
            payloads.append(chunk)
        else:
            header = f"（第 {index}/{len(chunks)} 段）\n"
            assert chunk.startswith(header), f"protocol segment order is incorrect: {chunk[:80]!r}"
            payloads.append(chunk[len(header):])
    sent_reply = "".join(payloads)
    expected_reply = delivery["text"]
    if not has_structural_markdown(expected_reply):
        expected_reply = strip_sentence_tail_chinese_full_stops(expected_reply)
    assert sent_reply == expected_reply, (
        "actual protocol chunks differ from the complete outbox text: "
        f"protocol={len(sent_reply)} chars {sent_reply[:160]!r}; "
        f"expected={len(expected_reply)} chars {expected_reply[:160]!r}"
    )
    assert all(call["path"] == "/ilink/bot/sendmessage" for call in calls), calls
    assert all(call["request"].get("to_user_id") == message["from_user_id"] for call in calls), calls
    assert all(call["request"].get("context_token") == message["context_token"] for call in calls), calls
    assert all(call["httpStatus"] == 200 and call["response"].get("ret") == 0 for call in calls), calls
    evidence = {
        "case": case,
        "inbound": deepcopy(message),
        "event": {key: event[key] for key in ("type", "status", "payload")},
        "outbox": {key: delivery[key] for key in ("source", "status", "text")},
        "actualSends": calls,
        "protocolAssertions": {
            "inboundConsumedOnce": True,
            "recipientAndContextMatchInbound": True,
            "orderedChunksEqualCompleteOutboxText": True,
            "http200AndRetZero": True,
            "segmentLengths": [len(chunk) for chunk in chunks],
        },
    }
    return sent_reply, payloads, _sanitize(evidence, root)


def _assert_actions(
    sent_reply: str, payloads: list[str], retained: tuple[ActionCase, ...],
    candidates: tuple[ActionCase, ...], *, filtered: bool,
) -> dict:
    task_lines = [
        line for line in sent_reply.splitlines()
        if line.startswith("- ") and "；负责人：" in line and "（来源：" in line
    ]
    assert len(task_lines) == len(retained), (len(task_lines), len(retained), task_lines)
    source_positions = []
    segment_indexes = []
    for action in sorted(retained, key=lambda item: item.source_time):
        source_time = datetime.fromisoformat(action.source_time).strftime("%Y-%m-%d %H:%M:%S")
        source = f"{source_time} · {action.author_id} · 消息 ID：`{action.message_id}`"
        owner = action.owner or "未明确标注"
        paired_line = (
            f"- {action.task}；负责人：{owner}；期限：{action.expected_deadline}"
            f"（来源：{source}）"
        )
        assert sent_reply.count(paired_line) == 1, f"missing or incorrect task/source pair: {paired_line}"
        quoted_source = "\n".join(f"  > {line}" if line else "  >" for line in action.source_text.splitlines())
        evidence_block = f"{paired_line}\n  原文证据：\n{quoted_source}"
        assert evidence_block in sent_reply, f"full original evidence is not paired with {action.message_id}"
        matching_segments = [index for index, payload in enumerate(payloads) if evidence_block in payload]
        assert len(matching_segments) == 1, (
            f"task, source metadata and full evidence must share a protocol segment: {action.message_id}"
        )
        source_positions.append(sent_reply.index(paired_line))
        segment_indexes.append(matching_segments[0])
    assert source_positions == sorted(source_positions), source_positions
    assert segment_indexes == sorted(segment_indexes), segment_indexes
    retained_keys = {action.key for action in retained}
    for action in candidates:
        if action.key not in retained_keys:
            assert action.task not in sent_reply, f"unrelated task leaked into digest: {action.key}"
            assert action.source_text not in sent_reply, f"unrelated evidence leaked into digest: {action.key}"
            assert action.message_id not in sent_reply, f"unrelated message source leaked into digest: {action.key}"
    return {
        "retainedActions": [action.key for action in retained],
        "exactTaskOwnerDeadlineAndSourcePairs": True,
        "fullOriginalEvidencePairedInSameProtocolSegment": True,
        "sourceOrderPreserved": True,
        "otherTasksAndSourceEvidenceExcluded": True,
        "ownerFilterApplied": filtered,
    }


def serve_application(root: Path, base_url: str) -> None:
    from G4W.core.config import Config

    class OwnerSmokeConfig(Config):
        def __init__(self, *args, **kwargs):
            kwargs["group_digest_timezone"] = TIMEZONE_NAME
            super().__init__(*args, **kwargs)

    with patch("G4W.core.config.Config", OwnerSmokeConfig):
        replay_support.serve_application(root, base_url)


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    exchanges = []
    assertions = []
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = os.environ.copy()
            repo_root = str(Path(__file__).resolve().parents[1])
            pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = repo_root if not pythonpath else f"{repo_root}{os.pathsep}{pythonpath}"
            process = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).resolve()), "--work-dir", str(root),
                 "--service", base_url],
                stdout=log, stderr=subprocess.STDOUT, env=environment,
            )
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "owner-filter service startup")

            for member_id, name in MEMBERS:
                profile = replay_support.raw_message(
                    f"owner-name-{member_id}", GROUP_ID, f"/name {name}", REPORT_DATE,
                    hour=8, sender_id=member_id,
                )
                reply, _payloads, evidence = _exchange(
                    fixture, process, root, f"configure-name-{member_id}", profile,
                )
                assert f"已更新 userName：{name}" in reply, reply
                exchanges.append(evidence)
                observed = replay_support.raw_message(
                    f"owner-observed-{member_id}", GROUP_ID,
                    f"合成普通群消息：{member_id}已进入本次回放，不包含任何待办分配。",
                    REPORT_DATE, hour=8, sender_id=member_id,
                )
                reply, _payloads, evidence = _exchange(
                    fixture, process, root, f"observe-member-{member_id}", observed,
                )
                assert reply == replay_support.REPLY_TEXT, reply
                exchanges.append(evidence)

            for action in ACTION_CASES + SCOPE_CASES:
                reply, _payloads, evidence = _exchange(
                    fixture, process, root, f"source-{action.key}", action.message(),
                )
                assert reply == replay_support.REPLY_TEXT, reply
                exchanges.append(evidence)

            action_by_key = {action.key: action for action in ACTION_CASES}
            command_cases = (
                ("full-digest", "", MEMBER_A, tuple(action_by_key)),
                ("self", "负责人 自己", MEMBER_A, ("a-id", "a-name")),
                ("specified-id", f"负责人 ID:{MEMBER_B}", MEMBER_A, ("b-id", "b-name")),
                ("unique-configured-name", "负责人 姓名:合成成员甲", MEMBER_A, ("a-id", "a-name")),
                ("no-matches", "负责人 ID:member-no-tasks", MEMBER_A, ()),
                ("ambiguous-name", "负责人 姓名:同名合成成员", MEMBER_A, ()),
                ("id-despite-duplicate-name", f"负责人 ID:{MEMBER_C}", MEMBER_A, ("c-id",)),
                ("self-with-duplicate-name", "负责人 自己", MEMBER_C, ("c-id",)),
                ("unknown-literal-name", "负责人 姓名:外部合成协作人", MEMBER_A, ("unknown-name",)),
            )
            for case, selector, command_sender, retained_keys in command_cases:
                dates = f"{REPORT_DATE} {REPORT_DATE}" if case == "specified-id" else REPORT_DATE
                command = replay_support.raw_message(
                    f"owner-command-{case}", GROUP_ID, f"/群摘要 {dates} {selector}".rstrip(),
                    COMMAND_DATE, hour=10, sender_id=command_sender,
                )
                reply, payloads, evidence = _exchange(fixture, process, root, case, command)
                exchanges.append(evidence)
                if case == "ambiguous-name":
                    assert "同名歧义" in reply and "ID:" in reply, reply
                    for action in ACTION_CASES + SCOPE_CASES:
                        assert action.task not in reply and action.message_id not in reply, action.key
                    assertions.append({"case": case, "ambiguityExplainedAndIdRequested": True})
                    continue
                retained = tuple(action_by_key[key] for key in retained_keys)
                result = _assert_actions(
                    reply, payloads, retained, ACTION_CASES + SCOPE_CASES, filtered=bool(selector),
                )
                if selector:
                    assert "未分配事项：1 条" in reply, reply
                if case == "no-matches":
                    assert "未找到该负责人匹配的待办事项。" in reply, reply
                    result["noMatchesExplained"] = True
                if case in {"self", "specified-id", "id-despite-duplicate-name", "self-with-duplicate-name"}:
                    assert "身份待确认：2 条" in reply, reply
                    result["uncertainNameOnlyAssignmentsNotGuessed"] = True
                if case == "unknown-literal-name":
                    assert "无法确认成员身份" in reply, reply
                    result["literalNameIdentityUncertaintyExplained"] = True
                if case == "self":
                    assert all(action.author_id != command_sender for action in retained), retained
                    assert action_by_key["b-id"].author_id == command_sender
                    assert action_by_key["unassigned"].author_id == command_sender
                    result["messageAuthorNeverTreatedAsOwner"] = True
                    result["relativeDeadlineBasedOnSourceNotCommandTime"] = True
                    result["unassignedCountedButNotAssignedToSelf"] = True
                assertions.append({"case": case, **result})

            for action in (LONG_EXCLUDED,) + LONG_CASES:
                reply, _payloads, evidence = _exchange(
                    fixture, process, root, f"source-{action.key}", action.message(),
                )
                assert reply == replay_support.REPLY_TEXT, reply
                exchanges.append(evidence)
            long_command = replay_support.raw_message(
                "owner-command-long-filter", GROUP_ID, f"/群摘要 {LONG_DATE} 负责人 自己",
                COMMAND_DATE, hour=11, sender_id=MEMBER_A,
            )
            reply, payloads, evidence = _exchange(
                fixture, process, root, "long-filtered-delivery", long_command,
            )
            exchanges.append(evidence)
            assert len(reply) > MAX_CHUNK_CHARS and len(payloads) >= 2, len(reply)
            long_assertions = _assert_actions(
                reply, payloads, LONG_CASES, ACTION_CASES + SCOPE_CASES + (LONG_EXCLUDED,) + LONG_CASES,
                filtered=True,
            )
            assertions.append({
                "case": "long-filtered-delivery", **long_assertions,
                "replyChars": len(reply), "protocolSegments": len(payloads),
                "relativeDeadlineBasedOnEachSourceTime": True,
            })

            protocol = replay_support.read_json_lines(root / "protocol.jsonl")
            getupdates_count = sum(entry["path"] == "/ilink/bot/getupdates" for entry in protocol)
            sendmessage_count = sum(entry["path"] == "/ilink/bot/sendmessage" for entry in protocol)
            assert getupdates_count >= len(exchanges), getupdates_count
            assert sendmessage_count == sum(len(entry["actualSends"]) for entry in exchanges), sendmessage_count
            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0, process.returncode
            assert (root / "stopped").exists(), "service did not shut down cleanly"
            return {
                "command": "python3 scripts/smoke_wechat_owner_action_filter.py",
                "exitCode": 0,
                "timezone": TIMEZONE_NAME,
                "members": [{"senderId": member_id, "configuredName": name} for member_id, name in MEMBERS],
                "nameConfigurationSource": "formal /name commands followed by ordinary group messages",
                "getupdatesRequests": getupdates_count,
                "sendmessageRequests": sendmessage_count,
                "serviceExitedCleanly": True,
                "assertions": assertions,
                "exchanges": exchanges,
                "sanitization": (
                    "All identities and messages are synthetic. Context tokens, generated send identifiers, "
                    "temporary paths and fixture credentials are redacted; source text is otherwise preserved."
                ),
                "verificationBoundary": (
                    "Local synthetic iLink getupdates -> real G4WService.run -> command router -> "
                    "group digest -> outbox -> WeixinChannel sendmessage. Ordinary messages use a "
                    "deterministic agent substitute. No real WeChat account or platform was contacted. "
                    "Local HTTP 200 / ret=0 does not prove platform acceptance or user-visible delivery."
                ),
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(_sanitize(f"Owner-filter replay failed: {error}\nService log:\n{detail}", root)) from error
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-output", type=Path, help="write sanitized replay evidence as JSON")
    parser.add_argument("--work-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--service", metavar="BASE_URL", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.service:
        if args.work_dir is None:
            parser.error("internal --service mode requires --work-dir")
        serve_application(args.work_dir, args.service)
        return 0
    if args.work_dir is not None:
        parser.error("--work-dir is reserved for the internal service subprocess")
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    evidence_path = args.evidence_output.resolve() if args.evidence_output is not None else None
    if evidence_path is not None:
        try:
            evidence_path.relative_to(temp_root.resolve())
        except ValueError:
            parser.error("--evidence-output must be inside TMPDIR")
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-owner-filter-", dir=temp_root) as work_dir:
        evidence = replay(Path(work_dir))
    rendered = json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
    if evidence_path is not None:
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
