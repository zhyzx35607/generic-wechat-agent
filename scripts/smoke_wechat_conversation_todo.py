#!/usr/bin/env python3
"""通过隔离的微信回调与咨询 API 验证会话待办提取。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone


_WORKSPACE = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "smoke-wechat-conversation-todo-token"
CALLBACK_TOKEN = "smoke-wechat-conversation-todo-callback-token"
PLATFORM = "gh-smoke-conversation-todo"
EMPTY_CONVERSATION_ID = "smoke-wechat-conversation-todo-empty"
EXTRACT_TODOS_PATH = "/api/service-inbox/{conversation_id}/todos"

SELECTED_QUOTE = "请陈可欣负责在12月20日前提供「蓝鲸计划」预算表，编号WETODO-SELECTED-928。"
OTHER_QUOTE = "请周逸凡负责在12月22日前发送「松果项目」验收清单，编号WETODO-OTHER-417。"
NO_TODO_MESSAGE = "谢谢，我先了解一下贵司的服务范围。"


def _free_port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return int(server.getsockname()[1])


def _request(
    base_url: str,
    method: str,
    path: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}", data=data, headers=headers or {}, method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _wait_for_server(base_url: str, process: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            logs = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"G4W 进程已退出，启动日志：\n{logs}")
        try:
            status, _ = _request(base_url, "GET", "/health")
            if status == 200:
                return
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.2)
    logs = log_path.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"等待 G4W 启动超时，启动日志：\n{logs}")


def _verify_console_entry(base_url: str) -> None:
    page_status, page_content = _request(base_url, "GET", "/")
    if page_status != 200:
        raise RuntimeError(f"控制台首页返回 HTTP {page_status}。")
    page = page_content.decode("utf-8", errors="replace")
    if 'id="service-inbox-detail"' not in page or 'src="/assets/console.js"' not in page:
        raise AssertionError("控制台首页未加载咨询详情区域或控制台脚本。")

    script_status, script_content = _request(base_url, "GET", "/assets/console.js")
    if script_status != 200:
        raise RuntimeError(f"控制台脚本返回 HTTP {script_status}。")
    script = script_content.decode("utf-8", errors="replace")
    if 'extractTodos.textContent = "提取待办"' not in script:
        raise AssertionError("控制台脚本未提供提取待办入口。")
    if '"/api/service-inbox/" + encodeURIComponent(conversationId) + "/todos"' not in script:
        raise AssertionError("控制台提取入口未连接待办 API。")


def _json_request(
    base_url: str,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> dict:
    status, content = _request(base_url, method, path, headers=headers)
    if status != 200:
        raise RuntimeError(
            f"{method} {path} 返回 HTTP {status}：{content.decode('utf-8', errors='replace')}"
        )
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{method} {path} 未返回 JSON：{content.decode(errors='replace')}") from error
    if not isinstance(payload, dict):
        raise RuntimeError(f"{method} {path} 应返回 JSON 对象：{payload}")
    return payload


def _signed_query() -> str:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hashlib.sha1("".join(sorted((CALLBACK_TOKEN, timestamp, nonce))).encode()).hexdigest()
    return urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})


def _message_xml(sender: str, text: str, message_id: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", PLATFORM),
        ("FromUserName", sender),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _send_message(base_url: str, sender: str, text: str, message_id: str) -> str:
    status, content = _request(
        base_url,
        "POST",
        f"/wechat/callback?{_signed_query()}",
        data=_message_xml(sender, text, message_id),
        headers={"Content-Type": "application/xml; charset=utf-8"},
    )
    if status != 200:
        raise RuntimeError(
            f"微信回调返回 HTTP {status}：{content.decode('utf-8', errors='replace')}"
        )
    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise RuntimeError(f"微信回调未返回预期文本 XML：{content.decode(errors='replace')}") from error
    return root.findtext("Content", default="").strip()


def _ingest_conversation(base_url: str, sender: str, prefix: str, messages: tuple[str, ...]) -> str:
    handoff_reply = _send_message(base_url, sender, "转人工", f"{prefix}-handoff")
    if "已为您转交人工客服" not in handoff_reply:
        raise RuntimeError(f"未创建人工咨询会话：{handoff_reply}")
    for index, message in enumerate(messages, start=1):
        _send_message(base_url, sender, message, f"{prefix}-message-{index}")
    inbox = _json_request(
        base_url,
        "GET",
        "/api/service-inbox",
        headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
    )
    matching = [
        item for item in inbox.get("conversations", [])
        if item.get("follower_id") == sender and item.get("platform") == PLATFORM
    ]
    if len(matching) != 1:
        raise RuntimeError(f"应只找到一条 {sender} 的合成会话：{matching}")
    return matching[0]["id"]


def _seed_empty_conversation(state_dir: Path) -> None:
    state_path = state_dir / "service-inbox.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    timestamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    state.setdefault("conversations", []).append({
        "id": EMPTY_CONVERSATION_ID,
        "follower_id": "openid-smoke-todo-empty",
        "platform": PLATFORM,
        "status": "pending",
        "assigned_to": "",
        "follow_up_status": "todo",
        "follow_up_assignee": "",
        "follow_up_note": "",
        "pinned": False,
        "unread": False,
        "messages": [],
        "created_at": timestamp,
        "updated_at": timestamp,
        "closed_at": "",
        "last_customer_message_at": "",
        "last_message_at": timestamp,
        "reply_availability": {
            "available": False,
            "reason": "烟测中的空会话。",
            "platform": PLATFORM,
            "window_seconds": 0,
            "checked_at": timestamp,
        },
    })
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract(base_url: str, conversation_id: str) -> dict:
    path = EXTRACT_TODOS_PATH.replace("{conversation_id}", urllib.parse.quote(conversation_id, safe=""))
    payload = _json_request(
        base_url,
        "POST",
        path,
        headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
    )
    if not isinstance(payload.get("notice"), str) or not isinstance(payload.get("items"), list):
        raise RuntimeError(f"待办结果缺少 notice 或 items 数组：{payload}")
    if not all(isinstance(item, dict) for item in payload["items"]):
        raise RuntimeError(f"待办条目应为对象：{payload}")
    return payload


def _assert_explicit_todo(
    payload: dict,
    *,
    owner: str,
    deadline: str,
    quote: str,
    message_id: str,
    absent_marker: str,
) -> None:
    if len(payload["items"]) != 1:
        raise AssertionError(f"应提取一条明确待办：{payload}")
    todo = payload["items"][0]
    if todo.get("assignee") != owner:
        raise AssertionError(f"待办负责人不匹配：{todo}")
    if todo.get("time_requirement") != deadline:
        raise AssertionError(f"待办期限不匹配：{todo}")
    if not todo.get("task"):
        raise AssertionError(f"待办内容为空：{todo}")
    if todo.get("source_text") != quote:
        raise AssertionError(f"待办证据未精确引用原始消息：{todo}")
    if todo.get("source_message_id") != message_id:
        raise AssertionError(f"待办来源消息编号不匹配：{todo}")
    if absent_marker in json.dumps(payload, ensure_ascii=False):
        raise AssertionError(f"检测到其他会话的内容泄漏：{absent_marker}")


def _run_flow(base_url: str, state_dir: Path) -> None:
    selected_prefix = "todo-selected"
    other_prefix = "todo-other"
    no_todo_prefix = "todo-none"
    selected_id = _ingest_conversation(
        base_url, "openid-smoke-todo-selected", selected_prefix, (SELECTED_QUOTE,),
    )
    other_id = _ingest_conversation(
        base_url, "openid-smoke-todo-other", other_prefix, (OTHER_QUOTE,),
    )
    no_todo_id = _ingest_conversation(
        base_url, "openid-smoke-todo-none", no_todo_prefix, (NO_TODO_MESSAGE,),
    )
    if len({selected_id, other_id, no_todo_id}) != 3:
        raise AssertionError("合成咨询会话必须相互隔离。")
    _seed_empty_conversation(state_dir)

    unauthorized_path = EXTRACT_TODOS_PATH.replace(
        "{conversation_id}", urllib.parse.quote(selected_id, safe=""),
    )
    unauthorized_status, _ = _request(base_url, "POST", unauthorized_path)
    if unauthorized_status != 401:
        raise AssertionError(f"未认证的待办提取请求应返回 HTTP 401，实际为 {unauthorized_status}。")

    selected = _extract(base_url, selected_id)
    other = _extract(base_url, other_id)
    _assert_explicit_todo(
        selected,
        owner="陈可欣",
        deadline="12月20日前",
        quote=SELECTED_QUOTE,
        message_id=f"{selected_prefix}-message-1",
        absent_marker="WETODO-OTHER-417",
    )
    _assert_explicit_todo(
        other,
        owner="周逸凡",
        deadline="12月22日前",
        quote=OTHER_QUOTE,
        message_id=f"{other_prefix}-message-1",
        absent_marker="WETODO-SELECTED-928",
    )

    no_todo = _extract(base_url, no_todo_id)
    if no_todo["items"] != []:
        raise AssertionError(f"不明确的咨询不应补造待办：{no_todo}")
    if no_todo["notice"] != "未发现明确待办。":
        raise AssertionError(f"无明确待办提示不匹配：{no_todo}")

    empty = _extract(base_url, EMPTY_CONVERSATION_ID)
    if empty["items"] != []:
        raise AssertionError(f"空会话不应补造待办：{empty}")
    if empty["notice"] != "没有可用于整理的消息。":
        raise AssertionError(f"空会话提示不匹配：{empty}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-conversation-todo-smoke-") as temp_dir:
        temporary_root = Path(temp_dir)
        state_dir = temporary_root / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        log_path = temporary_root / "server.log"
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment.update({
            "G4W_STATE_DIR": str(state_dir),
            "G4W_WEB_TOKEN": ACCESS_TOKEN,
            "G4W_WECHAT_CALLBACK_TOKEN": CALLBACK_TOKEN,
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        with log_path.open("w", encoding="utf-8") as log_file:
            process = subprocess.Popen(
                [sys.executable, "-m", "G4W", "web", "--host", "127.0.0.1", "--port", str(port)],
                cwd=_WORKSPACE,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                _wait_for_server(base_url, process, log_path)
                _verify_console_entry(base_url)
                _run_flow(base_url, state_dir)
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

    print("微信会话待办提取 HTTP 冒烟验证通过：回调入箱、待办字段与原文证据、会话隔离、认证及空结果提示均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
