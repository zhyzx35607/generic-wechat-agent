"""通过真实 G4WService 与本地 iLink 协议端验证按发送者重置上下文。"""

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
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace


ACCOUNT_ID = "context-reset-smoke-account"
SENDER_A_ID = "context-reset-smoke-user-a"
SENDER_B_ID = "context-reset-smoke-user-b"
BOT_TOKEN = "offline-context-reset-token"
RESET_MESSAGE_ID = "context-reset-command-a"
MESSAGE_A_ID = "context-reset-followup-a"
MESSAGE_B_ID = "context-reset-followup-b"
RESET_TEXT = "重置上下文"
MESSAGE_A_TEXT = "烟测新问题 A"
MESSAGE_B_TEXT = "烟测新问题 B"
OLD_A_USER_TEXT = "烟测旧问题 A"
OLD_A_ASSISTANT_TEXT = "烟测旧回答 A"
OLD_B_USER_TEXT = "烟测旧问题 B"
OLD_B_ASSISTANT_TEXT = "烟测旧回答 B"
COMMAND_REPLY = "✅ 已重置当前微信会话的模型上下文；聊天记录和长期记忆未删除。"
REPLIES = {
    SENDER_A_ID: "烟测离线固定回复 A",
    SENDER_B_ID: "烟测离线固定回复 B",
}


