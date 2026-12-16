#!/usr/bin/env python3
"""Start an isolated local app and exercise handoff preview and export over HTTP."""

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
ACCESS_TOKEN = "local-handoff-export-smoke-token"
SERVER = """
import os, time
from datetime import datetime, timezone
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ['G4W_STATE_DIR'])
app = create_app(config=Config(state_dir=state_dir))
now = datetime.now(timezone.utc).isoformat()
app.state.service_inbox.request_handoff(
    'openid-selected-handoff',
    '麻烦帮我查询订单 SELECTED-HANDOFF-MESSAGE，联系电话 13800138000，请今天回复。',
    'selected-handoff-message', now, 'gh-local-smoke',
)
app.state.service_inbox.request_handoff(
    'openid-unrelated-handoff',
    '请帮我查询订单 UNRELATED-HANDOFF-MESSAGE，请明天回复。',
    'unrelated-handoff-message', now, 'gh-local-smoke',
)
uvicorn.run(app, host='127.0.0.1', port=int(os.environ['G4W_SMOKE_PORT']), log_level='warning')
"""


def request(base: str, path: str, *, method: str = "GET", payload=None, authenticated: bool = True):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if authenticated:
        headers["Authorization"] = f"Bearer {ACCESS_TOKEN}"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status = response.status
            body = response.read().decode("utf-8")
            response_headers = response.headers
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read().decode("utf-8", errors="replace")
        response_headers = exc.headers

    if body.startswith(("{", "[")):
        try:
            result = json.loads(body)
        except json.JSONDecodeError:
            result = body
    else:
        result = body
    return status, result, response_headers


def main() -> int:
    scratch = Path(tempfile.mkdtemp(
        prefix="g4w-handoff-export-",
        dir=os.environ.get("TMPDIR") or tempfile.gettempdir(),
    ))
    state_dir = scratch / "state"
    state_dir.mkdir()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    base = f"http://127.0.0.1:{port}"
    env = {key: value for key, value in os.environ.items() if not key.startswith("G4W_")}
    env.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": ACCESS_TOKEN,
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
            return (scratch / "server.log").read_text(encoding="utf-8", errors="replace")[-5000:]

        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"本地后台提前退出：\n{server_log_tail()}")
            try:
                status, health, _ = request(base, "/health", authenticated=False)
                if status == 200 and health.get("status") == "ok":
                    break
            except (OSError, TimeoutError, urllib.error.URLError):
                time.sleep(0.1)
        else:
            raise RuntimeError(f"本地后台未能在 60 秒内启动：\n{server_log_tail()}")

        status, _, _ = request(base, "/api/service-inbox", authenticated=False)
        assert status == 401, f"收件箱 API 应要求认证，实际返回 HTTP {status}。"

        status, inbox, _ = request(base, "/api/service-inbox")
        assert status == 200, f"读取收件箱失败，返回 HTTP {status}。"
        selected = next(
            item for item in inbox["conversations"]
            if item.get("follower_id") == "openid-selected-handoff"
        )
        unrelated = next(
            item for item in inbox["conversations"]
            if item.get("follower_id") == "openid-unrelated-handoff"
        )
        conversation_id = selected["id"]
        preview_path = f"/api/service-inbox/{conversation_id}/handoff/preview"
        export_path = f"/api/service-inbox/{conversation_id}/handoff/export"

        status, _, _ = request(base, preview_path, method="POST", payload={}, authenticated=False)
        assert status == 401, f"未认证的预览请求应返回 401，实际返回 HTTP {status}。"
        status, _, _ = request(
            base, export_path, method="POST", payload={"digest": "0" * 64}, authenticated=False,
        )
        assert status == 401, f"未认证的导出请求应返回 401，实际返回 HTTP {status}。"

        state_path = state_dir / "service-inbox.json"
        original_state = state_path.read_bytes()
        status, preview, _ = request(base, preview_path, method="POST", payload={})
        assert status == 200, f"预览请求失败，返回 HTTP {status}: {preview}"
        assert preview["conversation_id"] == conversation_id
        assert preview["redacted"] is True
        assert isinstance(preview.get("digest"), str) and len(preview["digest"]) == 64

        markdown = preview["markdown"]
        assert markdown.startswith("# 会话交接单\n")
        assert "## 会话信息" in markdown and "## 显式待办" in markdown
        assert f"会话标识：{conversation_id}" in markdown
        assert "客户标识：已脱敏" in markdown
        assert "内容：麻烦帮我查询订单 SELECTED-HANDOFF-MESSAGE，联系电话 已脱敏，请今天回复。" in markdown
        assert "SELECTED-HANDOFF-MESSAGE" in markdown
        assert "UNRELATED-HANDOFF-MESSAGE" not in markdown
        assert unrelated["id"] not in markdown
        assert "openid-selected-handoff" not in markdown
        assert "openid-unrelated-handoff" not in markdown
        assert "13800138000" not in markdown

        status, exported, headers = request(
            base, export_path, method="POST", payload={"digest": preview["digest"]},
        )
        assert status == 200, f"导出请求失败，返回 HTTP {status}: {exported}"
        assert exported == markdown, "导出内容应与对应预览完全一致。"
        assert headers.get_content_type() == "text/markdown"
        assert headers.get("Content-Disposition", "").startswith("attachment;")
        assert "service-handoff.md" in headers.get("Content-Disposition", "")
        assert conversation_id not in headers.get("Content-Disposition", "")
        assert "openid-selected-handoff" not in headers.get("Content-Disposition", "")
        assert state_path.read_bytes() == original_state, "预览和导出不应修改服务会话。"

        status, claimed, _ = request(
            base,
            f"/api/service-inbox/{conversation_id}/claim",
            method="POST",
            payload={"operator": "本地冒烟验证"},
        )
        assert status == 200, f"修改会话状态失败，返回 HTTP {status}: {claimed}"
        status, stale, _ = request(
            base, export_path, method="POST", payload={"digest": preview["digest"]},
        )
        assert status == 409, f"旧摘要导出应返回 HTTP 409，实际返回 HTTP {status}: {stale}"
        assert "重新预览" in stale.get("detail", "")

        print("会话交接单实跑通过：认证、收件箱选择、敏感信息脱敏、仅导出所选会话、预览/导出一致和过期摘要拒绝均正常。")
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


if __name__ == "__main__":
    raise SystemExit(main())
