#!/usr/bin/env python3
"""通过隔离的本地 HTTP 应用验证计划跟进全流程。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "local-follow-up-smoke-token"
SERVER = r"""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app
from G4W.wechat.official_account import OfficialAccountCustomerService


def reply_status(self, last_customer_message_at, platform=""):
    return {
        "available": True,
        "reason": "本地烟测模拟可回复",
        "window_seconds": 48 * 60 * 60,
        "window_expires_at": "",
        "permission_state": "available",
    }


def send_text(self, follower_id, text):
    return {"msgid": "synthetic-local-reply"}


OfficialAccountCustomerService.reply_status = reply_status
OfficialAccountCustomerService.send_text = send_text
state_dir = Path(os.environ["G4W_STATE_DIR"])
app = create_app(config=Config(state_dir=state_dir))
if os.environ["G4W_SMOKE_SEED"] == "1":
    inbox = app.state.service_inbox
    now = datetime.now(timezone.utc).replace(microsecond=0)
    editable = inbox.request_handoff(
        "synthetic-followup-edit", "合成跟进设置与取消验证", "synthetic-message-edit",
        now.timestamp(), "gh-local-smoke",
    )
    scheduled = inbox.request_handoff(
        "synthetic-followup-scheduled", "合成未到期及重启验证", "synthetic-message-scheduled",
        now.timestamp(), "gh-local-smoke",
    )
    inbox.request_handoff(
        "synthetic-followup-due", "合成到期回流验证", "synthetic-message-due",
        now.timestamp(), "gh-local-smoke",
    )
uvicorn.run(
    app, host="127.0.0.1", port=int(os.environ["G4W_SMOKE_PORT"]), log_level="critical",
)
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
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read().decode("utf-8", errors="replace")

    try:
        result = json.loads(body)
    except json.JSONDecodeError:
        result = body
    return status, result


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_server(state_dir: Path, port: int, scratch: Path, *, seed: bool):
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
        if key in os.environ
    }
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": ACCESS_TOKEN,
        "G4W_WEBHOOK_TOKEN": "",
        "G4W_SMOKE_PORT": str(port),
        "G4W_SMOKE_SEED": "1" if seed else "0",
        "TZ": "UTC",
    })
    log = (scratch / f"server-{port}.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-c", SERVER],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, log