def append_json(path, value):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def read_json_lines(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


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

    llmcore = ModuleType("llmcore")
    llmcore._record_usage = lambda *_args, **_kwargs: None
    llmcore.NativeToolClient = type("NativeToolClient", (), {"chat": unused_chat})
    llmcore.ToolClient = type("ToolClient", (), {"chat": unused_chat})
    sys.modules["llmcore"] = llmcore


def serve_application(root, base_url):
    install_agent_runtime_stubs()

    from G4W.agents.controller import ConductorSession, sender_id_safe
    from G4W.core.config import Config
    from G4W.core.service import G4WService
    from G4W.wechat.weixin import WeixinChannel

    class BoundaryAgent:
        def __init__(self, sender_id):
            self.sender_id = sender_id
            self.llmclient = SimpleNamespace(backend=SimpleNamespace(history=[]))
            self.llmclients = []
            self.is_running = False

        def put_task(self, prompt, source):
            append_json(root / "session-inputs.jsonl", {
                "senderId": self.sender_id,
                "prompt": str(prompt),
                "source": source,
                "inputContext": deepcopy(self.G4W_input_context),
                "backendHistory": deepcopy(self.llmclient.backend.history),
            })
            result = queue.Queue()
            result.put({"turn": 1, "done": REPLIES[self.sender_id]})
            return result

    class BoundarySession(ConductorSession):
        def __init__(self, controller, sender_id):
            self.controller = controller
            self.sender_id = sender_id
            self.lock = threading.RLock()
            self.state_lock = threading.RLock()
            self.runtime_dir = controller.config.conversations_dir / sender_id_safe(sender_id) / "runtime"
            self.history_file = controller.conversations.clean_history_path(sender_id)
            self.agent = BoundaryAgent(sender_id)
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
        "accountId": ACCOUNT_ID,
        "token": BOT_TOKEN,
        "baseUrl": base_url,
    }}})
    service = G4WService(config, channel=channel, session_factory=BoundarySession)
    service.conversations.append(SENDER_A_ID, "User", OLD_A_USER_TEXT, "2026-12-01T09:00:00+08:00")
    service.conversations.append(SENDER_A_ID, "Assistant", OLD_A_ASSISTANT_TEXT, "2026-12-01T09:00:01+08:00")
    service.conversations.append(SENDER_B_ID, "User", OLD_B_USER_TEXT, "2026-12-01T09:01:00+08:00")
    service.conversations.append(SENDER_B_ID, "Assistant", OLD_B_ASSISTANT_TEXT, "2026-12-01T09:01:01+08:00")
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
                            messages = [fixture.incoming.get(timeout=0.15)]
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

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def raw_message(sender_id, message_id, text):
    return {
        "from_user_id": sender_id,
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": 1797210000000,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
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


def event_for_message(root, message_id):
    return next((event for event in read_json(root / "state/events.json", {}).get("events", [])
                 if event.get("payload", {}).get("messageId") == message_id), None)


def wait_for_delivery(root, fixture, process, message_id, context_token, delivery_count, label):
    def delivered():
        event = event_for_message(root, message_id)
        outbox = read_json(root / "state/outbox.json", {}).get("messages", [])
        deliveries = read_json(root / "state/delivery-audit.json", {}).get("deliveries", [])
        matching_outbox = [item for item in outbox if item.get("contextToken") == context_token]
        matching_deliveries = [
            item for item in deliveries
            if len(matching_outbox) == 1 and item.get("deliveryId") == matching_outbox[0].get("id")
        ]
        with fixture.lock:
            sent = list(fixture.sent)
        if (
            event
            and event.get("status") == "done"
            and len(matching_outbox) == 1
            and matching_outbox[0].get("status") == "sent"
            and len(matching_deliveries) == 1
            and len(sent) == delivery_count
        ):
            return event, matching_outbox[0], matching_deliveries[0], sent[-1]
        return None

    return wait_for(delivered, process, label)


def history_text(history):
    return "\n".join(
        str(part.get("text") or "")
        for message in history
        for part in (message.get("content") or [])
        if isinstance(part, dict)
    )


def replay(root):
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

            cases = [
                (SENDER_A_ID, RESET_MESSAGE_ID, RESET_TEXT, COMMAND_REPLY, "wechat.command"),
                (SENDER_A_ID, MESSAGE_A_ID, MESSAGE_A_TEXT, REPLIES[SENDER_A_ID], "wechat.user_message"),
                (SENDER_B_ID, MESSAGE_B_ID, MESSAGE_B_TEXT, REPLIES[SENDER_B_ID], "wechat.user_message"),
            ]
            completed = []
            for index, (sender_id, message_id, text, expected_reply, expected_event_type) in enumerate(cases, start=1):
                fixture.incoming.put(raw_message(sender_id, message_id, text))
                event, outbox, audit, actual_send = wait_for_delivery(
                    root,
                    fixture,
                    process,
                    message_id,
                    f"context-{message_id}",
                    index,
                    f"{message_id} processing and protocol delivery",
                )
                assert event["type"] == expected_event_type
                assert event["bindingKey"] == f"{ACCOUNT_ID}:{sender_id}"
                payload = event["payload"]
                assert payload["text"] == text
                assert outbox["senderId"] == sender_id
                assert outbox["contextToken"] == f"context-{message_id}"
                assert outbox["text"] == expected_reply
                assert audit["originalText"] == expected_reply
                assert actual_send["to_user_id"] == sender_id
                assert actual_send["context_token"] == f"context-{message_id}"
                assert actual_send["item_list"][0]["text_item"]["text"] == audit["deliveredText"]
                completed.append({"senderId": sender_id, "messageId": message_id, "text": text, "reply": expected_reply})

            assert len(completed) == 3
            assert completed[0]["text"] == RESET_TEXT
            assert completed[0]["reply"] == COMMAND_REPLY

            recorded_inputs = read_json_lines(root / "session-inputs.jsonl")
            assert len(recorded_inputs) == 2
            input_a = next(item for item in recorded_inputs if item["senderId"] == SENDER_A_ID)
            input_b = next(item for item in recorded_inputs if item["senderId"] == SENDER_B_ID)
            assert input_a["source"] == input_b["source"] == "G4W"
            assert input_a["inputContext"]["pureUserMessage"] == MESSAGE_A_TEXT
            assert input_b["inputContext"]["pureUserMessage"] == MESSAGE_B_TEXT
            assert input_a["prompt"] == input_a["inputContext"]["constructedPrompt"]
            assert input_b["prompt"] == input_b["inputContext"]["constructedPrompt"]
            assert input_a["inputContext"]["cleanHistory"]["messageCount"] == 0
            assert input_b["inputContext"]["cleanHistory"]["messageCount"] == 2
            history_a = history_text(input_a["backendHistory"])
            history_b = history_text(input_b["backendHistory"])
            assert OLD_A_USER_TEXT not in history_a
            assert OLD_A_ASSISTANT_TEXT not in history_a
            assert OLD_B_USER_TEXT in history_b
            assert OLD_B_ASSISTANT_TEXT in history_b
            assert OLD_A_USER_TEXT not in input_a["prompt"]
            assert OLD_A_ASSISTANT_TEXT not in input_a["prompt"]
            assert OLD_B_USER_TEXT not in history_a
            assert OLD_B_ASSISTANT_TEXT not in history_a
            assert not fixture.errors, fixture.errors

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            result = {
                "syntheticInputs": [
                    {"sender": "A", "text": RESET_TEXT},
                    {"sender": "A", "text": MESSAGE_A_TEXT},
                    {"sender": "B", "text": MESSAGE_B_TEXT},
                ],
                "fixedReplies": [
                    {"sender": "A", "text": COMMAND_REPLY},
                    {"sender": "A", "text": REPLIES[SENDER_A_ID]},
                    {"sender": "B", "text": REPLIES[SENDER_B_ID]},
                ],
                "historyIsolation": {
                    "senderAOldExchangeHidden": True,
                    "senderBExchangeRetained": True,
                    "sessionInputs": len(recorded_inputs),
                },
                "completedEvents": len(completed),
                "protocolDeliveries": len(fixture.sent),
                "modelCalls": 0,
                "boundary": "真实 G4WService 与本地 iLink fixture；固定离线回复，未连接真实微信账号。",
            }
            (root / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return result
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"context-reset replay failed: {error}\nService log:\n{detail}") from error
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
            parser.error("--service 模式必须同时提供 --work-dir")
        serve_application(args.work_dir, args.service)
        return
    if args.work_dir:
        print(json.dumps(replay(args.work_dir), ensure_ascii=False, indent=2))
        return
    temporary_dir = os.environ.get("TMPDIR")
    with tempfile.TemporaryDirectory(prefix="g4w-context-reset-", dir=temporary_dir) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
