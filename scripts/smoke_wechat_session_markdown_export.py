#!/usr/bin/env python3
"""通过真实 G4WService 与本地 iLink 验证当前会话 Markdown 文件导出。"""

from __future__ import annotations

import argparse
from datetime import datetime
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
import urllib.parse


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ACCOUNT_ID = "smoke-wechat-session-export-account"
OTHER_ACCOUNT_ID = "smoke-wechat-session-export-other-account"
SENDER_ID = "smoke-wechat-session-export-user"
OTHER_SENDER_ID = "smoke-wechat-session-export-other-user"
BOT_TOKEN = "offline-wechat-session-export-token"
GROUP_ID = "smoke-wechat-session-export-target-group"
OTHER_GROUP_ID = "smoke-wechat-session-export-other-group"
CONTEXT_TOKEN = "smoke-wechat-session-export-context"
UPLOAD_PARAM = "smoke-wechat-session-export-upload-param"
DOWNLOAD_PARAM = "smoke-wechat-session-export-download-param"
COMMAND_MESSAGE_ID = "session-markdown-export-command"
OLDER_MARKER = "SMOKE-SESSION-EXPORT-OLDER-TARGET-4A10"
LATEST_USER_MARKER = "SMOKE-SESSION-EXPORT-LATEST-USER-881D"
LATEST_ASSISTANT_MARKER = "SMOKE-SESSION-EXPORT-LATEST-ASSISTANT-A55B"
OTHER_GROUP_MARKER = "SMOKE-SESSION-EXPORT-OTHER-GROUP-0F31"
OTHER_ACCOUNT_MARKER = "SMOKE-SESSION-EXPORT-OTHER-ACCOUNT-77C2"
OTHER_SENDER_MARKER = "SMOKE-SESSION-EXPORT-OTHER-SENDER-623B"
PRIVATE_MARKER = "SMOKE-SESSION-EXPORT-PRIVATE-SESSION-56EA"


def read_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def install_agent_runtime_stubs() -> None:
    from types import ModuleType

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
    install_agent_runtime_stubs()

    from G4W.core.config import Config
    from G4W.core.service import G4WService
    from G4W.wechat.weixin import WeixinChannel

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
    service = G4WService(config, channel=channel)

    seeded = (
        ("User", OLDER_MARKER, "2026-12-18T09:00:00+08:00", ACCOUNT_ID, GROUP_ID),
        ("User", LATEST_USER_MARKER, "2026-12-18T10:00:00+08:00", ACCOUNT_ID, GROUP_ID),
        ("Assistant", LATEST_ASSISTANT_MARKER, "2026-12-18T11:00:00+08:00", ACCOUNT_ID, GROUP_ID),
        ("User", PRIVATE_MARKER, "2026-12-18T12:00:00+08:00", ACCOUNT_ID, ""),
        ("User", OTHER_GROUP_MARKER, "2026-12-18T14:00:00+08:00", ACCOUNT_ID, OTHER_GROUP_ID),
        ("Assistant", OTHER_ACCOUNT_MARKER, "2026-12-18T15:00:00+08:00", OTHER_ACCOUNT_ID, GROUP_ID),
    )
    for role, text, timestamp, account_id, group_id in seeded:
        service.conversations.append(
            SENDER_ID, role, text, timestamp=timestamp,
            account_id=account_id, group_id=group_id,
        )
    service.conversations.append(
        OTHER_SENDER_ID, "User", OTHER_SENDER_MARKER, timestamp="2026-12-18T16:00:00+08:00",
        account_id=ACCOUNT_ID, group_id=GROUP_ID,
    )

    (root / "ready").touch()
    try:
        service.run()
    except KeyboardInterrupt:
        (root / "stopped").touch()


