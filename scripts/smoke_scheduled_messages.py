#!/usr/bin/env python3
"""启动隔离的本地应用，验证会话预约消息的编辑、取消和自动发送。"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SERVER = """
import json, os, time
from pathlib import Path
import uvicorn
import G4W.wechat.official_account as official_account
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ['G4W_STATE_DIR'])

class LocalResponse:
    status_code = 200
    def __init__(self, body): self.body = body
    def json(self): return self.body

def local_get(url, **kwargs):
    if not url.endswith('/token'):
        raise AssertionError('预约消息调用了意外的微信令牌接口。')
    return LocalResponse({'access_token': 'local-smoke-token', 'expires_in': 7200})

def local_post(url, **kwargs):
    if not url.endswith('/message/custom/send'):
        raise AssertionError('预约消息调用了意外的微信接口。')
    payload = kwargs['json']
    with (state_dir / 'wechat-sends.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({
            'url': url, 'user_id': payload['touser'],
            'content': payload['text']['content'],
        }, ensure_ascii=False) + '\\n')
    return LocalResponse({'errcode': 0, 'errmsg': 'ok', 'msgid': 'local-smoke-message'})

official_account.requests.get = local_get
official_account.requests.post = local_post
config = Config(state_dir=state_dir, wechat_app_id='local-smoke', wechat_app_secret='local-smoke')
app = create_app(config=config)
conversation = app.state.service_inbox.request_handoff(
    'openid-local-scheduled-message', '本地预约消息冒烟验证', 'smoke-scheduled-inbound',
    time.time(), 'gh-local-smoke'
)
app.state.service_inbox.claim(conversation['id'], '本地冒烟验证')
uvicorn.run(app, host='127.0.0.1', port=int(os.environ['G4W_SMOKE_PORT']), log_level='warning')
"""


def request(base: str, path: str, *, method: str = "GET", payload=None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body.startswith(("{", "[")) else body
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{method} {path} 返回 HTTP {exc.code}: {detail}") from exc


def main() -> int:
    scratch_root = ROOT / ".tmp-scheduled-messages-smoke"
    scratch_root.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="run-", dir=scratch_root))
    state_dir = scratch / "state"
    state_dir.mkdir()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = {key: value for key, value in os.environ.items() if not key.startswith("G4W_")}
    env.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": "",
        "G4W_WEBHOOK_TOKEN": "",
        "G4W_SMOKE_PORT": str(port),
    })
    log = (scratch / "server.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-c", SERVER], cwd=ROOT, env=env,
        stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        def server_log_tail() -> str:
            log.flush()
            return (scratch / "server.log").read_text(encoding="utf-8", errors="replace")[-4000:]

        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"本地后台提前退出：\n{server_log_tail()}")
            try:
                request(base, "/health")
                break
            except (OSError, TimeoutError, urllib.error.URLError):
                time.sleep(0.1)
        else:
            raise RuntimeError(f"本地后台未能在 60 秒内启动：\n{server_log_tail()}")

        _, inbox = request(base, "/api/service-inbox?status=active")
        conversation = next(
            item for item in inbox["conversations"]
            if item.get("follower_id") == "openid-local-scheduled-message"
        )
        conversation_id = conversation["id"]
        schedules_path = f"/api/service-inbox/{conversation_id}/scheduled-messages"

        def schedules():
            _, result = request(base, schedules_path)
            return result if isinstance(result, list) else result.get("items", [])

        create_payload = {
            "text": "此内容会被编辑，不应发送。",
            "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            "operator": "本地冒烟验证",
        }
        status, _ = request(
            base, f"/api/service-inbox/{conversation_id}/scheduled-messages",
            method="POST", payload=create_payload,
        )
        assert status in {200, 201}, "创建预约消息应返回成功。"
        created = next(item for item in schedules() if item["text"] == create_payload["text"])
        assert created["status"] == "scheduled"
        message_id = created["id"]

        final_text = "冒烟验证通过：计划消息由真实调度器自动发送。"
        edited_payload = {
            "text": final_text,
            "scheduled_at": (datetime.now(timezone.utc) + timedelta(seconds=3)).isoformat(),
            "operator": "本地冒烟验证",
        }
        status, edited = request(
            base, f"{schedules_path}/{message_id}", method="PUT", payload=edited_payload,
        )
        assert status == 200 and edited["text"] == final_text

        cancel_payload = {
            **create_payload,
            "text": "此计划将取消。",
        }
        status, _ = request(base, schedules_path, method="POST", payload=cancel_payload)
        assert status in {200, 201}, "创建待取消的预约消息应返回成功。"
        cancel_job = next(item for item in schedules() if item["text"] == cancel_payload["text"])
        status, _ = request(
            base, f"{schedules_path}/{cancel_job['id']}", method="DELETE",
        )
        assert status in {200, 204}
        assert next(item for item in schedules() if item["id"] == cancel_job["id"])["status"] == "cancelled"

        deadline = time.monotonic() + 15
        sent = None
        while time.monotonic() < deadline:
            sent = next(item for item in schedules() if item["id"] == message_id)
            if sent["status"] in {"sent", "failed"}:
                break
            time.sleep(0.2)
        assert sent and sent["status"] == "sent", f"到期消息未成功发送：{sent}"
        assert sent["result"]["status"] == "sent", f"发送结果未记录：{sent}"

        _, details = request(base, f"/api/service-inbox/{conversation_id}")
        replies = [
            item.get("text") for item in details["conversation"].get("messages", [])
            if item.get("role") in {"operator", "agent"}
        ]
        assert final_text in replies, f"预约消息没有进入会话发送记录：{replies}"
        deliveries = [json.loads(line) for line in (state_dir / "wechat-sends.jsonl").read_text(encoding="utf-8").splitlines()]
        assert deliveries == [{
            "url": "https://api.weixin.qq.com/cgi-bin/message/custom/send",
            "user_id": conversation["follower_id"],
            "content": final_text,
        }], f"实际客服发送流程回执与预期不符：{deliveries}"
        final_schedules = {item["id"]: item for item in schedules()}
        assert final_schedules[message_id]["status"] == "sent"
        assert final_schedules[cancel_job["id"]]["status"] == "cancelled"
        print("会话预约消息实跑通过：创建、修改、取消、自动到时发送和会话结果记录均正常。")
        return 0
    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log.close()
        shutil.rmtree(scratch, ignore_errors=True)
        try:
            scratch_root.rmdir()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
