"""通过真实 G4WService 与本地 iLink 协议端验证普通消息回复。"""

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


ACCOUNT_ID = "smoke-account"
SENDER_ID = "smoke-user"
BOT_TOKEN = "offline-smoke-token"
MESSAGE_ID = "recovery-ordinary-message"
MESSAGE_TEXT = "请介绍一下你的功能"
REPLY_TEXT = "这是通过真实消息分发链路生成的离线验证回复"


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


def raw_message():
    return {
        "from_user_id": SENDER_ID,
        "message_id": MESSAGE_ID,
        "message_type": 1,
        "context_token": "context-recovery",
        "create_time_ms": 1797210000000,
        "item_list": [{"type": 1, "text_item": {"text": MESSAGE_TEXT}}],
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
            fixture.incoming.put(raw_message())

            def delivered():
                events = read_json(root / "state/events.json", {}).get("events", [])
                event = next((item for item in events if item.get("payload", {}).get("messageId") == MESSAGE_ID), None)
                outbox = read_json(root / "state/outbox.json", {}).get("messages", [])
                deliveries = read_json(root / "state/delivery-audit.json", {}).get("deliveries", [])
                sent = [item for item in outbox if item.get("status") == "sent"]
                return (event, sent, deliveries) if event and event.get("status") == "done" and len(sent) == 1 and len(deliveries) == 1 and len(fixture.sent) == 1 else None

            event, sent, deliveries = wait_for(delivered, process, "inbound processing and protocol delivery")
            payload = event["payload"]
            assert event["bindingKey"] == f"{ACCOUNT_ID}:{SENDER_ID}"
            assert payload["text"] == MESSAGE_TEXT
            assert payload.get("quotedMessage") is None
            session_inputs = read_json_lines(root / "session-inputs.jsonl")
            assert len(session_inputs) == 1
            assert session_inputs[0]["source"] == "G4W"
            assert MESSAGE_TEXT in session_inputs[0]["inputContext"]["pureUserMessage"]
            assert session_inputs[0]["prompt"] == session_inputs[0]["inputContext"]["constructedPrompt"]
            assert sent[0]["senderId"] == SENDER_ID
            assert sent[0]["contextToken"] == "context-recovery"
            assert sent[0]["text"] == REPLY_TEXT
            protocol_sends = [item["body"]["msg"] for item in read_json_lines(root / "protocol.jsonl") if item["path"] == "/ilink/bot/sendmessage"]
            assert len(protocol_sends) == 1
            actual_send = protocol_sends[0]
            assert actual_send["to_user_id"] == SENDER_ID
            assert actual_send["context_token"] == "context-recovery"
            assert actual_send["item_list"][0]["text_item"]["text"] == REPLY_TEXT
            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "messageId": MESSAGE_ID,
                "eventId": event["id"],
                "targetSession": sent[0]["senderId"],
                "reply": actual_send["item_list"][0]["text_item"]["text"],
                "protocolEndpoint": "/ilink/bot/sendmessage",
                "modelCalls": 0,
                "boundary": "真实应用进程、iLink 适配器、事件分发、会话和发件箱均已运行；固定离线回复未调用模型，未连接真实微信账号。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"message recovery replay failed: {error}\nService log:\n{detail}") from error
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
    with tempfile.TemporaryDirectory(prefix="g4w-message-recovery-", dir=temporary_dir) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