class ILinkFixture:
    def __init__(self):
        self.incoming = queue.Queue()
        self.upload_url_requests = []
        self.upload_requests = []
        self.send_messages = []
        self.consumed_ids = []
        self.errors = []
        self.lock = threading.Lock()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _read_body(self) -> bytes:
                return self.rfile.read(int(self.headers.get("Content-Length", "0")))

            def _json(self, value: dict) -> None:
                body = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                try:
                    path = urllib.parse.urlsplit(self.path).path
                    if path.startswith("/ilink/bot/"):
                        assert self.headers.get("Authorization") == f"Bearer {BOT_TOKEN}"
                        assert self.headers.get("AuthorizationType") == "ilink_bot_token"

                    if path == "/ilink/bot/getupdates":
                        self._read_body()
                        try:
                            message = fixture.incoming.get(timeout=0.15)
                            with fixture.lock:
                                fixture.consumed_ids.append(str(message.get("message_id") or ""))
                            messages = [message]
                        except queue.Empty:
                            messages = []
                        self._json({"ret": 0, "msgs": messages, "get_updates_buf": "offline-cursor"})
                        return
                    if path == "/ilink/bot/getconfig":
                        self._read_body()
                        self._json({"ret": 0, "typing_ticket": "offline-ticket"})
                        return
                    if path == "/ilink/bot/sendtyping":
                        self._read_body()
                        self._json({"ret": 0})
                        return
                    if path == "/ilink/bot/getuploadurl":
                        body = json.loads(self._read_body().decode("utf-8"))
                        with fixture.lock:
                            fixture.upload_url_requests.append(body)
                        self._json({"ret": 0, "upload_param": UPLOAD_PARAM})
                        return
                    if path == "/upload":
                        ciphertext = self._read_body()
                        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                        with fixture.lock:
                            fixture.upload_requests.append({
                                "body": ciphertext,
                                "query": {key: values[-1] for key, values in query.items()},
                            })
                        self.send_response(200)
                        self.send_header("x-encrypted-param", DOWNLOAD_PARAM)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if path == "/ilink/bot/sendmessage":
                        body = json.loads(self._read_body().decode("utf-8"))
                        with fixture.lock:
                            fixture.send_messages.append(body)
                        self._json({"ret": 0})
                        return
                    raise AssertionError(f"unexpected iLink endpoint: {self.path}")
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as error:
                    with fixture.lock:
                        fixture.errors.append(f"{type(error).__name__}: {error}")
                    self.send_error(500)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def raw_command() -> dict:
    timestamp = datetime.fromisoformat("2026-12-19T08:00:00+08:00")
    return {
        "from_user_id": SENDER_ID,
        "message_id": COMMAND_MESSAGE_ID,
        "message_type": 1,
        "context_token": CONTEXT_TOKEN,
        "create_time_ms": int(timestamp.timestamp() * 1000),
        "group_id": GROUP_ID,
        "item_list": [{"type": 1, "text_item": {"text": "/导出会话 最近2条"}}],
    }


