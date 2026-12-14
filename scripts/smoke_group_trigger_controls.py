"""通过本地 iLink fixture 回放群唤醒命令、过滤和持久化流程。"""

import argparse
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time
from types import ModuleType, SimpleNamespace


ACCOUNT_ID = "group-trigger-smoke-account"
SENDER_ID = "group-trigger-smoke-user"
GROUP_ID = "group-trigger-smoke-group"
BOT_TOKEN = "offline-group-trigger-token"
BOUNDARY_REPLY = "群唤醒离线边界固定回复"


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def append_json(path, value):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def read_json_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def install_agent_runtime_stubs():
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

    native_client = type("NativeToolClient", (), {"chat": unused_chat})
    tool_client = type("ToolClient", (), {"chat": unused_chat})
    llmcore = ModuleType("llmcore")
    llmcore._record_usage = lambda *_args, **_kwargs: None
    llmcore.NativeToolClient = native_client
    llmcore.ToolClient = tool_client
    sys.modules["llmcore"] = llmcore


def serve_application(root, base_url):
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
            result.put({"turn": 1, "done": BOUNDARY_REPLY})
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
        "accountId": ACCOUNT_ID, "token": BOT_TOKEN, "baseUrl": base_url,
    }}})
    service = G4WService(config, channel=channel, session_factory=BoundarySession)
    (root / "ready").touch()
    try:
        service.run()
    except KeyboardInterrupt:
        (root / "stopped").touch()


class ILinkFixture:
    def __init__(self, root):
        self.root = root
        self.incoming = queue.Queue()
        self.sent = []
        self.consumed = set()
        self.consumed_at = {}
        self.poll_count = 0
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
                        with fixture.lock:
                            fixture.poll_count += 1
                            poll_number = fixture.poll_count
                        try:
                            message = fixture.incoming.get(timeout=0.15)
                            messages = [message]
                            with fixture.lock:
                                fixture.consumed.add(message["message_id"])
                                fixture.consumed_at[message["message_id"]] = poll_number
                        except queue.Empty:
                            messages = []
                        result = {"ret": 0, "msgs": messages, "get_updates_buf": "offline-group-cursor"}
                    elif self.path == "/ilink/bot/sendmessage":
                        with fixture.lock:
                            fixture.sent.append(body["msg"])
                        result = {"ret": 0}
                    elif self.path == "/ilink/bot/getconfig":
                        result = {"ret": 0, "typing_ticket": "offline-group-ticket"}
                    elif self.path == "/ilink/bot/sendtyping":
                        result = {"ret": 0}
                    else:
                        raise AssertionError(f"unexpected protocol endpoint: {self.path}")
                    payload = json.dumps(result).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as error:
                    with fixture.lock:
                        fixture.errors.append(str(error))
                    try:
                        self.send_error(500)
                    except OSError:
                        pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def raw_message(message_id, text, *, bot_mentioned=False, quoted_text=None):
    text_item = {"type": 1, "text_item": {"text": text}}
    if quoted_text is not None:
        text_item["ref_msg"] = {
            "svr_id": f"quoted-{message_id}",
            "message_item": {
                "type": 1,
                "msg_id": f"quoted-item-{message_id}",
                "text_item": {"text": quoted_text},
            },
            "title": "离线引用摘要",
        }
    return {
        "from_user_id": SENDER_ID,
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": 1797210000000,
        "group_id": GROUP_ID,
        "bot_mentioned": bot_mentioned,
        "item_list": [text_item],
    }


