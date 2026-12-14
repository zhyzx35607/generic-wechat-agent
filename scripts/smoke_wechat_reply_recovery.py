"""以真实 CLI 子进程和本地 iLink HTTP 夹具回放脱敏微信事件。"""

import argparse
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback


ACCOUNT_ID = "recovery-account"
GROUP_ID = "recovery-group"
FIXTURE_TOKEN = "offline-fixture-only"


def require(condition, description):
    if not condition:
        raise AssertionError(description)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def prepare_output(repo, requested):
    if (repo / ".env").exists():
        raise ValueError("拒绝读取仓库 .env；请在不含真实配置的干净副本运行")
    parent = Path(tempfile.gettempdir()).resolve() if requested is None else Path(requested).resolve()
    if parent.is_relative_to(repo):
        raise ValueError("输出目录必须位于仓库外")
    if requested is None:
        return Path(tempfile.mkdtemp(prefix="g4w-reply-recovery-", dir=parent))
    parent.mkdir(parents=True, mode=0o700, exist_ok=False)
    return parent


def isolated_environment(repo, root, base_url):
    environment = {
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.defpath,
        "HOME": str(root / "home"),
        "TMPDIR": str(root / "tmp"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "PYTHONPYCACHEPREFIX": str(root / "pycache"),
        "PYTHONPATH": str(repo),
        "PYTHONUNBUFFERED": "1",
        "LANG": "C.UTF-8",
        "G4W_WORKSPACE_ROOT": str(root / "workspace"),
        "G4W_STATE_DIR": str(root / "state"),
        "G4W_SHARED_MEMORY_ROOT": str(root / "sop"),
        "G4W_ACCOUNT_ID": ACCOUNT_ID,
        "G4W_WEIXIN_BASE_URL": base_url,
        "G4W_WEIXIN_CDN_BASE_URL": base_url,
        "G4W_XIAOYI_BRIDGE_URL": base_url,
        "G4W_ENABLE_LOCATION_SERVER": "0",
        "G4W_CHECKIN_ENABLED": "0",
        "G4W_L4_SAMPLE_RATE": "0",
    }
    if "SystemRoot" in os.environ:
        environment["SystemRoot"] = os.environ["SystemRoot"]
    for name in ("home", "tmp", "cache", "workspace", "state", "sop"):
        (root / name).mkdir()
    return environment


class ILinkFixture:
    def __init__(self):
        self.pending = queue.Queue()
        self.incoming = []
        self.sent = []
        self.errors = []
        self.acknowledged = set()
        self.cursor = ""
        self.lock = threading.Lock()
        self.ready = threading.Event()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                try:
                    require(self.headers.get("Authorization") == f"Bearer {FIXTURE_TOKEN}", "fixture auth mismatch")
                    require(self.headers.get("AuthorizationType") == "ilink_bot_token", "fixture auth type mismatch")
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    if self.path == "/ilink/bot/getupdates":
                        with fixture.lock:
                            fixture.acknowledged.add(body.get("get_updates_buf", ""))
                        fixture.ready.set()
                        try:
                            cursor, message = fixture.pending.get(timeout=0.1)
                            fixture.cursor = cursor
                            messages = [message]
                        except queue.Empty:
                            messages = []
                        result = {"ret": 0, "msgs": messages, "get_updates_buf": fixture.cursor}
                    elif self.path == "/ilink/bot/sendmessage":
                        with fixture.lock:
                            fixture.sent.append(body["msg"])
                        result = {"ret": 0}
                    elif self.path == "/ilink/bot/getconfig":
                        result = {"ret": 0, "typing_ticket": "offline-ticket"}
                    elif self.path == "/ilink/bot/sendtyping":
                        result = {"ret": 0}
                    else:
                        raise AssertionError(f"unexpected endpoint: {self.path}")
                except Exception as error:
                    with fixture.lock:
                        fixture.errors.append(str(error))
                    result = {"ret": 1, "errmsg": "fixture rejected request"}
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

    def feed(self, message):
        cursor = f"offline-batch-{len(self.incoming) + 1}"
        self.incoming.append({"cursor": cursor, "body": message})
        self.pending.put((cursor, message))
        return cursor

    def snapshot(self):
        with self.lock:
            return {"incoming": self.incoming, "outgoing": list(self.sent), "errors": list(self.errors),
                    "acknowledged_cursors": sorted(self.acknowledged - {""})}

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def wait_for(predicate, process, description, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        require(process.poll() is None, f"process exited {process.returncode}: {description}")
        time.sleep(0.05)
    raise AssertionError(f"timed out: {description}")


def incoming_message(message_id, text, group=False):
    message = {
        "from_user_id": "recovery-group-user" if group else "recovery-private-user",
        "message_id": message_id,
        "message_type": 1,
        "context_token": f"context-{message_id}",
        "create_time_ms": 1797210000000,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    }
    if group:
        message["group_id"] = GROUP_ID
    return message


def state_snapshot(root):
    state = root / "state"
    return {
        "events": read_json(state / "events.json", {}).get("events", []),
        "outbox": read_json(state / "outbox.json", {}).get("messages", []),
        "audit": read_json(state / "delivery-audit.json", {}).get("deliveries", []),
    }


def successful_delivery(root, fixture, incoming):
    message_id = incoming["message_id"]
    state = state_snapshot(root)
    events = [event for event in state["events"] if event.get("payload", {}).get("messageId") == message_id]
    if len(events) != 1 or events[0].get("status") != "done":
        return None
    event = events[0]
    outbox = [message for message in state["outbox"] if message.get("roundId") == event["id"]]
    audit = [delivery for delivery in state["audit"] if delivery.get("roundId") == event["id"]]
    if len(outbox) != 1 or outbox[0].get("status") != "sent" or len(audit) != 1:
        return None
    delivery = audit[0]
    reference = incoming["item_list"][0].get("ref_msg")
    if reference:
        require(event["type"] == "wechat.user_message", "quote must traverse user message handling")
        quote = event["payload"]["quotedMessage"]
        require(quote["messageId"] == reference["svr_id"] and not quote["text"], "unreadable quote mismatch")
        expected_source = "quote_unavailable"
    else:
        require(event["type"] == "wechat.command", "must traverse real CommandRouter")
        expected_source = "command"
    require(event["bindingKey"] == f"{ACCOUNT_ID}:{incoming['from_user_id']}", "event binding mismatch")
    require(event["payload"]["groupId"] == incoming.get("group_id", ""), "event group mismatch")
    require(delivery["deliveryId"] == outbox[0]["id"], "outbox/audit delivery ID mismatch")
    require(outbox[0]["source"] == delivery["source"] == expected_source, "unexpected reply source")
    chunks = delivery["deliveredChunks"]
    require(chunks and delivery["deliveredCount"] == len(chunks), "delivery bubble count mismatch")
    client_ids = [chunk["clientId"] for chunk in chunks]
    require(len(set(client_ids)) == len(chunks), "duplicate bubble client IDs")
    outgoing = fixture.snapshot()["outgoing"]
    sent = [message for message in outgoing if message["client_id"] in client_ids]
    require([message["client_id"] for message in sent] == client_ids, "HTTP send order/count must match audit")
    for message, chunk in zip(sent, chunks, strict=True):
        require(message["item_list"][0]["text_item"]["text"] == chunk["text"], "actual HTTP body must match audit bubble")
        require(message["to_user_id"] == incoming["from_user_id"], "recipient mismatch")
        require(message["context_token"] == incoming["context_token"], "reply context mismatch")
    require("\n".join(chunk["text"] for chunk in chunks) == delivery["deliveredText"], "reply assembly mismatch")
    original_lines = [line.rstrip().rstrip("。") for line in delivery["originalText"].splitlines()]
    require(delivery["deliveredText"].split() == "\n".join(original_lines).split(), "reply content was lost")
    return {"message_id": message_id, "event_id": event["id"], "event_type": event["type"], "event_status": event["status"],
            "binding_key": event["bindingKey"], "group_id": event["payload"]["groupId"],
            "outbox_id": outbox[0]["id"], "outbox_status": outbox[0]["status"],
            "audit_delivery_id": delivery["deliveryId"], "audit_round_id": delivery["roundId"],
            "client_ids": client_ids, "chunks": chunks, "source": delivery["source"],
            "original_text": delivery["originalText"], "delivered_text": delivery["deliveredText"]}


def acknowledged(root, fixture, cursor, message_id):
    runtime = read_json(root / "state" / "weixin-runtime.json", {})
    return (cursor in fixture.snapshot()["acknowledged_cursors"]
            and runtime.get("sync", {}).get(ACCOUNT_ID) == cursor
            and message_id in runtime.get("seen", []))


def replay(repo, root, report):
    import urllib.error
    import urllib.request

    fixture = ILinkFixture()
    base_url = fixture.start()
    processes = []

    def launch(arguments, log_name):
        command = [sys.executable, "-m", "G4W", *arguments]
        record = {"command": shlex.join(command), "exit_code": None, "stdout_stderr": log_name}
        report["commands"].append(record)
        with (root / log_name).open("w", encoding="utf-8") as stream:
            process = subprocess.Popen(command, cwd=repo, env=environment, stdout=stream, stderr=subprocess.STDOUT)
        processes.append((process, record))
        return process

    try:
        environment = isolated_environment(repo, root, base_url)
        report["environment"] = environment
        accounts = root / "state" / "accounts"
        accounts.mkdir()
        account_path = accounts / f"{ACCOUNT_ID}.json"
        account_path.write_text(json.dumps({"accountId": ACCOUNT_ID, "token": FIXTURE_TOKEN, "baseUrl": base_url}),
                                encoding="utf-8")
        account_path.chmod(0o600)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            web_port = listener.getsockname()[1]
        web = launch(["web", "--host", "127.0.0.1", "--port", str(web_port)], "web.txt")
        health_url = f"http://127.0.0.1:{web_port}/health"

        def health():
            try:
                with urllib.request.urlopen(health_url, timeout=1) as response:
                    body = json.load(response)
                    return {"status_code": response.status, "body": body} if body == {"status": "ok"} else None
            except (urllib.error.URLError, TimeoutError):
                return None

        report["health"] = {"command": f"GET {health_url}", **wait_for(health, web, "real web /health")}
        service = launch(["start"], "service.txt")
        wait_for(fixture.ready.is_set, service, "real service getupdates")
        quoted = incoming_message("recovery-private-quote", "能解释一下这条消息吗？")
        quoted["item_list"][0]["ref_msg"] = {"svr_id": "recovery-missing-original"}
        cases = [
            ("private_help", incoming_message("recovery-private-help", "/help"), "可用指令"),
            ("duplicate_ignored", incoming_message("recovery-private-help", "/help"), None),
            ("private_unreadable_quote", quoted, "我看不到你引用的那条消息，请把原文复制过来"),
            ("group_off", incoming_message("recovery-group-off", "/群唤醒 off", True), "关闭"),
            ("group_ordinary_ignored", incoming_message("recovery-group-ordinary", "这是一条不应唤醒的合成普通消息", True), None),
            ("group_status_after_off", incoming_message("recovery-group-status", "/群唤醒 status", True), "关闭"),
        ]
        report["cases"] = []
        for name, message, expected in cases:
            before = {key: len(value) for key, value in state_snapshot(root).items()}
            sent_before = len(fixture.snapshot()["outgoing"])
            cursor = fixture.feed(message)
            message_id = message["message_id"]
            wait_for(lambda: acknowledged(root, fixture, cursor, message_id), service, f"ack {cursor}")
            result = {"name": name, "cursor": cursor, "message_id": message_id, "acknowledged": True}
            if expected:
                delivery = wait_for(lambda: successful_delivery(root, fixture, message), service, name)
                require(expected in delivery["delivered_text"], f"incorrect reply: {name}")
                result["delivery"] = delivery
            else:
                after = {key: len(value) for key, value in state_snapshot(root).items()}
                require(before == after, f"filtered/duplicate message created work: {name}")
                require(sent_before == len(fixture.snapshot()["outgoing"]), f"unexpected send: {name}")
                result.update({"before": before, "after": after, "sends_before": sent_before, "sends_after": sent_before})
            result["passed"] = True
            report["cases"].append(result)
        group_config = read_json(root / "state" / "group-trigger-config.json", {})
        require(group_config["groups"][GROUP_ID]["trigger_mode"] == "disabled", "group off was not persisted")
        report["group_config"] = group_config
        report["counts"] = {key: len(value) for key, value in state_snapshot(root).items()}
        require(report["counts"] == {"events": 4, "outbox": 4, "audit": 4}, "unexpected final state counts")
        expected_ids = [client_id for case in report["cases"] if "delivery" in case for client_id in case["delivery"]["client_ids"]]
        require([message["client_id"] for message in fixture.snapshot()["outgoing"]] == expected_ids,
                "unexpected or missing HTTP sends")
        report["counts"].update(incoming=len(fixture.incoming), http_sends=len(expected_ids))
        require(not fixture.errors, "fixture protocol errors")
        stop = launch(["stop"], "stop.txt")
        require(stop.wait(timeout=20) == 0, "stop command failed")
        stop_result = read_json(root / "stop.txt", {})
        require(stop_result.get("ok") and stop_result.get("stopped") and stop_result.get("pid") == service.pid,
                "stop must target the launched service")
        report["stop"] = stop_result
        require(service.wait(timeout=20) in (0, -signal.SIGTERM), "service failed instead of requested stop")
        require(web.poll() is None, "web exited before requested shutdown")
        web.terminate()
        require(web.wait(timeout=20) in (0, -signal.SIGTERM), "web shutdown failed")
        require("Application shutdown complete" in (root / "web.txt").read_text(encoding="utf-8"), "web lifespan did not shut down")
    finally:
        for process, record in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            record["exit_code"] = process.returncode
        fixture.close()
        report["protocol"] = fixture.snapshot()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="仓库外尚不存在的目录；默认创建临时目录，失败时也保留")
    arguments = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    root = prepare_output(repo, arguments.output_dir)
    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "invocation": shlex.join([sys.executable, *sys.argv]),
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
        "source_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=repo)),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "scope": "真实 G4W web/start/stop；仅外部微信 HTTP 为本地合成夹具；无模型调用、无实号验收",
        "commands": [],
        "exit_code": 1,
    }
    try:
        replay(repo, root, report)
        report["exit_code"] = 0
    except Exception:
        report["failure_traceback"] = traceback.format_exc()
        print(report["failure_traceback"], file=sys.stderr)
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        (root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"report={root / 'report.json'} exit_code={report['exit_code']}")
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