def wait_for(predicate, process: subprocess.Popen, label: str, timeout: float = 25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        if process.poll() is not None:
            raise AssertionError(f"service exited {process.returncode} while waiting for {label}")
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {label}")


def event_for(root: Path):
    events = read_json(root / "state" / "events.json", {}).get("events", [])
    return next((item for item in events if item.get("payload", {}).get("messageId") == COMMAND_MESSAGE_ID), None)


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = ILinkFixture()
    base_url = fixture.start()
    process = None
    log_path = root / "service.log"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = os.environ.copy()
            pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = str(ROOT) if not pythonpath else f"{ROOT}{os.pathsep}{pythonpath}"
            process = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).resolve()), "--work-dir", str(root), "--service", base_url],
                cwd=ROOT,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            wait_for(lambda: (root / "ready").exists(), process, "service startup")
            message = raw_command()
            fixture.incoming.put(message)

            def completed():
                event = event_for(root)
                outbox = read_json(root / "state" / "outbox.json", {}).get("messages", [])
                delivery = next(
                    (item for item in outbox if item.get("contextToken") == CONTEXT_TOKEN), None,
                )
                with fixture.lock:
                    sent = list(fixture.send_messages)
                    upload_count = len(fixture.upload_requests)
                if (
                    event and event.get("status") == "done"
                    and delivery and delivery.get("status") == "sent"
                    and sent and upload_count == 1
                ):
                    return event, delivery, sent
                return None

            event, delivery, sent_messages = wait_for(completed, process, "command and file delivery")
            assert event.get("type") == "wechat.command", event
            assert event.get("payload", {}).get("text") == "/导出会话 最近2条", event
            assert delivery.get("source") == "command", delivery
            assert delivery.get("kind") == "file", delivery
            assert delivery.get("senderId") == SENDER_ID, delivery
            assert delivery.get("groupId") == GROUP_ID, delivery
            assert len(sent_messages) == 1, sent_messages

            export_paths = list((root / "state" / "session-exports").glob("*.md"))
            assert len(export_paths) == 1, export_paths
            export_path = export_paths[0]
            markdown = export_path.read_text(encoding="utf-8")
            expected_markdown = (
                "# 当前会话记录\n\n"
                f"## 2026-12-18 10:00:00 · 用户\n\n{LATEST_USER_MARKER}\n\n"
                f"## 2026-12-18 11:00:00 · 助手\n\n{LATEST_ASSISTANT_MARKER}\n"
            )
            assert markdown == expected_markdown, markdown
            for excluded in (
                OLDER_MARKER, PRIVATE_MARKER, OTHER_GROUP_MARKER, OTHER_ACCOUNT_MARKER, OTHER_SENDER_MARKER,
                "/导出会话 最近2条",
            ):
                assert excluded not in markdown, f"export leaked excluded content: {excluded}"
            assert Path(delivery.get("filePath", "")) == export_path

            from G4W.wechat.aes import decrypt_ecb_pkcs7

            assert not fixture.errors, fixture.errors
            assert len(fixture.upload_url_requests) == 1
            assert len(fixture.upload_requests) == 1
            upload_request = fixture.upload_url_requests[0]
            upload = fixture.upload_requests[0]
            assert upload_request["to_user_id"] == SENDER_ID
            assert upload_request["media_type"] == 3
            assert upload_request["aeskey"] and len(upload_request["aeskey"]) == 32
            assert upload["query"] == {
                "encrypted_query_param": UPLOAD_PARAM,
                "filekey": upload_request["filekey"],
            }
            assert decrypt_ecb_pkcs7(
                upload["body"], bytes.fromhex(upload_request["aeskey"]),
            ) == expected_markdown.encode("utf-8")

            sent_message = sent_messages[0]
            assert sent_message["base_info"] == {"channel_version": "python-G4W-0.3"}
            outgoing = sent_message["msg"]
            assert outgoing["to_user_id"] == SENDER_ID
            assert outgoing["context_token"] == CONTEXT_TOKEN
            assert outgoing["message_type"] == 2
            assert outgoing["message_state"] == 2
            assert len(outgoing["item_list"]) == 1
            assert outgoing["item_list"][0]["type"] == 4
            file_item = outgoing["item_list"][0]["file_item"]
            assert file_item["file_name"] == export_path.name
            assert file_item["len"] == str(len(expected_markdown.encode("utf-8")))
            assert file_item["media"]["encrypt_query_param"] == DOWNLOAD_PARAM

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "eventType": event["type"],
                "eventStatus": event["status"],
                "deliveryStatus": delivery["status"],
                "fileName": export_path.name,
                "includedRecords": ["latest target user message", "latest target assistant message"],
                "excludedScopes": [
                    "older target record", "private session", "different group", "different account",
                    "different sender", "command text",
                ],
                "encryptedUploadDecryptedToExpectedMarkdown": True,
                "boundary": "真实 G4WService/iLink 命令分发、发件箱文件交付与本地加密上传；不调用真实微信账号。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        raise AssertionError(f"WeChat session Markdown export replay failed: {error}\nService log:\n{detail}") from error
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
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-session-export-", dir=temp_root) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
