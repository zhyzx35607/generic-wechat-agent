"""通过真实 G4WService 与本地 iLink 协议端验证微信群摘要。"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace


ACCOUNT_ID = "smoke-wechat-digest-account"
SENDER_ID = "smoke-wechat-digest-user"
BOT_TOKEN = "offline-wechat-digest-token"
GROUP_A = "smoke-wechat-digest-group-a"
GROUP_B = "smoke-wechat-digest-group-b"
REPORT_DATE = "2026-12-17"
OLDER_DATE = "2026-12-16"
TOPIC_MARKER = "SMOKE-DIGEST-GROUP-A-TOPIC-91F2"
GROUP_B_MARKER = "SMOKE-DIGEST-GROUP-B-PRIVATE-73C4"
OLDER_MARKER = "SMOKE-DIGEST-OUTSIDE-DATE-5A8D"
TOPIC = "中文客户迁移计划"
DECISION = "采用分阶段迁移并保留回滚方案"
TODO = "整理迁移检查表"
OWNER = "林晓"
DEADLINE = "2026-12-20"
SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")
REPLY_TEXT = "这是普通群消息的离线验证回复"


def append_json(path: Path, value: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def read_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def read_json_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def install_agent_runtime_stubs() -> None:
    for module_name, symbol_name in (("agent_loop", "StepOutcome"), ("ga", "GenericAgentHandler")):
        module = ModuleType(module_name)
        setattr(module, symbol_name, type(symbol_name, (), {}))
        sys.modules[module_name] = module

    agentmain = ModuleType("agentmain")
    agentmain.get_system_prompt = lambda: ""
    agentmain.agent_runner_loop = lambda *_args, **_kwargs: iter(())
    agentmain.script_dir = ""
    sys.modules["agentmain"] = agentmain

    def unused_chat(*_args, **_kwargs):
        return iter(())

    llmcore = ModuleType("llmcore")
    llmcore._record_usage = lambda *_args, **_kwargs: None
    llmcore.NativeToolClient = type("NativeToolClient", (), {"chat": unused_chat})
    llmcore.ToolClient = type("ToolClient", (), {"chat": unused_chat})
    sys.modules["llmcore"] = llmcore


def serve_application(root: Path, base_url: str) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    install_agent_runtime_stubs()

    from G4W.agents.controller import ConductorSession, sender_id_safe
    from G4W.core.config import Config
    from G4W.core.service import G4WService
    from G4W.wechat.weixin import WeixinChannel

    class BoundaryAgent:
        def __init__(self):
            self.llmclient = SimpleNamespace(backend=SimpleNamespace(history=[]))
            self.llmclients = []
            self.is_running = False

        def put_task(self, prompt, source):
            append_json(root / "session-inputs.jsonl", {
                "prompt": str(prompt),
                "source": source,
                "inputContext": deepcopy(self.G4W_input_context),
            })
            result = queue.Queue()
            result.put({"turn": 1, "done": REPLY_TEXT})
            return result

    class BoundarySession(ConductorSession):
        def __init__(self, controller, sender_id):
            self.controller = controller
            self.sender_id = sender_id
            self.lock = threading.RLock()
            self.state_lock = threading.RLock()
            self.runtime_dir = controller.config.conversations_dir / sender_id_safe(sender_id) / "runtime"
            self.history_file = controller.conversations.clean_history_path(sender_id)
            self.agent = BoundaryAgent()
            self.last_turn = 1
            self.active_round_id = ""
            self.active_delivery_kind = "plain_reply"
            self.active_binding = {}
            self.round_user_intervened = False
            self.last_delivery_kind = "plain_reply"
            self.last_user_intervened = False
            self.cancelled_rounds = set()
            self._ensure_intervention_state()

    config = Config(
        state_dir=root / "state",
        env_path=root / "empty.env",
        shared_memory_root=root / "sop",
        workspace_root=root / "workspace",
        account_id=ACCOUNT_ID,
        group_digest_timezone=os.environ.get("G4W_GROUP_DIGEST_TIMEZONE", "").strip(),
        weixin_base_url=base_url,
        weixin_cdn_base_url=base_url,
        xiaoyi_bridge_url=base_url,
        checkin_enabled=False,
        location_enabled=False,
        l4_sample_rate=0,
    )
    config.ensure_dirs()
    channel = WeixinChannel(config)
    channel.accounts.write({"accounts": {ACCOUNT_ID: {
        "accountId": ACCOUNT_ID,
        "token": BOT_TOKEN,
        "baseUrl": base_url,
    }}})
    service = G4WService(config, channel=channel, session_factory=BoundarySession)
    (root / "ready").touch()
    try:
        service.run()
    except KeyboardInterrupt:
        (root / "stopped").touch()


class ILinkFixture:
    def __init__(self, root: Path):
        self.root = root
        self.incoming = queue.Queue()
        self.sent = []
        self.send_calls = []
        self.consumed_ids = []
        self.errors = []
        self.lock = threading.Lock()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                try:
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    assert self.headers.get("Authorization") == f"Bearer {BOT_TOKEN}"
                    assert self.headers.get("AuthorizationType") == "ilink_bot_token"
                    with fixture.lock:
                        append_json(root / "protocol.jsonl", {"path": self.path, "body": body})
                    if self.path == "/ilink/bot/getupdates":
                        try:
                            message = fixture.incoming.get(timeout=0.15)
                            with fixture.lock:
                                fixture.consumed_ids.append(str(message.get("message_id") or ""))
                            messages = [message]
                        except queue.Empty:
                            messages = []
                        result = {"ret": 0, "msgs": messages, "get_updates_buf": "offline-cursor"}
                    elif self.path == "/ilink/bot/sendmessage":
                        with fixture.lock:
                            fixture.sent.append(body["msg"])
                        result = {"ret": 0}
                    elif self.path == "/ilink/bot/getconfig":
                        result = {"ret": 0, "typing_ticket": "offline-ticket"}
                    elif self.path == "/ilink/bot/sendtyping":
                        result = {"ret": 0}
                    else:
                        raise AssertionError(f"unexpected protocol endpoint: {self.path}")
                except Exception as error:
                    with fixture.lock:
                        fixture.errors.append(str(error))
                    self.send_error(500)
                    return
                payload = json.dumps(result).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except OSError:
                    pass
                else:
                    if self.path == "/ilink/bot/sendmessage":
                        with fixture.lock:
                            fixture.send_calls.append({
                                "path": self.path,
                                "request": deepcopy(body["msg"]),
                                "httpStatus": 200,
                                "response": deepcopy(result),
                            })

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def sent_messages(self) -> list[dict]:
        with self.lock:
            return list(self.sent)

    def send_call_records(self) -> list[dict]:
        with self.lock:
            return deepcopy(self.send_calls)

    def consumed_count(self, message_id: str) -> int:
        with self.lock:
            return self.consumed_ids.count(message_id)


def raw_message(
    message_id: str, group_id: str, text: str, date: str, hour: int = 10, *, sender_id: str = SENDER_ID,
) -> dict:
    timestamp = datetime.strptime(date, "%Y-%m-%d").replace(
        hour=hour, tzinfo=SHANGHAI,
    )
    create_time_ms = int(timestamp.timestamp() * 1000)
    return {
        "from_user_id": sender_id,
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": create_time_ms,
        "group_id": group_id,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    }


def wait_for(predicate, process: subprocess.Popen, label: str, timeout: float = 20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        if process.poll() is not None:
            raise AssertionError(f"service exited {process.returncode} while waiting for {label}")
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {label}")


def event_for(root: Path, message_id: str):
    events = read_json(root / "state/events.json", {}).get("events", [])
    return next((item for item in events if item.get("payload", {}).get("messageId") == message_id), None)


def send_and_wait(fixture: ILinkFixture, process, root: Path, message: dict, *, include_calls: bool = False):
    message_id = message["message_id"]
    fixture.incoming.put(message)

    def completed():
        event = event_for(root, message_id)
        outbox = read_json(root / "state/outbox.json", {}).get("messages", [])
        delivery = next((item for item in outbox if item.get("contextToken") == message["context_token"]), None)
        sends = [item for item in fixture.sent_messages() if item.get("context_token") == message["context_token"]]
        calls = [
            item for item in fixture.send_call_records()
            if item.get("request", {}).get("context_token") == message["context_token"]
        ]
        if (
            event and event.get("status") == "done" and delivery and delivery.get("status") == "sent"
            and sends and len(calls) == len(sends)
        ):
            return event, delivery, sends
        return None

    event, delivery, sends = wait_for(completed, process, f"{message_id} event and delivery")
    payload = event.get("payload") or {}
    sender_id = message["from_user_id"]
    assert payload.get("senderId") == sender_id, (message_id, payload)
    assert payload.get("groupId") == message["group_id"], (message_id, payload)
    assert payload.get("text") == message["item_list"][0]["text_item"]["text"]
    assert delivery.get("source") == ("command" if message["item_list"][0]["text_item"]["text"].startswith("/") else "conductor")
    sent_text = "\n".join(
        str((item.get("item_list") or [{}])[0].get("text_item", {}).get("text") or "")
        for item in sends
    )
    assert sent_text.strip(), f"empty protocol reply for {message_id}"
    assert all(item.get("to_user_id") == sender_id for item in sends), (message_id, sends)
    calls = [
        item for item in fixture.send_call_records()
        if item.get("request", {}).get("context_token") == message["context_token"]
    ]
    assert len(calls) == len(sends), (message_id, sends, calls)
    assert all(item.get("httpStatus") == 200 for item in calls), (message_id, calls)
    assert all((item.get("response") or {}).get("ret") == 0 for item in calls), (message_id, calls)
    if include_calls:
        return event, delivery, sent_text, calls
    return event, delivery, sent_text


def redact_synthetic_text(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if line.startswith("- 用户："):
            lines.append("- 用户：[合成对话正文已脱敏]")
        elif line.startswith("- 助手："):
            lines.append("- 助手：[合成对话正文已脱敏]")
        else:
            lines.append(line)
    return "\n".join(lines)


def exchange_evidence(case: str, event: dict, delivery: dict, reply: str, calls: list[dict], message_index: int):
    payload = event.get("payload") or {}
    sender_id = payload.get("senderId") or ""
    sender_label = "sender-adjacent" if sender_id.endswith("-adjacent") else "sender-primary"
    sent_assertions = {
        "eventStatusDone": event.get("status") == "done",
        "deliveryStatusSent": delivery.get("status") == "sent",
        "protocolSendCallObserved": bool(calls),
        "protocolTargetMatchesSender": all(
            (item.get("request") or {}).get("to_user_id") == sender_id for item in calls
        ),
        "protocolBodyNonEmpty": all(
            str((((item.get("request") or {}).get("item_list") or [{}])[0]
                .get("text_item") or {}).get("text") or "").strip()
            for item in calls
        ),
        "protocolHttpStatus200": all(item.get("httpStatus") == 200 for item in calls),
        "protocolRetZero": all((item.get("response") or {}).get("ret") == 0 for item in calls),
    }
    sent_assertions["passed"] = all(sent_assertions.values())
    assert sent_assertions["passed"], (case, sent_assertions)
    return {
        "case": case,
        "receivedEvent": {
            "type": event.get("type"),
            "messageId": f"message-{message_index:02d}",
            "senderId": sender_label,
            "groupId": "" if not payload.get("groupId") else "[redacted synthetic group]",
            "text": f"[合成正文已脱敏；{len(str(payload.get('text') or ''))} 字符]",
            "status": event.get("status"),
        },
        "delivery": {
            "status": delivery.get("status"),
            "source": delivery.get("source"),
            "target": sender_label,
            "text": redact_synthetic_text(reply),
        },
        "sendSuccessAssertions": sent_assertions,
        "sendCalls": [
            {
                "endpoint": item.get("path"),
                "targetUserId": sender_label,
                "text": redact_synthetic_text(str(
                    ((((item.get("request") or {}).get("item_list") or [{}])[0]
                     .get("text_item") or {}).get("text") or "")
                )),
                "httpStatus": item.get("httpStatus"),
                "protocolRet": (item.get("response") or {}).get("ret"),
            }
            for item in calls
        ],
    }


def markdown_documents(directory: Path) -> list[tuple[Path, str]]:
    documents = []
    for path in directory.rglob("*.md"):
        try:
            documents.append((path, path.read_text(encoding="utf-8")))
        except (OSError, UnicodeError):
            continue
    return documents


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = ILinkFixture(root)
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
                [sys.executable, "-u", str(Path(__file__).resolve()), "--work-dir", str(root), "--service", base_url],
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            wait_for(lambda: (root / "ready").exists(), process, "service startup")

            group_a_message = raw_message(
                "digest-group-a-target", GROUP_A,
                f"{TOPIC_MARKER} 主题：{TOPIC}。决定：{DECISION}。待办：{TODO}。负责人：{OWNER}。期限：{DEADLINE}。",
                REPORT_DATE,
            )
            send_and_wait(fixture, process, root, group_a_message)

            older_message = raw_message(
                "digest-group-a-older", GROUP_A,
                f"{OLDER_MARKER} 仅属于较早日期，不得进入当日摘要。",
                OLDER_DATE,
            )
            send_and_wait(fixture, process, root, older_message)

            group_b_message = raw_message(
                "digest-group-b-target", GROUP_B,
                f"{GROUP_B_MARKER} 主题：群B独立研发议题。决定：仅在群B试运行。负责人：周宁。期限：2026-12-22。",
                REPORT_DATE,
            )
            send_and_wait(fixture, process, root, group_b_message)

            duplicate_count_before = len(fixture.sent_messages())
            fixture.incoming.put(dict(group_a_message))
            wait_for(
                lambda: fixture.consumed_count(group_a_message["message_id"]) == 2,
                process,
                "duplicate message to be polled",
            )
            wait_for(
                lambda: len(read_json(root / "state/events.json", {}).get("events", [])) >= 3,
                process,
                "original events to remain recorded",
            )
            time.sleep(0.25)
            assert len(fixture.sent_messages()) == duplicate_count_before, "duplicate message produced an extra reply"
            assert sum(
                event.get("payload", {}).get("messageId") == group_a_message["message_id"]
                for event in read_json(root / "state/events.json", {}).get("events", [])
            ) == 1, "duplicate message produced an extra event"

            digest_dir = root / "state" / "group-digests"
            group_a_before_paths = {path for path, _ in markdown_documents(digest_dir)}
            command_a = raw_message(
                "digest-group-a-command", GROUP_A, f"/群摘要 {REPORT_DATE}", REPORT_DATE, hour=11,
            )
            event_a, delivery_a, reply_a = send_and_wait(fixture, process, root, command_a)
            assert event_a["type"] == "wechat.command"
            assert delivery_a.get("source") == "command"

            group_a_docs = wait_for(
                lambda: [
                    (path, content)
                    for path, content in markdown_documents(digest_dir)
                    if path not in group_a_before_paths and TOPIC_MARKER in content
                ],
                process,
                "group A Markdown digest",
            )
            if len(group_a_docs) != 1:
                raise AssertionError(f"expected one new group A Markdown digest, got: {group_a_docs}")
            group_a_path, group_a_markdown = group_a_docs[0]
            assert str(group_a_path) in reply_a, f"group A reply omitted exported path {group_a_path}: {reply_a}"
            for expected in (
                "## 讨论主题", TOPIC, "## 已确认决定", DECISION, "## 待办事项",
                TODO, f"负责人：{OWNER}", f"期限：{DEADLINE}", TOPIC_MARKER,
                REPORT_DATE, OWNER, DEADLINE,
            ):
                assert expected in group_a_markdown, f"group A Markdown digest omitted {expected!r}: {group_a_markdown}"
                assert expected in reply_a, f"group A command reply omitted {expected!r}: {reply_a}"
            assert reply_a.partition("\n📄 Markdown 导出路径：")[0].rstrip("\n") == group_a_markdown.rstrip("\n")
            assert GROUP_B_MARKER not in group_a_markdown, "group A Markdown digest leaked group B content"
            assert OLDER_MARKER not in group_a_markdown, "group A Markdown digest included a different date"

            group_b_before_paths = {path for path, _ in markdown_documents(digest_dir)}
            command_b = raw_message(
                "digest-group-b-command", GROUP_B, f"/群摘要 {REPORT_DATE}", REPORT_DATE, hour=11,
            )
            event_b, delivery_b, reply_b = send_and_wait(fixture, process, root, command_b)
            assert event_b["type"] == "wechat.command"
            assert delivery_b.get("source") == "command"

            group_b_docs = wait_for(
                lambda: [
                    (path, content)
                    for path, content in markdown_documents(digest_dir)
                    if path not in group_b_before_paths and GROUP_B_MARKER in content
                ],
                process,
                "group B Markdown digest",
            )
            if len(group_b_docs) != 1:
                raise AssertionError(f"expected one new group B Markdown digest, got: {group_b_docs}")
            group_b_path, group_b_markdown = group_b_docs[0]
            assert group_b_path != group_a_path, "group B digest reused the group A export path"
            assert str(group_b_path) in reply_b, f"group B reply omitted exported path {group_b_path}: {reply_b}"
            assert REPORT_DATE in group_b_markdown
            assert GROUP_B_MARKER in group_b_markdown
            assert TOPIC_MARKER not in group_b_markdown, "group B Markdown digest leaked group A content"
            assert OLDER_MARKER not in group_b_markdown, "group B Markdown digest included a different date"

            no_message_date = "2026-12-19"
            before_empty_command = {path for path, _ in markdown_documents(digest_dir)}
            empty_command = raw_message(
                "digest-group-a-empty-command", GROUP_A,
                f"/群摘要 {no_message_date}", REPORT_DATE, hour=12,
            )
            event_empty, delivery_empty, reply_empty = send_and_wait(fixture, process, root, empty_command)
            assert event_empty["type"] == "wechat.command"
            assert delivery_empty.get("source") == "command"
            assert "所选日期" in reply_empty and "没有本群已记录的消息" in reply_empty
            assert "未生成摘要文件" in reply_empty
            assert not any(path not in before_empty_command for path, _ in markdown_documents(digest_dir))
            assert not fixture.errors, fixture.errors

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "date": REPORT_DATE,
                "groupA": GROUP_A,
                "groupB": GROUP_B,
                "topic": TOPIC,
                "decision": DECISION,
                "todo": TODO,
                "owner": OWNER,
                "deadline": DEADLINE,
                "emptyRangeReply": reply_empty,
                "duplicateMessageId": group_a_message["message_id"],
                "markdownFiles": [
                    str(group_a_path.relative_to(root)),
                    str(group_b_path.relative_to(root)),
                ],
                "boundary": "真实 G4WService/iLink 事件链路和发件箱运行；普通消息使用固定离线回复，不调用模型或真实微信账号。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"WeChat digest replay failed: {error}\nService log:\n{detail}") from error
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
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--service", metavar="BASE_URL")
    args = parser.parse_args()
    if args.service:
        if args.work_dir is None:
            parser.error("--service 模式必须同时提供 --work-dir")
        serve_application(args.work_dir, args.service)
        return 0
    if args.work_dir:
        print(json.dumps(replay(args.work_dir), ensure_ascii=False, indent=2))
        return 0
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-digest-", dir=temp_root) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
