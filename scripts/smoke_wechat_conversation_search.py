"""通过真实 G4WService 与本地 iLink 协议端验证一对一会话查找。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

import smoke_wechat_digest as replay_support


SENDER_A = "smoke-wechat-search-user-a"
SENDER_B = "smoke-wechat-search-user-b"
SEARCH_TERM = "会议"
A_OLDER_MARKER = "SMOKE-CONVERSATION-SEARCH-A-OLDER-31D9"
A_NEWER_MARKER = "SMOKE-CONVERSATION-SEARCH-A-NEWER-76B2"
B_MARKER = "SMOKE-CONVERSATION-SEARCH-B-ISOLATED-4F08"
A_OLDER_LINK = "https://example.com/会议/方案?from=微信"
A_NEWER_LINK = "https://example.com/会议/纪要"
NO_MATCH_TERM = "不存在的离线检索词"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def protocol_text(calls: list[dict], sender_id: str, context_token: str) -> str:
    assert calls, "command did not produce an iLink sendmessage request"
    texts = []
    for call in calls:
        assert call.get("path") == "/ilink/bot/sendmessage", call
        request = call.get("request") or {}
        assert request.get("to_user_id") == sender_id, request
        assert request.get("context_token") == context_token, request
        assert call.get("httpStatus") == 200, call
        assert (call.get("response") or {}).get("ret") == 0, call
        texts.extend(
            str((item.get("text_item") or {}).get("text") or "")
            for item in request.get("item_list") or []
            if item.get("type") == 1
        )
    sent_text = "".join(text for text in texts if text)
    assert sent_text.strip(), calls
    return sent_text


def with_message_minute(message: dict, minute: int) -> dict:
    timestamp = datetime.fromtimestamp(message["create_time_ms"] / 1000, SHANGHAI)
    message["create_time_ms"] = int(timestamp.replace(minute=minute).timestamp() * 1000)
    return message


def outbound_record(call: dict, message_by_context: dict[str, dict]) -> dict:
    request = call.get("request") or {}
    context_token = str(request.get("context_token") or "")
    source = message_by_context.get(context_token, {})
    sent_texts = [
        str((item.get("text_item") or {}).get("text") or "")
        for item in request.get("item_list") or []
        if item.get("type") == 1
    ]
    return {
        "对应输入": source.get("message_id", "未知合成消息"),
        "路径": call.get("path"),
        "接收方": request.get("to_user_id"),
        "上下文令牌": "[合成令牌已脱敏]",
        "实际发送文本": "\n".join(text for text in sent_texts if text),
        "HTTP 状态": call.get("httpStatus"),
        "协议响应": call.get("response"),
    }


def replay(root: Path, *, include_context: bool = False) -> dict:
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

            messages = [
                with_message_minute(replay_support.raw_message(
                    "conversation-search-a-older",
                    "",
                    f"{A_OLDER_MARKER}：中文关键词「{SEARCH_TERM}」讨论安排，方案链接 {A_OLDER_LINK}，会议时间 09:15。",
                    "2026-12-17",
                    hour=9,
                    sender_id=SENDER_A,
                ), 15),
                with_message_minute(replay_support.raw_message(
                    "conversation-search-a-newer",
                    "",
                    f"{A_NEWER_MARKER}：{SEARCH_TERM} 最新会议安排，记录链接 {A_NEWER_LINK}，确认时间 14:35。",
                    "2026-12-18",
                    hour=14,
                    sender_id=SENDER_A,
                ), 35),
                replay_support.raw_message(
                    "conversation-search-b-only",
                    "",
                    f"{B_MARKER}：{SEARCH_TERM} 只存在于另一个一对一会话。",
                    "2026-12-18",
                    hour=10,
                    sender_id=SENDER_B,
                ),
            ]
            for message in messages:
                event, delivery, _ = replay_support.send_and_wait(fixture, process, root, message)
                assert event.get("type") == "wechat.user_message", event
                assert delivery.get("source") == "conductor", delivery

            command_a = replay_support.raw_message(
                "conversation-search-a-command",
                "",
                f"/查找 {SEARCH_TERM}",
                "2026-12-19",
                hour=9,
                sender_id=SENDER_A,
            )
            event_a, delivery_a, _, calls_a = replay_support.send_and_wait(
                fixture, process, root, command_a, include_calls=True,
            )
            assert event_a.get("type") == "wechat.command", event_a
            assert delivery_a.get("source") == "command", delivery_a
            reply_a = protocol_text(calls_a, SENDER_A, command_a["context_token"])
            assert "匹配消息：2 条" in reply_a, reply_a
            assert A_NEWER_MARKER in reply_a and A_OLDER_MARKER in reply_a, reply_a
            assert reply_a.index(A_NEWER_MARKER) < reply_a.index(A_OLDER_MARKER), reply_a
            assert "[2026-12-18 14:35:00]" in reply_a, reply_a
            assert "[2026-12-17 09:15:00]" in reply_a, reply_a
            assert A_NEWER_LINK in reply_a and A_OLDER_LINK in reply_a, reply_a
            assert "确认时间 14:35" in reply_a and "会议时间 09:15" in reply_a, reply_a
            assert B_MARKER not in reply_a, reply_a
            assert f"/查找 {SEARCH_TERM}" not in reply_a, reply_a

            additional_commands = []
            if include_context:
                context_before_search_b = replay_support.raw_message(
                    "conversation-context-b-before-search",
                    "",
                    "/上下文 1",
                    "2026-12-19",
                    hour=9,
                    sender_id=SENDER_B,
                )
                event_context_before_b, delivery_context_before_b, _, calls_context_before_b = (
                    replay_support.send_and_wait(
                        fixture, process, root, context_before_search_b, include_calls=True,
                    )
                )
                assert event_context_before_b.get("type") == "wechat.command", event_context_before_b
                assert delivery_context_before_b.get("source") == "command", delivery_context_before_b
                reply_context_before_b = protocol_text(
                    calls_context_before_b, SENDER_B, context_before_search_b["context_token"],
                )
                assert "当前会话没有最近查找结果" in reply_context_before_b, reply_context_before_b
                assert A_NEWER_MARKER not in reply_context_before_b, reply_context_before_b
                additional_commands.append(context_before_search_b)

                context_a_command = replay_support.raw_message(
                    "conversation-context-a-command",
                    "",
                    "/上下文 1",
                    "2026-12-19",
                    hour=9,
                    sender_id=SENDER_A,
                )
                event_context_a, delivery_context_a, _, calls_context_a = replay_support.send_and_wait(
                    fixture, process, root, context_a_command, include_calls=True,
                )
                assert event_context_a.get("type") == "wechat.command", event_context_a
                assert delivery_context_a.get("source") == "command", delivery_context_a
                reply_context_a = protocol_text(
                    calls_context_a, SENDER_A, context_a_command["context_token"],
                )
                assert "当前会话查找结果 [1] 的上下文" in reply_context_a, reply_context_a
                assert "前后各 2 条" in reply_context_a, reply_context_a
                assert "[命中]" in reply_context_a and A_NEWER_MARKER in reply_context_a, reply_context_a
                assert "[前文]" in reply_context_a and A_OLDER_MARKER in reply_context_a, reply_context_a
                assert B_MARKER not in reply_context_a, reply_context_a
                assert "/查找" not in reply_context_a, reply_context_a
                additional_commands.append(context_a_command)

            repeat_command = replay_support.raw_message(
                "conversation-search-a-repeat-command",
                "",
                f"/查找 {SEARCH_TERM}",
                "2026-12-19",
                hour=9,
                sender_id=SENDER_A,
            )
            event_repeat, delivery_repeat, _, calls_repeat = replay_support.send_and_wait(
                fixture, process, root, repeat_command, include_calls=True,
            )
            assert event_repeat.get("type") == "wechat.command", event_repeat
            assert delivery_repeat.get("source") == "command", delivery_repeat
            reply_repeat = protocol_text(calls_repeat, SENDER_A, repeat_command["context_token"])
            assert "匹配消息：2 条" in reply_repeat, reply_repeat
            assert A_NEWER_MARKER in reply_repeat and A_OLDER_MARKER in reply_repeat, reply_repeat
            assert f"/查找 {SEARCH_TERM}" not in reply_repeat, reply_repeat

            command_b = replay_support.raw_message(
                "conversation-search-b-command",
                "",
                f"/查找 {SEARCH_TERM}",
                "2026-12-19",
                hour=10,
                sender_id=SENDER_B,
            )
            event_b, delivery_b, _, calls_b = replay_support.send_and_wait(
                fixture, process, root, command_b, include_calls=True,
            )
            assert event_b.get("type") == "wechat.command", event_b
            assert delivery_b.get("source") == "command", delivery_b
            reply_b = protocol_text(calls_b, SENDER_B, command_b["context_token"])
            assert "匹配消息：1 条" in reply_b, reply_b
            assert B_MARKER in reply_b, reply_b
            assert A_NEWER_MARKER not in reply_b and A_OLDER_MARKER not in reply_b, reply_b

            if include_context:
                context_b_command = replay_support.raw_message(
                    "conversation-context-b-command",
                    "",
                    "/上下文 1",
                    "2026-12-19",
                    hour=10,
                    sender_id=SENDER_B,
                )
                event_context_b, delivery_context_b, _, calls_context_b = replay_support.send_and_wait(
                    fixture, process, root, context_b_command, include_calls=True,
                )
                assert event_context_b.get("type") == "wechat.command", event_context_b
                assert delivery_context_b.get("source") == "command", delivery_context_b
                reply_context_b = protocol_text(
                    calls_context_b, SENDER_B, context_b_command["context_token"],
                )
                assert "当前会话查找结果 [1] 的上下文" in reply_context_b, reply_context_b
                assert B_MARKER in reply_context_b, reply_context_b
                assert A_NEWER_MARKER not in reply_context_b and A_OLDER_MARKER not in reply_context_b, reply_context_b
                additional_commands.append(context_b_command)

            empty_command = replay_support.raw_message(
                "conversation-search-a-no-match-command",
                "",
                f"/查找 {NO_MATCH_TERM}",
                "2026-12-19",
                hour=11,
                sender_id=SENDER_A,
            )
            event_empty, delivery_empty, _, calls_empty = replay_support.send_and_wait(
                fixture, process, root, empty_command, include_calls=True,
            )
            assert event_empty.get("type") == "wechat.command", event_empty
            assert delivery_empty.get("source") == "command", delivery_empty
            reply_empty = protocol_text(calls_empty, SENDER_A, empty_command["context_token"])
            assert f"当前会话没有找到包含关键词「{NO_MATCH_TERM}」的用户消息" in reply_empty, reply_empty
            assert A_NEWER_MARKER not in reply_empty and A_OLDER_MARKER not in reply_empty, reply_empty

            if include_context:
                invalidated_context = replay_support.raw_message(
                    "conversation-context-a-invalidated-command",
                    "",
                    "/上下文 1",
                    "2026-12-19",
                    hour=11,
                    sender_id=SENDER_A,
                )
                event_invalidated, delivery_invalidated, _, calls_invalidated = replay_support.send_and_wait(
                    fixture, process, root, invalidated_context, include_calls=True,
                )
                assert event_invalidated.get("type") == "wechat.command", event_invalidated
                assert delivery_invalidated.get("source") == "command", delivery_invalidated
                reply_invalidated = protocol_text(
                    calls_invalidated, SENDER_A, invalidated_context["context_token"],
                )
                assert "最近一次查找没有匹配结果" in reply_invalidated, reply_invalidated
                assert A_NEWER_MARKER not in reply_invalidated, reply_invalidated
                additional_commands.append(invalidated_context)

            assert not fixture.errors, fixture.errors

            all_messages = [*messages, command_a, *additional_commands, repeat_command, command_b, empty_command]
            message_by_context = {message["context_token"]: message for message in all_messages}
            send_records = [
                outbound_record(call, message_by_context)
                for call in fixture.send_call_records()
            ]

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "command": f"/查找 {SEARCH_TERM}",
                "startup": {
                    "command": [
                        "python",
                        "scripts/smoke_wechat_digest.py",
                        "--work-dir",
                        "[临时目录]",
                        "--service",
                        "http://127.0.0.1:[动态端口]",
                    ],
                    "service": "真实 G4WService",
                    "status": "已就绪并正常退出",
                },
                "输入记录": [
                    {
                        "消息 ID": message["message_id"],
                        "会话": "会话 A（合成）" if message["from_user_id"] == SENDER_A else "会话 B（合成）",
                        "正文": message["item_list"][0]["text_item"]["text"],
                    }
                    for message in all_messages
                ],
                "发送请求记录": send_records,
                "assertions": {
                    "oneToOneSessionsIsolated": True,
                    "chineseKeywordLinksAndTimesReturned": True,
                    "matchesOrderedNewestFirst": True,
                    "noMatchReported": True,
                    "searchCommandExcludedFromResults": True,
                    "repeatSearchDidNotIndexItsOwnCommand": True,
                    "crossSessionContentExcluded": True,
                    "contextExpansion": include_context,
                    "contextSearchResultsAreSessionScoped": include_context,
                    "contextResultsInvalidatedByNewSearch": include_context,
                    "outboundProtocolRequestsObserved": len(send_records),
                },
                "boundary": (
                    "仅验证本地合成消息经真实 G4WService、iLink 协议夹具和发件箱的离线回放；"
                    "不代表真实微信平台接受或验收。"
                ),
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"WeChat one-to-one conversation replay failed: {error}\nService log:\n{detail}") from error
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
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-conversation-search-") as temporary_directory:
        result = replay(Path(temporary_directory))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
