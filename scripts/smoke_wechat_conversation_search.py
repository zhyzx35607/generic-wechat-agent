"""通过真实 G4WService 与本地 iLink 协议端验证一对一会话查找。"""

from __future__ import annotations

import hashlib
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
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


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


def verify_persisted_history(root: Path) -> dict:
    from G4W.memory.conversation import ConversationStore

    memory_root = root / "state" / "memory"
    store = ConversationStore(memory_root / "conversations", memory_root)
    histories = {
        "A": store.chat_digest_messages(replay_support.ACCOUNT_ID, SENDER_A),
        "B": store.chat_digest_messages(replay_support.ACCOUNT_ID, SENDER_B),
    }
    user_messages = {
        session: [
            item for item in history
            if str(item.get("role") or "").casefold() == "user"
        ]
        for session, history in histories.items()
    }
    texts_a = [str(item.get("text") or "") for item in user_messages["A"]]
    texts_b = [str(item.get("text") or "") for item in user_messages["B"]]
    assert len(texts_a) == 2, texts_a
    assert len(texts_b) == 1, texts_b
    assert sum(SEARCH_TERM in text for text in texts_a) == 2, texts_a
    assert sum(SEARCH_TERM in text for text in texts_b) == 1, texts_b
    assert all(A_NEWER_MARKER not in text and A_OLDER_MARKER not in text for text in texts_b), texts_b
    assert all(B_MARKER not in text for text in texts_a), texts_a
    assert all(
        not str(item.get("text") or "").startswith("/")
        for history in histories.values()
        for item in history
    ), histories
    assert all(
        NO_MATCH_TERM not in str(item.get("text") or "")
        for history in histories.values()
        for item in history
    ), histories

    transcript_evidence = {}
    for session, sender_id in (("A", SENDER_A), ("B", SENDER_B)):
        transcript_path = store.transcript_path(sender_id)
        transcript_bytes = transcript_path.read_bytes()
        transcript = transcript_bytes.decode("utf-8")
        assert transcript_bytes, transcript_path
        if session == "A":
            assert f"/查找 {SEARCH_TERM}" in transcript, transcript_path
            assert f"/查找 {NO_MATCH_TERM}" in transcript, transcript_path
        else:
            assert f"/查找 {SEARCH_TERM}" in transcript, transcript_path
        transcript_evidence[session] = {
            "文件": str(transcript_path.relative_to(root)),
            "字节数": len(transcript_bytes),
            "SHA256": hashlib.sha256(transcript_bytes).hexdigest(),
            "可检索用户消息数": len(user_messages[session]),
            "原始记录含查找命令": True,
            "检索结果排除命令": True,
        }

    return {
        "存储来源": "真实 G4WService 写入的本地会话 transcript，服务退出后重新打开 ConversationStore 复读",
        "会话A": transcript_evidence["A"],
        "会话B": transcript_evidence["B"],
        "跨会话隔离已复核": True,
        "无结果关键词未出现在可检索记录": True,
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

            name_command = replay_support.raw_message(
                "conversation-search-a-name-command",
                "",
                "/name 小林",
                "2026-12-19",
                hour=8,
                sender_id=SENDER_A,
            )
            event_name, delivery_name, _, calls_name = replay_support.send_and_wait(
                fixture, process, root, name_command, include_calls=True,
            )
            assert event_name.get("type") == "wechat.command", event_name
            assert delivery_name.get("source") == "command", delivery_name
            assert "小林" in protocol_text(calls_name, SENDER_A, name_command["context_token"])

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

            search_commands = []
            search_scenarios = []

            def run_search(message_id: str, command_text: str, sender_id: str, hour: int) -> str:
                command = replay_support.raw_message(
                    message_id,
                    "",
                    command_text,
                    "2026-12-19",
                    hour=hour,
                    sender_id=sender_id,
                )
                event, delivery, _, calls = replay_support.send_and_wait(
                    fixture, process, root, command, include_calls=True,
                )
                assert event.get("type") == "wechat.command", event
                assert delivery.get("source") == "command", delivery
                reply = protocol_text(calls, sender_id, command["context_token"])
                search_commands.append(command)
                search_scenarios.append({"命令": command_text, "实际回复": reply})
                return reply

            reply_a = run_search(
                "conversation-search-a-command",
                f"/查找 {SEARCH_TERM}",
                SENDER_A,
                9,
            )
            assert "匹配消息：2 条" in reply_a, reply_a
            assert A_NEWER_MARKER in reply_a and A_OLDER_MARKER in reply_a, reply_a
            assert reply_a.index(A_NEWER_MARKER) < reply_a.index(A_OLDER_MARKER), reply_a
            assert "小林：" in reply_a, reply_a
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

            reply_repeat = run_search(
                "conversation-search-a-repeat-command",
                f"/查找 {SEARCH_TERM}",
                SENDER_A,
                9,
            )
            assert "匹配消息：2 条" in reply_repeat, reply_repeat
            assert A_NEWER_MARKER in reply_repeat and A_OLDER_MARKER in reply_repeat, reply_repeat
            assert f"/查找 {SEARCH_TERM}" not in reply_repeat, reply_repeat

            name_b_command = replay_support.raw_message(
                "conversation-search-b-name-command",
                "",
                "/name 小王",
                "2026-12-19",
                hour=9,
                sender_id=SENDER_B,
            )
            event_name_b, delivery_name_b, _, calls_name_b = replay_support.send_and_wait(
                fixture, process, root, name_b_command, include_calls=True,
            )
            assert event_name_b.get("type") == "wechat.command", event_name_b
            assert delivery_name_b.get("source") == "command", delivery_name_b
            assert "小王" in protocol_text(calls_name_b, SENDER_B, name_b_command["context_token"])

            reply_b = run_search(
                "conversation-search-b-command",
                f"/查找 {SEARCH_TERM}",
                SENDER_B,
                10,
            )
            assert "匹配消息：1 条" in reply_b, reply_b
            assert B_MARKER in reply_b, reply_b
            assert A_NEWER_MARKER not in reply_b and A_OLDER_MARKER not in reply_b, reply_b
            assert "小王：" in reply_b, reply_b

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

            single_date_reply = run_search(
                "conversation-search-a-single-date-command",
                f"/查找 {SEARCH_TERM} 2026-12-17",
                SENDER_A,
                10,
            )
            assert "匹配消息：1 条" in single_date_reply, single_date_reply
            assert "日期范围：2026-12-17（北京时间）" in single_date_reply, single_date_reply
            assert A_OLDER_MARKER in single_date_reply and A_NEWER_MARKER not in single_date_reply

            date_range_reply = run_search(
                "conversation-search-a-date-range-command",
                f"/查找 {SEARCH_TERM} 2026-12-17 2026-12-18",
                SENDER_A,
                10,
            )
            assert "匹配消息：2 条" in date_range_reply, date_range_reply
            assert "日期范围：2026-12-17 至 2026-12-18（北京时间）" in date_range_reply, date_range_reply
            assert A_OLDER_MARKER in date_range_reply and A_NEWER_MARKER in date_range_reply

            limited_reply = run_search(
                "conversation-search-a-limited-command",
                f"/查找 {SEARCH_TERM} 最多1条",
                SENDER_A,
                10,
            )
            assert "匹配消息：2 条" in limited_reply, limited_reply
            assert "仅显示最新 1 条" in limited_reply, limited_reply
            assert A_NEWER_MARKER in limited_reply and A_OLDER_MARKER not in limited_reply

            empty_reply = run_search(
                "conversation-search-a-no-match-command",
                f"/查找 {NO_MATCH_TERM} 2026-12-17 2026-12-18",
                SENDER_A,
                11,
            )
            assert f"当前会话没有找到包含关键词「{NO_MATCH_TERM}」的用户消息" in empty_reply, empty_reply
            assert "日期范围：2026-12-17 至 2026-12-18（北京时间）" in empty_reply, empty_reply
            assert A_NEWER_MARKER not in empty_reply and A_OLDER_MARKER not in empty_reply, empty_reply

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

            all_messages = [
                name_command,
                *messages,
                *additional_commands,
                name_b_command,
                *search_commands,
            ]
            message_by_context = {message["context_token"]: message for message in all_messages}
            send_records = [
                outbound_record(call, message_by_context)
                for call in fixture.send_call_records()
            ]

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            storage_evidence = verify_persisted_history(root)
            return {
                "command": f"/查找 {SEARCH_TERM}",
                "searchScenarios": search_scenarios,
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
                "本地存储复核": storage_evidence,
                "assertions": {
                    "oneToOneSessionsIsolated": True,
                    "chineseKeywordLinksAndTimesReturned": True,
                    "senderNamesReturned": True,
                    "singleDateFilter": True,
                    "inclusiveDateRangeFilter": True,
                    "resultLimit": True,
                    "matchesOrderedNewestFirst": True,
                    "noMatchReported": True,
                    "searchCommandExcludedFromResults": True,
                    "repeatSearchDidNotIndexItsOwnCommand": True,
                    "crossSessionContentExcluded": True,
                    "persistedTranscriptsReadBack": True,
                    "storedSearchCommandsExcluded": True,
                    "persistedNoMatchScenarioVerified": True,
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
