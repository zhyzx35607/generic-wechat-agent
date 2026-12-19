"""通过真实 G4WService 与本地 iLink 协议端验证微信对话整理。"""

from __future__ import annotations

import argparse
import json
import os
import shlex
from datetime import datetime, timedelta
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

import smoke_wechat_digest as replay_support


SHANGHAI = ZoneInfo("Asia/Shanghai")
REPORT_DATE = (datetime.now(SHANGHAI).date() - timedelta(days=1)).isoformat()
OLDER_DATE = (datetime.fromisoformat(REPORT_DATE).date() - timedelta(days=1)).isoformat()
EMPTY_DATE = (datetime.fromisoformat(REPORT_DATE).date() - timedelta(days=3650)).isoformat()
ADJACENT_SENDER_ID = f"{replay_support.SENDER_ID}-adjacent"
TOPIC_MARKER = "SMOKE-CHAT-DIGEST-TOPIC-2F91"
TODO_MARKER = "SMOKE-CHAT-DIGEST-TODO-8B43"
OLDER_MARKER = "SMOKE-CHAT-DIGEST-OLDER-5D77"
ADJACENT_MARKER = "SMOKE-CHAT-DIGEST-ADJACENT-4C16"
TOPIC_TEXT = "客户迁移计划采用分阶段推进，且需要保留回滚方案。"
TODO_TEXT = "请整理迁移检查表，并在明天联系客户确认切换窗口。"