def wait_for(predicate, process, label, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        if process.poll() is not None:
            raise AssertionError(f"service exited {process.returncode} while waiting for {label}")
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {label}")


def start_service(root, base_url, generation):
    (root / "ready").unlink(missing_ok=True)
    (root / "stopped").unlink(missing_ok=True)
    log_path = root / f"service-{generation}.log"
    log = log_path.open("w", encoding="utf-8")
    environment = os.environ.copy()
    repo_root = str(Path(__file__).resolve().parents[1])
    existing_pythonpath = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = (
        repo_root if not existing_pythonpath else f"{repo_root}{os.pathsep}{existing_pythonpath}"
    )
    process = subprocess.Popen(
        [sys.executable, "-u", str(Path(__file__).resolve()), "--work-dir", str(root), "--service", base_url],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=environment,
    )
    return process, log, log_path


def stop_service(process, log, root):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 0
    log.close()
    assert (root / "stopped").exists()


def message_event(root, message_id):
    events = read_json(root / "state/events.json", {}).get("events", [])
    return next(
        (event for event in events if event.get("payload", {}).get("messageId") == message_id),
        None,
    )


def send_and_wait(
    fixture, process, root, message_id, text, *, bot_mentioned=False,
    quoted_text=None, sent_count, source, contains="",
):
    fixture.incoming.put(raw_message(
        message_id, text, bot_mentioned=bot_mentioned, quoted_text=quoted_text,
    ))

    def completed():
        event = message_event(root, message_id)
        outbox = read_json(root / "state/outbox.json", {}).get("messages", [])
        sent = [item for item in outbox if item.get("status") == "sent"]
        return (event, sent) if event and event.get("status") == "done" and len(sent) == sent_count and len(fixture.sent) == sent_count else None

    event, sent = wait_for(completed, process, f"{message_id} delivered")
    assert event.get("type") == ("wechat.command" if text.lstrip().startswith("/") else "wechat.user_message")
    assert event["payload"]["groupId"] == GROUP_ID
    if quoted_text is not None:
        assert event["payload"]["quotedMessage"] == {
            "text": quoted_text,
            "senderId": "",
            "messageId": f"quoted-{message_id}",
            "title": "离线引用摘要",
        }
    outbound = next(item for item in sent if item.get("contextToken") == f"context-{message_id}")
    assert outbound["senderId"] == SENDER_ID
    assert outbound["source"] == source
    assert contains in outbound["text"], f"unexpected outbox reply for {message_id}: {outbound['text']}"
    actual = fixture.sent[sent_count - 1]
    assert actual["to_user_id"] == SENDER_ID
    assert actual["context_token"] == f"context-{message_id}"
    delivered_text = actual["item_list"][0]["text_item"]["text"]
    assert contains in delivered_text, f"unexpected protocol reply for {message_id}: {delivered_text}"
    assert actual["item_list"][0]["type"] == 1
    return event, outbound


def expect_filtered(
    fixture, process, root, message_id, text, expected_sent_count, *,
    bot_mentioned=False, quoted_text=None,
):
    fixture.incoming.put(raw_message(
        message_id, text, bot_mentioned=bot_mentioned, quoted_text=quoted_text,
    ))
    wait_for(lambda: message_id in fixture.consumed_at, process, f"{message_id} polled")
    consumed_poll = fixture.consumed_at[message_id]
    wait_for(
        lambda: fixture.poll_count > consumed_poll,
        process,
        f"{message_id} dispatch completed before next poll",
    )
    assert message_event(root, message_id) is None, f"filtered group message created event: {message_id}"
    assert len(fixture.sent) == expected_sent_count, f"filtered group message sent a reply: {message_id}"


def assert_group_config(root, mode, wake_words=None):
    config = read_json(root / "state/group-trigger-config.json", {})
    entry = config.get("groups", {}).get(GROUP_ID)
    assert entry is not None, f"group trigger configuration missing: {config}"
    assert entry["enabled"] is True
    assert entry["trigger_mode"] == mode
    if wake_words is not None:
        assert entry["wake_words"] == wake_words
    return entry


def replay(root):
    root.mkdir(parents=True, exist_ok=True)
    fixture = ILinkFixture(root)
    base_url = fixture.start()
    processes = []
    logs = []
    outcomes = []
    try:
        process, log, log_path = start_service(root, base_url, 1)
        processes.append(process)
        logs.append(log)
        wait_for(lambda: (root / "ready").exists(), process, "first service startup")

        send_and_wait(
            fixture, process, root, "set-mention", "/群唤醒 mention",
            sent_count=1, source="command", contains="提及机器人时响应",
        )
        assert_group_config(root, "mention")
        expect_filtered(
            fixture, process, root, "mention-miss", "普通群消息", 1,
            quoted_text="被引用内容",
        )
        event, _ = send_and_wait(
            fixture, process, root, "mention-hit", "请帮忙看看", bot_mentioned=True,
            sent_count=2, source="conductor", contains=BOUNDARY_REPLY,
        )
        assert event["payload"]["userText"] == "请帮忙看看"
        outcomes.append({"messageId": "mention-hit", "mode": "mention", "eventId": event["id"], "result": "triggered"})

        stop_service(process, log, root)
        process, log, log_path = start_service(root, base_url, 2)
        processes.append(process)
        logs.append(log)
        wait_for(lambda: (root / "ready").exists(), process, "mention-mode service restart")
        assert_group_config(root, "mention")
        expect_filtered(
            fixture, process, root, "mention-miss-after-restart", "普通群消息", 2,
            quoted_text="被引用内容",
        )
        event, _ = send_and_wait(
            fixture, process, root, "mention-hit-after-restart", "重启后提及仍响应",
            bot_mentioned=True, sent_count=3, source="conductor", contains=BOUNDARY_REPLY,
        )
        assert event["payload"]["userText"] == "重启后提及仍响应"
        outcomes.append({"messageId": "mention-hit-after-restart", "mode": "mention", "eventId": event["id"], "result": "triggered"})
        send_and_wait(
            fixture, process, root, "set-reply", "/群唤醒 reply",
            sent_count=4, source="command", contains="回复带引用消息时响应",
        )
        assert_group_config(root, "reply")
        stop_service(process, log, root)

        process, log, log_path = start_service(root, base_url, 3)
        processes.append(process)
        logs.append(log)
        wait_for(lambda: (root / "ready").exists(), process, "reply-mode service restart")
        assert_group_config(root, "reply")
        expect_filtered(
            fixture, process, root, "reply-miss-after-restart", "普通群消息",
            4, bot_mentioned=True,
        )
        event, _ = send_and_wait(
            fixture, process, root, "reply-hit-after-restart", "回复内容",
            quoted_text="被引用的原消息", sent_count=5, source="conductor",
            contains=BOUNDARY_REPLY,
        )
        assert event["payload"]["userText"] == "回复内容"
        outcomes.append({"messageId": "reply-hit-after-restart", "mode": "reply", "eventId": event["id"], "result": "triggered"})
        send_and_wait(
            fixture, process, root, "set-keyword", "/群唤醒 keyword 猫,狗",
            sent_count=6, source="command", contains="关键词：猫、狗",
        )
        assert_group_config(root, "keyword", ["猫", "狗"])
        stop_service(process, log, root)

        process, log, log_path = start_service(root, base_url, 4)
        processes.append(process)
        logs.append(log)
        wait_for(lambda: (root / "ready").exists(), process, "keyword-mode service restart")
        assert_group_config(root, "keyword", ["猫", "狗"])
        expect_filtered(
            fixture, process, root, "keyword-miss-after-restart", "普通群消息", 6,
            bot_mentioned=True, quoted_text="猫",
        )
        event, _ = send_and_wait(
            fixture, process, root, "keyword-hit-after-restart", "重启后仍然匹配猫咪",
            sent_count=7, source="conductor", contains=BOUNDARY_REPLY,
        )
        assert event["payload"]["userText"] == "重启后仍然匹配猫咪"
        outcomes.append({"messageId": "keyword-hit-after-restart", "mode": "keyword", "eventId": event["id"], "result": "triggered"})
        send_and_wait(
            fixture, process, root, "query-after-restart", "/群唤醒 status",
            sent_count=8, source="command", contains="关键词：猫、狗",
        )
        stop_service(process, log, root)
        assert not fixture.errors, fixture.errors

        result = {
            "groupId": GROUP_ID,
            "cases": outcomes,
            "sessionInputs": len(read_json_lines(root / "session-inputs.jsonl")),
            "outboundMessages": len(fixture.sent),
            "modelCalls": 0,
            "persistedConfig": assert_group_config(root, "keyword", ["猫", "狗"]),
            "boundary": "真实 G4WService.run/WeixinChannel normalize 与本地 iLink HTTP 回放；Conductor 使用离线 put_task 记录器，未测试模型理解效果",
        }
        (root / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result
    except Exception as error:
        details = []
        for index, log in enumerate(logs, start=1):
            if not log.closed:
                log.flush()
            log_path = root / f"service-{index}.log"
            if log_path.exists():
                details.append(f"{log_path.name}:\n{log_path.read_text(encoding='utf-8')}")
        raise AssertionError(f"group-trigger replay failed: {error}\n" + "\n".join(details)) from error
    finally:
        for process, log in zip(processes, logs):
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if not log.closed:
                log.close()
        fixture.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--service", metavar="BASE_URL")
    args = parser.parse_args()
    if args.service:
        serve_application(args.work_dir, args.service)
    else:
        print(json.dumps(replay(args.work_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