def wait_for_server(process: subprocess.Popen, base: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("隔离的本地应用未能启动。")
        try:
            status, health = request(base, "/health", authenticated=False)
            if status == 200 and health.get("status") == "ok":
                return
        except (OSError, TimeoutError, urllib.error.URLError):
            time.sleep(0.1)
    raise RuntimeError("隔离的本地应用启动超时。")


def stop_server(process: subprocess.Popen, log) -> None:
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    log.close()


def require_status(status: int, expected: int, action: str) -> None:
    assert status == expected, f"{action}应返回 HTTP {expected}，实际为 {status}。"


def find_conversation(rows: list[dict], synthetic_id: str) -> dict:
    return next(item for item in rows if item.get("follower_id") == synthetic_id)


def verify_local_time_display(console_script: str) -> None:
    helpers = re.search(
        r"  const inboxDate = \(value\) => \{.*?\n  \};\n"
        r"  const localDateTimeInputValue = \(value\) => \{.*?\n  \};",
        console_script,
        re.DOTALL,
    )
    assert helpers is not None, "控制台未提供会话日期及本地输入转换函数。"
    node = shutil.which("node")
    assert node is not None, "本地时间显示烟测需要 Node.js。"
    source = (
        f"const helpers = new Function({json.dumps(helpers.group(0))} + "
        '"; return {inboxDate, localDateTimeInputValue};")(); '
        'const value = "2026-01-02T03:04:00+00:00"; '
        'const input = helpers.localDateTimeInputValue(value); '
        'console.log(JSON.stringify({input, display: helpers.inboxDate(value), '
        'saved: new Date(input).toISOString()}));'
    )
    environment = {"PATH": os.environ.get("PATH", ""), "TZ": "Asia/Shanghai"}
    output = subprocess.run(
        [node, "-e", source],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
        timeout=10,
    ).stdout
    rendered = json.loads(output)
    assert rendered["input"] == "2026-01-02T11:04"
    assert "11:04" in rendered["display"]
    assert rendered["saved"] == "2026-01-02T03:04:00.000Z"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-follow-up-smoke-") as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        port = reserve_port()
        base = f"http://127.0.0.1:{port}"
        process, log = start_server(state_dir, port, scratch, seed=True)
        try:
            wait_for_server(process, base)
            status, _ = request(base, "/api/service-inbox", authenticated=False)
            require_status(status, 401, "未认证收件箱入口")

            status, page = request(base, "/")
            require_status(status, 200, "控制台入口")
            status, console_script = request(base, "/assets/console.js")
            require_status(status, 200, "控制台脚本入口")
            assert 'data-followup-due="due"' in page
            assert 'data-followup-due="scheduled"' in page
            assert 'follow_up_due: serviceFollowUpDue' in console_script
            assert 'followUpDueAt.type = "datetime-local"' in console_script
            assert "follow_up_due_at: followUpDueAt.value" in console_script
            assert '计划跟进时间（本地时间）' in console_script
            verify_local_time_display(console_script)
            print("本地时间：HTTP 控制台脚本验证 UTC 03:04 → Asia/Shanghai 11:04，保存后回到原 UTC 时间。")

            status, inbox = request(base, "/api/service-inbox")
            require_status(status, 200, "收件箱读取")
            all_rows = inbox["conversations"]
            editable = find_conversation(all_rows, "synthetic-followup-edit")
            scheduled = find_conversation(all_rows, "synthetic-followup-scheduled")
            due = find_conversation(all_rows, "synthetic-followup-due")
            now = datetime.now(timezone.utc).replace(microsecond=0)
            editable_due = (now + timedelta(days=3)).isoformat()
            edited_due = (now + timedelta(days=4)).isoformat()
            scheduled_due = (now + timedelta(days=1)).isoformat()

            editable_path = f"/api/service-inbox/{editable['id']}/follow-up"
            status, result = request(
                base, editable_path, method="PATCH",
                payload={"follow_up_due_at": editable_due},
            )
            require_status(status, 200, "设置跟进时间")
            assert datetime.fromisoformat(
                result["conversation"]["follow_up_due_at"],
            ) == datetime.fromisoformat(editable_due)
            status, result = request(
                base, editable_path, method="PATCH", payload={"note": "合成跟进备注"},
            )
            require_status(status, 200, "部分更新跟进备注")
            assert result["conversation"]["follow_up_due_at"] == editable_due
            status, _ = request(
                base, editable_path, method="PATCH",
                payload={"follow_up_due_at": "2026-12-17T09:30:00"},
            )
            require_status(status, 422, "拒绝无时区跟进时间")
            status, result = request(
                base, editable_path, method="PATCH",
                payload={"follow_up_due_at": edited_due},
            )
            require_status(status, 200, "修改跟进时间")
            assert datetime.fromisoformat(
                result["conversation"]["follow_up_due_at"],
            ) == datetime.fromisoformat(edited_due)
            status, result = request(
                base, editable_path, method="PATCH",
                payload={"follow_up_due_at": None},
            )
            require_status(status, 200, "取消跟进时间")
            assert result["conversation"]["follow_up_due_at"] is None
            assert result["conversation"]["follow_up_note"] == "合成跟进备注"
            assert result["conversation"]["follow_up_status"] == "todo"
            print("设置/修改/取消：HTTP 200；部分更新保留计划时间和备注；无时区输入 HTTP 422。")

            scheduled_path = f"/api/service-inbox/{scheduled['id']}/follow-up"
            status, result = request(
                base, scheduled_path, method="PATCH",
                payload={"follow_up_due_at": scheduled_due},
            )
            require_status(status, 200, "设置未到期跟进")
            assert datetime.fromisoformat(
                result["conversation"]["follow_up_due_at"],
            ) == datetime.fromisoformat(scheduled_due)
            status, scheduled_inbox = request(
                base, "/api/service-inbox?follow_up_due=scheduled",
            )
            require_status(status, 200, "未到期跟进入口")
            scheduled_row = find_conversation(
                scheduled_inbox["conversations"], "synthetic-followup-scheduled",
            )
            assert scheduled_row["id"] == scheduled["id"]
            status, due_inbox = request(base, "/api/service-inbox?follow_up_due=due")
            require_status(status, 200, "到期跟进入口")
            assert all(
                item["id"] != scheduled["id"] for item in due_inbox["conversations"]
            )
            status, pending_inbox = request(base, "/api/service-inbox?status=pending")
            require_status(status, 200, "待处理会话入口")
            assert all(item["id"] != scheduled["id"] for item in pending_inbox["conversations"])
            assert any(item["id"] == editable["id"] for item in pending_inbox["conversations"])
            assert all(
                item["id"] != editable["id"] for item in scheduled_inbox["conversations"]
            )
            print("未到期入口：scheduled 可见、due/pending 隐藏；取消后原会话返回 pending。")

            due_after = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()
            status, _ = request(
                base, f"/api/service-inbox/{due['id']}/follow-up", method="PATCH",
                payload={"follow_up_due_at": due_after},
            )
            require_status(status, 200, "安排即将到期的跟进")
            status, before_due = request(base, "/api/service-inbox?follow_up_due=scheduled")
            require_status(status, 200, "到期前的计划入口")
            assert find_conversation(
                before_due["conversations"], "synthetic-followup-due",
            )["id"] == due["id"]
            status, pending_inbox = request(base, "/api/service-inbox?status=pending")
            require_status(status, 200, "到期前的待处理入口")
            assert all(item["id"] != due["id"] for item in pending_inbox["conversations"])
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                status, due_inbox = request(base, "/api/service-inbox?follow_up_due=due")
                require_status(status, 200, "等待实际到期回流")
                if any(item["id"] == due["id"] for item in due_inbox["conversations"]):
                    break
                time.sleep(0.2)
            else:
                raise AssertionError("实际到期后，原会话未回到已到期入口。")
            status, after_due = request(base, "/api/service-inbox?follow_up_due=scheduled")
            require_status(status, 200, "到期后的计划入口")
            assert all(item["id"] != due["id"] for item in after_due["conversations"])
            status, pending_inbox = request(base, "/api/service-inbox?status=pending")
            require_status(status, 200, "到期后的待处理入口")
            assert any(item["id"] == due["id"] for item in pending_inbox["conversations"])
            print("到期回流：等待真实时钟越过截止时间，同一会话 scheduled → due/pending，未改状态文件。")

            stop_server(process, log)
            process, log = start_server(state_dir, port, scratch, seed=False)
            wait_for_server(process, base)
            status, restarted_inbox = request(
                base, "/api/service-inbox?follow_up_due=scheduled",
            )
            require_status(status, 200, "重启后未到期跟进入口")
            restored = find_conversation(
                restarted_inbox["conversations"], "synthetic-followup-scheduled",
            )
            assert restored["id"] == scheduled["id"]
            assert datetime.fromisoformat(
                restored["follow_up_due_at"],
            ) == datetime.fromisoformat(scheduled_due)
            print("重启回读：停止并重启 HTTP 进程，同一状态目录恢复原会话及计划时间。")

            conversation_path = f"/api/service-inbox/{restored['id']}"
            status, claimed = request(
                base, f"/api/service-inbox/{restored['id']}/claim",
                method="POST", payload={"operator": "合成烟测客服"},
            )
            require_status(status, 200, "领取跟进会话")
            assert claimed["conversation"]["status"] == "active"
            status, reply = request(
                base, f"/api/service-inbox/{restored['id']}/reply",
                method="POST", payload={"text": "合成烟测回复，不会发送至微信。"},
            )
            require_status(status, 200, "本地模拟回复")
            assert reply["sent"] is True
            assert reply["conversation"]["status"] == "active"
            assert reply["conversation"]["follow_up_due_at"] == scheduled_due
            assert [message["role"] for message in reply["conversation"]["messages"]] == [
                "customer", "operator",
            ]
            status, detail = request(base, conversation_path)
            require_status(status, 200, "回复后的会话状态回读")
            assert detail["conversation"]["follow_up_due_at"] == scheduled_due
            assert detail["conversation"]["messages"][-1]["role"] == "operator"
            status, active_inbox = request(
                base, "/api/service-inbox?status=active&sort_by=unanswered",
            )
            require_status(status, 200, "回复后的未答列表同步")
            replied = find_conversation(
                active_inbox["conversations"], "synthetic-followup-scheduled",
            )
            assert replied["unanswered_since"] is None
            assert replied["unanswered_seconds"] is None
            print("回复后同步：领取及回复 HTTP 200；保留计划时间和原消息，详情/列表均为 active，未答计时清空。")
        finally:
            if process.poll() is None:
                stop_server(process, log)

    print(
        "会话跟进 HTTP 实跑通过：设置/修改/取消、本地时间、未到期入口、到期回流、"
        "重启回读与回复后同步均正常；仅使用合成数据，外发已隔离。",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