def replay(
    root: Path,
    evidence_output: Path | None = None,
    *,
    command: str = "python scripts/smoke_wechat_chat_digest.py",
    exit_code: int = 0,
) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    exchanges = []
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = os.environ.copy()
            repo_root = str(Path(__file__).resolve().parents[1])
            pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = repo_root if not pythonpath else f"{repo_root}{os.pathsep}{pythonpath}"
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    str(Path(replay_support.__file__).resolve()),
                    "--work-dir",
                    str(root),
                    "--service",
                    base_url,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "service startup")

            received_messages = [
                ("older-message", replay_support.raw_message(
                    "chat-digest-older-message",
                    "",
                    f"{OLDER_MARKER} 昨天讨论的客户合同背景，仅用于验证指定范围过滤。",
                    OLDER_DATE,
                )),
                ("topic-message", replay_support.raw_message(
                    "chat-digest-topic-message",
                    "",
                    f"{TOPIC_MARKER} {TOPIC_TEXT}",
                    REPORT_DATE,
                    hour=11,
                )),
                ("adjacent-message", replay_support.raw_message(
                    "chat-digest-adjacent-message",
                    "",
                    f"{ADJACENT_MARKER} 仓库盘点安排在周五下午，清单由值班同事准备。",
                    REPORT_DATE,
                    hour=11,
                    sender_id=ADJACENT_SENDER_ID,
                )),
                ("todo-message", replay_support.raw_message(
                    "chat-digest-todo-message",
                    "",
                    f"{TODO_MARKER} {TODO_TEXT}",
                    REPORT_DATE,
                    hour=12,
                )),
            ]
            for index, (case, message) in enumerate(received_messages, start=1):
                event, delivery, reply, calls = replay_support.send_and_wait(
                    fixture, process, root, message, include_calls=True,
                )
                assert event["type"] == "wechat.user_message", event
                assert delivery.get("source") == "conductor", delivery
                exchanges.append(replay_support.exchange_evidence(case, event, delivery, reply, calls, index))

            default_command = replay_support.raw_message(
                "chat-digest-default-command", "", "/对话整理", REPORT_DATE, hour=13,
            )
            default_event, default_delivery, default_reply, default_calls = replay_support.send_and_wait(
                fixture, process, root, default_command, include_calls=True,
            )
            exchanges.append(replay_support.exchange_evidence(
                "default-command", default_event, default_delivery, default_reply, default_calls, 5,
            ))
            assert default_event["type"] == "wechat.command", default_event
            assert default_delivery.get("source") == "command", default_delivery
            for expected in (
                "范围：最近50条；实际6条",
                "【主题要点】",
                "【待办线索（原文提出）】",
                TOPIC_MARKER,
                TOPIC_TEXT.rstrip("。"),
                TODO_MARKER,
                TODO_TEXT.rstrip("。"),
                OLDER_MARKER,
            ):
                assert expected in default_reply, f"default digest omitted {expected!r}: {default_reply}"
            assert ADJACENT_MARKER not in default_reply, "default digest included another sender's messages"

            adjacent_command = replay_support.raw_message(
                "chat-digest-adjacent-command", "", f"/对话整理 {REPORT_DATE}", REPORT_DATE,
                hour=13, sender_id=ADJACENT_SENDER_ID,
            )
            adjacent_event, adjacent_delivery, adjacent_reply, adjacent_calls = replay_support.send_and_wait(
                fixture, process, root, adjacent_command, include_calls=True,
            )
            exchanges.append(replay_support.exchange_evidence(
                "adjacent-sender-command", adjacent_event, adjacent_delivery, adjacent_reply, adjacent_calls, 6,
            ))
            assert adjacent_event["type"] == "wechat.command", adjacent_event
            assert adjacent_delivery.get("source") == "command", adjacent_delivery
            assert f"范围：{REPORT_DATE}；实际1条" in adjacent_reply, adjacent_reply
            assert ADJACENT_MARKER in adjacent_reply, adjacent_reply
            for excluded in (TOPIC_MARKER, TODO_MARKER, OLDER_MARKER):
                assert excluded not in adjacent_reply, f"adjacent digest included {excluded!r}: {adjacent_reply}"

            selected_command = replay_support.raw_message(
                "chat-digest-selected-command", "", f"/对话整理 {REPORT_DATE}", REPORT_DATE, hour=14,
            )
            selected_event, selected_delivery, selected_reply, selected_calls = replay_support.send_and_wait(
                fixture, process, root, selected_command, include_calls=True,
            )
            exchanges.append(replay_support.exchange_evidence(
                "selected-date-command", selected_event, selected_delivery, selected_reply, selected_calls, 7,
            ))
            assert selected_event["type"] == "wechat.command", selected_event
            assert selected_delivery.get("source") == "command", selected_delivery
            assert f"范围：{REPORT_DATE}；实际2条" in selected_reply, selected_reply
            for expected in (
                "【主题要点】",
                "【待办线索（原文提出）】",
                TOPIC_MARKER,
                TOPIC_TEXT.rstrip("。"),
                TODO_MARKER,
                TODO_TEXT.rstrip("。"),
            ):
                assert expected in selected_reply, f"selected digest omitted {expected!r}: {selected_reply}"
            assert OLDER_MARKER not in selected_reply
            assert ADJACENT_MARKER not in selected_reply, "selected digest included another sender's messages"

            insufficient_command = replay_support.raw_message(
                "chat-digest-insufficient-command", "", "/对话整理 最近1条", REPORT_DATE, hour=15,
            )
            insufficient_event, insufficient_delivery, insufficient_reply, insufficient_calls = replay_support.send_and_wait(
                fixture, process, root, insufficient_command, include_calls=True,
            )
            exchanges.append(replay_support.exchange_evidence(
                "insufficient-range-command", insufficient_event, insufficient_delivery,
                insufficient_reply, insufficient_calls, 8,
            ))
            assert insufficient_event["type"] == "wechat.command", insufficient_event
            assert insufficient_delivery.get("source") == "command", insufficient_delivery
            assert "未找到足够可整理内容" in insufficient_reply, insufficient_reply

            empty_range_command = replay_support.raw_message(
                "chat-digest-empty-range-command", "", f"/对话整理 {EMPTY_DATE}", REPORT_DATE, hour=16,
            )
            empty_range_event, empty_range_delivery, empty_range_reply, empty_range_calls = replay_support.send_and_wait(
                fixture, process, root, empty_range_command, include_calls=True,
            )
            exchanges.append(replay_support.exchange_evidence(
                "empty-range-command", empty_range_event, empty_range_delivery,
                empty_range_reply, empty_range_calls, 9,
            ))
            assert empty_range_event["type"] == "wechat.command", empty_range_event
            assert empty_range_delivery.get("source") == "command", empty_range_delivery
            assert "所选范围内没有可整理消息" in empty_range_reply, empty_range_reply
            assert not fixture.errors, fixture.errors

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            if evidence_output is not None:
                evidence_output.parent.mkdir(parents=True, exist_ok=True)
                evidence_output.write_text(json.dumps({
                    "schemaVersion": 1,
                    "execution": "actual local replay through G4WService and the iLink fixture",
                    "command": command,
                    "exitCode": exit_code,
                    "boundary": "synthetic offline messages; no online model or real WeChat account",
                    "receivedEventCount": len(exchanges),
                    "receivedEvents": [item["receivedEvent"] for item in exchanges],
                    "organizationResults": [
                        {
                            "case": item["case"],
                            "deliveryStatus": item["delivery"]["status"],
                            "source": item["delivery"]["source"],
                            "result": item["delivery"]["text"],
                        }
                        for item in exchanges if item["case"].endswith("command")
                    ],
                    "sendSuccessAssertions": [
                        {"case": item["case"], **item["sendSuccessAssertions"]}
                        for item in exchanges
                    ],
                    "actualProtocolSendCalls": [
                        {"case": item["case"], **call}
                        for item in exchanges for call in item["sendCalls"]
                    ],
                }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return {
                "command": command,
                "exitCode": exit_code,
                "commands": [
                    "/对话整理",
                    f"/对话整理 {REPORT_DATE}",
                    "/对话整理 最近1条",
                    f"/对话整理 {EMPTY_DATE}",
                ],
                "defaultReply": default_reply,
                "selectedReply": selected_reply,
                "adjacentReply": adjacent_reply,
                "insufficientReply": insufficient_reply,
                "emptyRangeReply": empty_range_reply,
                "receivedMessages": len(received_messages),
                "boundary": "真实 G4WService/iLink 入站、命令分发、会话记录读取和协议发件箱；固定离线普通回复，不调用在线模型或真实微信账号。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"WeChat chat digest replay failed: {error}\nService log:\n{detail}") from error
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
    parser.add_argument("--evidence-output", type=Path)
    args = parser.parse_args()
    command = shlex.join(["python", *sys.argv])
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-chat-digest-") as temporary_directory:
        result = replay(Path(temporary_directory), args.evidence_output, command=command, exit_code=0)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
