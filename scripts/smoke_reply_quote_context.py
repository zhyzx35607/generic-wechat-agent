"""用本地 iLink 回放验证群聊引用上下文与结构化提及，不调用在线模型或微信。"""

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import smoke_quoted_reply as quoted_smoke


TARGET_GROUP_ID = "quote-context-target-group"
QUIET_GROUP_ID = "quote-context-quiet-group"
MESSAGE_ID = "quote-context-target-message"
QUIET_MESSAGE_ID = "quote-context-quiet-message"
QUOTE_TEXT = "离线引用正文：原计划在周五前完成。"
USER_TEXT = "请结合上下文解释，并处理这两位同事。"
MENTIONED_USER_IDS = ["offline-member-a", "offline-member-b"]
REPLY_TEXT = quoted_smoke.BOUNDARY_REPLY


def _group_message(message_id, group_id, text, quote, *, bot_mentioned, mentioned_user_ids):
    message = quoted_smoke.raw_message(message_id, text, quote)
    message["group_id"] = group_id
    message["botMentioned"] = bot_mentioned
    message["mentioned_user_ids"] = [mentioned_user_ids[0]]
    message["item_list"][0]["text_item"]["mentionedUserIds"] = mentioned_user_ids
    return message


def _quote(message_id):
    return {
        "svr_id": f"quoted-{message_id}",
        "title": "离线引用摘要",
        "message_item": {
            "type": 1,
            "msg_id": f"quoted-item-{message_id}",
            "from_user_id": "offline-quoted-sender",
            "text_item": {"text": QUOTE_TEXT},
        },
    }


def _get_update_count(root):
    records = quoted_smoke.read_json_lines(root / "protocol.jsonl")
    return sum(record.get("path") == "/ilink/bot/getupdates" for record in records)


def _event(root, message_id):
    events = quoted_smoke.read_json(root / "state/events.json", {}).get("events", [])
    return next(
        (item for item in events if item.get("payload", {}).get("messageId") == message_id),
        None,
    )


def _start_service(root, base_url, log):
    environment = os.environ.copy()
    repo_root = str(Path(__file__).resolve().parents[1])
    existing_pythonpath = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = (
        repo_root if not existing_pythonpath else f"{repo_root}{os.pathsep}{existing_pythonpath}"
    )
    return subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(Path(__file__).resolve()),
            "--work-dir",
            str(root),
            "--service",
            base_url,
        ],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=environment,
    )


