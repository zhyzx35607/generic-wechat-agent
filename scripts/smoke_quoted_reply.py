"""通过 G4WService.run 回放 iLink 引用消息，不调用语言模型。"""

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


ACCOUNT_ID = "smoke-account"
SENDER_ID = "smoke-user"
BOT_TOKEN = "offline-smoke-token"
BOUNDARY_REPLY = "离线边界固定回复"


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
                    payload = json.dumps(result).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except Exception as error:
                    with fixture.lock:
                        fixture.errors.append(str(error))
                    self.send_error(500)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def raw_message(message_id, authored, quote=None):
    item = {"type": 1, "text_item": {"text": authored}}
    if quote is not None:
        item["ref_msg"] = quote
    return {
        "from_user_id": SENDER_ID,
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": 1797210000000,
        "item_list": [item],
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
    from G4W.core.service import QUOTE_UNAVAILABLE_REPLY

    root.mkdir(parents=True, exist_ok=True)
    fixture = ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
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
            wait_for(lambda: (root / "ready").exists(), process, "service startup")
            cases = [
                ("readable", "请解释这句话", {"svr_id": "original-readable", "title": "可读摘要", "message_item": {"type": 1, "text_item": {"text": "可读引用原文"}}}),
                ("unreadable", "这是什么意思", {"svr_id": "original-unreadable", "title": "图片摘要不是原文", "message_item": {"type": 2}}),
                ("quote-only", "", {"svr_id": "original-quote-only", "title": "仅引用摘要", "message_item": {"type": 1, "text_item": {"text": "仅引用原文"}}}),
                ("ordinary", "普通消息，不附带历史引用", None),
            ]
            checks = []
            for index, (message_id, authored, quote) in enumerate(cases, start=1):
                fixture.incoming.put(raw_message(message_id, authored, quote))

                def completed():
                    events = read_json(root / "state/events.json", {}).get("events", [])
                    event = next((value for value in events if value.get("payload", {}).get("messageId") == message_id), None)
                    outbox = read_json(root / "state/outbox.json", {}).get("messages", [])
                    sent = [value for value in outbox if value.get("status") == "sent"]
                    deliveries = read_json(root / "state/delivery-audit.json", {}).get("deliveries", [])
                    return (event, sent, deliveries) if event and event.get("status") == "done" and len(sent) == index and len(deliveries) == index and len(fixture.sent) == index else None

                event, outbox, deliveries = wait_for(completed, process, f"{message_id} persisted delivery")
                payload = event["payload"]
                assert payload["userText"] == authored
                assert payload.get("quotedMessage") is None if quote is None else payload["quotedMessage"]["messageId"] == quote["svr_id"]
                current = next(value for value in outbox if value["contextToken"] == f"context-{message_id}")
                expected = QUOTE_UNAVAILABLE_REPLY if message_id == "unreadable" else BOUNDARY_REPLY
                assert current["text"] == expected
                assert current["source"] == ("quote_unavailable" if message_id == "unreadable" else "conductor")
                assert current["attempts"] == 0
                audit = next(value for value in deliveries if value["deliveryId"] == current["id"])
                actual = fixture.sent[index - 1]
                assert actual["to_user_id"] == SENDER_ID
                assert actual["context_token"] == f"context-{message_id}"
                assert actual["item_list"][0]["text_item"]["text"] == audit["deliveredText"]
                assert audit["originalText"] == expected
                inputs = read_json_lines(root / "session-inputs.jsonl")
                assert len(inputs) == index - (1 if index >= 2 else 0)
                if message_id != "unreadable":
                    recorded = inputs[-1]
                    context = recorded["inputContext"]
                    prompt = recorded["prompt"]
                    assert prompt == context["constructedPrompt"]
                    assert recorded["source"] == "G4W"
                    assert context["source"] == "wechat.user_message"
                    assert context["roundId"] == event["id"]
                    assert context["isUserMessage"] is True
                    assert authored in context["pureUserMessage"]
                    for prior_id, _, prior_quote in cases[:index - 1]:
                        if prior_quote:
                            assert prior_quote["svr_id"] not in prompt, prior_id
                            assert prior_quote["title"] not in prompt, prior_id
                    if quote:
                        quoted_text = quote["message_item"]["text_item"]["text"]
                        assert quoted_text in prompt
                        assert quote["title"] in prompt
                        assert quote["svr_id"] in prompt
                        assert f'"authoredText": "{authored}"' in prompt
                        assert '"senderId": ""' in prompt
                        assert quoted_text not in context["pureUserMessage"]
                    else:
                        assert "当前用户消息的引用上下文" not in prompt
                        assert "quotedMessageId" not in prompt
                checks.append({"messageId": message_id, "eventId": event["id"], "outboxId": current["id"], "status": "sent"})
            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            result = {
                "cases": checks,
                "sessionInputs": len(read_json_lines(root / "session-inputs.jsonl")),
                "outboundMessages": len(fixture.sent),
                "modelCalls": 0,
                "boundary": "使用真实 ConductorSession.run 和离线 put_task 记录器；未测试模型理解效果",
            }
            (root / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return result
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"quoted-reply replay failed: {error}\nService log:\n{detail}") from error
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
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--service", metavar="BASE_URL")
    args = parser.parse_args()
    if args.service:
        serve_application(args.work_dir, args.service)
    else:
        print(json.dumps(replay(args.work_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
