#!/usr/bin/env python3
"""启动隔离的本地后台，实测定时消息的创建、修改、取消和到期发送。"""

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
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SERVER = """
import os, time
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ['G4W_STATE_DIR'])
config = Config(state_dir=state_dir, wechat_app_id='local-smoke', wechat_app_secret='local-smoke')
app = create_app(config=config)
app.state.service_inbox.request_handoff(
    'openid-local-scheduled-post', '本地定时消息实跑', 'smoke-inbound', time.time(), 'gh-local-smoke'
)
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
    scratch_root = ROOT / ".tmp-scheduled-posts-smoke"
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
        "G4W_BROADCAST_SEND_MODE": "local",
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
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"本地后台提前退出，请查看 {log.name}。")
            try:
                status, _ = request(base, "/health")
                if status == 200:
                    break
            except (OSError, TimeoutError, urllib.error.URLError):
                time.sleep(0.1)
        else:
            raise RuntimeError("本地后台未能在 20 秒内启动。")

        page_status, page = request(base, "/scheduled-posts")
        assert page_status == 200 and "定时" in page, "定时消息管理页面没有正常呈现。"
        _, user_result = request(base, "/api/broadcast-users")
        user = next(item for item in user_result["users"] if item["id"] == "openid-local-scheduled-post")
        payload = {
            "title": "本地定时消息冒烟验证",
            "content": "创建后会修改；应仅发送修改后的内容。",
            "recipients": [{"id": user["id"], "name": "本地测试用户"}],
            "send_at": time.time() + 3600,
        }
        status, preview = request(base, "/api/scheduled-posts/preview", method="POST", payload=payload)
        assert status == 200 and preview["preview"]["content"] == payload["content"]
        status, created = request(base, "/api/scheduled-posts", method="POST", payload=payload)
        assert status == 201 and created["status"] == "scheduled"
        job_id = created["id"]

        edited_payload = {
            **payload,
            "title": "本地定时消息已修改",
            "content": "实跑成功：只有修改后的内容被本地发送。",
            "send_at": time.time() + 3,
        }
        status, edited = request(
            base, f"/api/scheduled-posts/{job_id}", method="PUT", payload=edited_payload,
        )
        assert status == 200 and edited["content"] == edited_payload["content"]

        cancel_payload = {**payload, "title": "本地取消验证", "send_at": time.time() + 3600}
        _, cancel_job = request(base, "/api/scheduled-posts", method="POST", payload=cancel_payload)
        status, cancelled = request(
            base, f"/api/scheduled-posts/{cancel_job['id']}/cancel", method="POST", payload={},
        )
        assert status == 200 and cancelled["status"] == "cancelled"

        deadline = time.monotonic() + 15
        sent = None
        while time.monotonic() < deadline:
            _, sent = request(base, f"/api/scheduled-posts/{job_id}")
            if sent["status"] in {"sent", "failed", "partial"}:
                break
            time.sleep(0.2)
        assert sent and sent["status"] == "sent", f"到期任务未成功发送：{sent}"
        assert sent["results"][0]["status"] == "sent" and sent["sent_count"] == 1

        deliveries_path = state_dir / "scheduled-posts-local-deliveries.jsonl"
        deliveries = [json.loads(line) for line in deliveries_path.read_text(encoding="utf-8").splitlines()]
        assert deliveries == [{
            "user_id": user["id"],
            "content": edited_payload["content"],
            "sent_at": deliveries[0]["sent_at"],
            "status": "sent",
        }], f"本地发送回执与预期不符：{deliveries}"
        _, jobs = request(base, "/api/scheduled-posts")
        status_by_id = {item["id"]: item["status"] for item in jobs["schedules"]}
        assert status_by_id[job_id] == "sent" and status_by_id[cancel_job["id"]] == "cancelled"
        print("定时消息实跑通过：页面、预览、创建、修改、取消、到期发送及本地发送回执均正常。")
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