def replay(root):
    root.mkdir(parents=True, exist_ok=True)
    state_dir = root / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "group-trigger-config.json").write_text(
        json.dumps(
            {
                "version": 1,
                "groups": {
                    TARGET_GROUP_ID: {"enabled": True, "trigger_mode": "reply"},
                    QUIET_GROUP_ID: {"enabled": False, "trigger_mode": "disabled"},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    fixture = quoted_smoke.ILinkFixture(root)
    base_url = fixture.start()
    process = None
    log_path = root / "service.log"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            process = _start_service(root, base_url, log)
            quoted_smoke.wait_for(lambda: (root / "ready").exists(), process, "service startup")

            quiet_message = _group_message(
                QUIET_MESSAGE_ID,
                QUIET_GROUP_ID,
                USER_TEXT,
                _quote(QUIET_MESSAGE_ID),
                bot_mentioned=True,
                mentioned_user_ids=MENTIONED_USER_IDS,
            )
            polls_before_quiet = _get_update_count(root)
            fixture.incoming.put(quiet_message)
            quoted_smoke.wait_for(
                lambda: _get_update_count(root) >= polls_before_quiet + 2,
                process,
                "quiet group message consumed without dispatch",
            )
            assert _event(root, QUIET_MESSAGE_ID) is None
            assert not quoted_smoke.read_json(root / "state/outbox.json", {}).get("messages", [])
            assert not quoted_smoke.read_json_lines(root / "session-inputs.jsonl")

            target_message = _group_message(
                MESSAGE_ID,
                TARGET_GROUP_ID,
                USER_TEXT,
                _quote(MESSAGE_ID),
                bot_mentioned=True,
                mentioned_user_ids=MENTIONED_USER_IDS,
            )
            fixture.incoming.put(target_message)

            def delivered():
                event = _event(root, MESSAGE_ID)
                outbox = quoted_smoke.read_json(root / "state/outbox.json", {}).get("messages", [])
                sent = [item for item in outbox if item.get("status") == "sent"]
                return (event, sent) if (
                    event
                    and event.get("status") == "done"
                    and len(sent) == 1
                    and len(fixture.sent) == 1
                ) else None

            event, sent = quoted_smoke.wait_for(delivered, process, "target message reply delivered")
            payload = event["payload"]
            assert event.get("type") == "wechat.user_message"
            assert payload["groupId"] == TARGET_GROUP_ID
            assert payload["userText"] == USER_TEXT
            assert payload["mentionedUserIds"] == MENTIONED_USER_IDS
            assert payload["botMentioned"] is True
            assert payload["quotedMessage"] == {
                "text": QUOTE_TEXT,
                "senderId": "offline-quoted-sender",
                "messageId": f"quoted-{MESSAGE_ID}",
                "title": "离线引用摘要",
            }

            outbound = next(item for item in sent if item.get("contextToken") == f"context-{MESSAGE_ID}")
            assert outbound["source"] == "conductor"
            assert outbound["text"] == REPLY_TEXT
            assert outbound["attempts"] == 0
            actual = fixture.sent[0]
            assert actual["to_user_id"] == quoted_smoke.SENDER_ID
            assert actual["context_token"] == f"context-{MESSAGE_ID}"
            assert actual["item_list"][0]["text_item"]["text"] == REPLY_TEXT

            deliveries = quoted_smoke.read_json(root / "state/delivery-audit.json", {}).get("deliveries", [])
            audit = next(item for item in deliveries if item.get("deliveryId") == outbound["id"])
            assert audit["originalText"] == REPLY_TEXT
            assert audit["deliveredText"] == REPLY_TEXT

            inputs = quoted_smoke.read_json_lines(root / "session-inputs.jsonl")
            assert len(inputs) == 1
            recorded = inputs[0]
            context = recorded["inputContext"]
            assert recorded["source"] == "G4W"
            assert recorded["prompt"] == context["constructedPrompt"]
            assert context["source"] == "wechat.user_message"
            assert context["roundId"] == event["id"]
            assert USER_TEXT in context["pureUserMessage"]
            assert QUOTE_TEXT not in context["pureUserMessage"]
            assert USER_TEXT in context["constructedPrompt"]
            assert QUOTE_TEXT in context["constructedPrompt"]
            current_context = context["userMessageContexts"]
            assert len(current_context) == 1
            assert current_context[0]["userText"] == USER_TEXT
            assert current_context[0]["quotedMessage"]["text"] == QUOTE_TEXT
            assert current_context[0]["mentionedUserIds"] == MENTIONED_USER_IDS
            assert not fixture.errors, fixture.errors

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return "通过：非目标群消息静默；目标群引用正文与 2 个 @ 对象进入上下文；固定回复已投递。边界：本地 iLink/G4WService 回放与离线固定回复，未验证模型理解或真实微信投递。"
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"离线回放失败：{error}\n服务日志：\n{detail}") from error
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        fixture.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--service", metavar="BASE_URL")
    args = parser.parse_args()
    if args.service:
        if args.work_dir is None:
            parser.error("--service 必须与 --work-dir 一起使用")
        quoted_smoke.serve_application(args.work_dir, args.service)
        return
    if args.work_dir is not None:
        parser.error("直接运行时不接受参数")
    temp_dir = os.environ.get("TMPDIR")
    if not temp_dir:
        raise RuntimeError("必须设置 TMPDIR 作为烟测临时目录")
    with tempfile.TemporaryDirectory(prefix="g4w-reply-quote-context-", dir=temp_dir) as work_dir:
        print(replay(Path(work_dir)))


if __name__ == "__main__":
    main()
