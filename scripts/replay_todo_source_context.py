#!/usr/bin/env python3
"""Replay synthetic WeChat conversations to verify todo source context."""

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
ACCESS_TOKEN = "replay-todo-source-context-access-token"
CALLBACK_TOKEN = "replay-todo-source-context-callback-token"
PLATFORM = "gh-replay-todo-source-context"
SHARED_TODO_TEXT = "请陈可欣负责在12月20日前提供「蓝鲸计划」预算表，编号WETODO-SHARED-928。"
CORRECTION_TEXTS = {
    "alpha": "补充说明：蓝鲸计划预算表期限调整为12月23日，编号WETODO-CORRECTION-ALPHA。",
    "beta": "补充说明：蓝鲸计划预算表期限调整为12月26日，编号WETODO-CORRECTION-BETA。",
}
TODO_PATH = "/api/service-inbox/{conversation_id}/todos"
CONTEXT_PATH = "/api/service-inbox/{conversation_id}/messages/{message_id}/context"


class ReplayEvidence:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.log_path = directory / "replay.jsonl"
        self._log = self.log_path.open("w", encoding="utf-8")
        self.events: list[dict] = []
        self.screenshots: list[str] = []

    def record(self, event: dict) -> None:
        self.events.append(event)
        self._log.write(json.dumps(_sanitized_event(event), ensure_ascii=False) + "\n")
        self._log.flush()

    def close(self, status: str, error: str = "") -> None:
        self._log.close()
        revision = next(
            (event for event in self.events if event.get("type") == "git_revision"),
            {},
        )
        summary = {
            "status": status,
            "error": error,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "head_sha": revision.get("head_sha"),
            "worktree_clean_at_start": revision.get("worktree_clean"),
            "event_count": len(self.events),
            "log": self.log_path.name,
            "console_evidence": ["console-index.html", "console.js"],
            "ui_screenshots": self.screenshots,
            "server_logs": ["server-before-restart.log", "server-after-restart.log"],
        }
        (self.directory / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )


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


def _wait_for_server(base_url: str, process: subprocess.Popen, log_path: Path) -> int:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            logs = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"G4W 进程已退出，启动日志：\n{logs}")
        try:
            status, _ = _request(base_url, "GET", "/health")
            if status == 200:
                return status
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.2)
    logs = log_path.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"等待 G4W 启动超时，启动日志：\n{logs}")


def _start_server(
    state_dir: Path,
    evidence: ReplayEvidence,
    label: str,
) -> tuple[subprocess.Popen, str]:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": ACCESS_TOKEN,
        "G4W_WECHAT_CALLBACK_TOKEN": CALLBACK_TOKEN,
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    log_path = evidence.directory / f"server-{label}.log"
    command = [
        sys.executable, "-m", "G4W", "web", "--host", "127.0.0.1", "--port", str(port),
    ]
    with log_path.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            command,
            cwd=_WORKSPACE,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
    health_status = _wait_for_server(base_url, process, log_path)
    evidence.record({
        "type": "application_start",
        "label": label,
        "command": [Path(command[0]).name, *command[1:]],
        "health_path": "/health",
        "health_status": health_status,
    })
    return process, base_url


def _stop_server(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _json_request(
    base_url: str,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    expected_status: int = 200,
) -> tuple[int, dict]:
    status, content = _request(base_url, method, path, headers=headers)
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"{method} {path} 未返回 JSON：{content.decode('utf-8', errors='replace')}"
        ) from error
    if status != expected_status:
        raise RuntimeError(f"{method} {path} 返回 HTTP {status}：{payload}")
    if not isinstance(payload, dict):
        raise RuntimeError(f"{method} {path} 应返回 JSON 对象：{payload}")
    return status, payload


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


def _send_message(
    base_url: str,
    sender: str,
    text: str,
    message_id: str,
    evidence: ReplayEvidence,
) -> None:
    status, content = _request(
        base_url,
        "POST",
        f"/wechat/callback?{_signed_query()}",
        data=_message_xml(sender, text, message_id),
        headers={"Content-Type": "application/xml; charset=utf-8"},
    )
    if status != 200:
        raise RuntimeError(f"微信回调返回 HTTP {status}：{content.decode('utf-8', errors='replace')}")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise RuntimeError(f"微信回调未返回预期 XML：{content.decode(errors='replace')}") from error
    reply = root.findtext("Content", default="").strip()
    if message_id.endswith("-handoff") and "已为您转交人工客服" not in reply:
        raise RuntimeError(f"未创建人工咨询会话：{reply}")
    evidence.record({
        "type": "wechat_callback",
        "path": "/wechat/callback",
        "status": status,
        "message_id": message_id,
        "text": text,
        "reply": reply,
    })


def _api_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {ACCESS_TOKEN}"}


def _find_conversation(base_url: str, sender: str, evidence: ReplayEvidence) -> str:
    path = "/api/service-inbox"
    status, payload = _json_request(base_url, "GET", path, headers=_api_headers())
    matches = [
        item for item in payload.get("conversations", [])
        if item.get("follower_id") == sender and item.get("platform") == PLATFORM
    ]
    if len(matches) != 1:
        raise AssertionError(f"应只找到一条 {sender} 的合成会话：{matches}")
    evidence.record({"type": "http", "method": "GET", "path": path, "status": status,
                     "operation": "locate_synthetic_conversation", "payload": matches[0]})
    return matches[0]["id"]


def _ingest_case(
    base_url: str,
    sender: str,
    prefix: str,
    correction: str,
    evidence: ReplayEvidence,
) -> dict[str, str]:
    source_message_id = f"{prefix}-shared-todo"
    correction_message_id = f"{prefix}-correction"
    _send_message(base_url, sender, "转人工", f"{prefix}-handoff", evidence)
    for index in range(1, 7):
        _send_message(
            base_url,
            sender,
            f"较早的合成上下文消息 {index:02d}，不包含待办。",
            f"{prefix}-before-{index:02d}",
            evidence,
        )
    _send_message(base_url, sender, SHARED_TODO_TEXT, source_message_id, evidence)
    _send_message(base_url, sender, correction, correction_message_id, evidence)
    for index in range(1, 6):
        _send_message(
            base_url,
            sender,
            f"较新的合成上下文消息 {index:02d}，不包含待办。",
            f"{prefix}-after-{index:02d}",
            evidence,
        )
    conversation_id = _find_conversation(base_url, sender, evidence)
    return {
        "conversation_id": conversation_id,
        "follower_id": sender,
        "source_message_id": source_message_id,
        "correction_message_id": correction_message_id,
        "correction_text": correction,
    }


def _probe_console(base_url: str, evidence: ReplayEvidence) -> None:
    page_status, page_content = _request(base_url, "GET", "/")
    if page_status != 200:
        raise RuntimeError(f"控制台首页返回 HTTP {page_status}。")
    page = page_content.decode("utf-8", errors="replace")
    if 'id="service-inbox-detail"' not in page or 'src="/assets/console.js"' not in page:
        raise AssertionError("控制台首页未加载咨询详情区域或控制台脚本。")
    (evidence.directory / "console-index.html").write_text(page, encoding="utf-8")

    script_status, script_content = _request(base_url, "GET", "/assets/console.js")
    if script_status != 200:
        raise RuntimeError(f"控制台脚本返回 HTTP {script_status}。")
    script = script_content.decode("utf-8", errors="replace")
    (evidence.directory / "console.js").write_text(script, encoding="utf-8")
    evidence.record({
        "type": "console_http_probe",
        "checks": [
            {"method": "GET", "path": "/", "status": page_status,
             "bytes": len(page_content), "has_service_inbox": 'id="service-inbox-detail"' in page},
            {"method": "GET", "path": "/assets/console.js", "status": script_status,
             "bytes": len(script_content),
             "has_todo_extract_api": '"/api/service-inbox/" + encodeURIComponent(conversationId) + "/todos"' in script,
             "has_source_context_api": "/messages/" in script and "/context" in script},
        ],
        "saved_files": ["console-index.html", "console.js"],
    })


def _run_console_ui(
    base_url: str,
    case: dict[str, str],
    evidence: ReplayEvidence,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("真实控制台回放需要安装 Python Playwright。") from error

    earlier_message = "较早的合成上下文消息 01，不包含待办。"
    latest_message = "较新的合成上下文消息 05，不包含待办。"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.add_init_script(
                "sessionStorage.setItem('g4w-console-token', "
                + json.dumps(ACCESS_TOKEN)
                + ");"
            )
            page.goto(base_url, wait_until="domcontentloaded")
            connection = page.locator("#connection")
            connection.wait_for(state="visible", timeout=30000)
            connection_deadline = time.monotonic() + 30
            while time.monotonic() < connection_deadline:
                if connection.inner_text().strip() == "已连接":
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("控制台在 30 秒内未建立连接。")
            card = page.locator("#service-inbox-list .service-inbox-card-open").filter(
                has_text=case["follower_id"],
            )
            card.wait_for(timeout=15000)
            if card.count() != 1:
                raise AssertionError("控制台列表中未唯一定位到合成会话。")
            card.click()
            evidence.record({"type": "ui_action", "action": "open_synthetic_conversation", "result": "passed"})

            detail = page.locator("#service-inbox-detail")
            extract_button = detail.get_by_role("button", name="提取待办", exact=True)
            extract_button.wait_for(timeout=15000)
            extract_button.click()
            todo_card = detail.locator(".service-inbox-todo-card")
            todo_task = todo_card.locator(".service-inbox-todo-task")
            todo_task.wait_for(timeout=15000)
            if todo_task.inner_text().strip() != SHARED_TODO_TEXT:
                raise AssertionError("控制台待办卡片未显示预期的合成待办。")
            evidence.record({"type": "ui_action", "action": "click_extract_todo_and_verify_source", "result": "passed"})

            context_button = todo_card.get_by_role("button", name="查看来源上下文", exact=True)
            source_context_path = CONTEXT_PATH.format(
                conversation_id=urllib.parse.quote(case["conversation_id"], safe=""),
                message_id=urllib.parse.quote(case["source_message_id"], safe=""),
            )
            missing_source_response_count = 0

            def simulate_missing_source(route) -> None:
                nonlocal missing_source_response_count
                request_path = urllib.parse.urlsplit(route.request.url).path
                if route.request.method == "GET" and request_path == source_context_path:
                    missing_source_response_count += 1
                    route.fulfill(
                        status=404,
                        content_type="application/json",
                        body=json.dumps({"detail": "未找到指定咨询或消息。"}, ensure_ascii=False),
                    )
                else:
                    route.continue_()

            missing_source_route = "**/messages/**/context*"
            page.route(missing_source_route, simulate_missing_source)
            context_button.click()
            context_panel = todo_card.locator(".service-inbox-todo-context:not([hidden])")
            missing_notice = "未找到该会话或来源消息，无法显示上下文。"
            context_panel.get_by_text(missing_notice, exact=True).wait_for(timeout=15000)
            if missing_source_response_count != 1:
                raise AssertionError("UI 来源缺失场景未收到预期的 404 响应。")
            evidence.record({
                "type": "ui_action",
                "action": "simulate_missing_source_404_and_verify_notice",
                "result": "passed",
            })

            screenshot_names = [
                "console-todo-source-context-missing.png",
                "console-todo-source-context.png",
                "console-context-earlier-messages.png",
                "console-context-updated-messages.png",
            ]

            def save_screenshot(name: str) -> None:
                todo_card.screenshot(
                    path=str(evidence.directory / name),
                    animations="disabled",
                )
                evidence.screenshots.append(name)
                evidence.record({"type": "ui_screenshot_saved", "file": name})

            save_screenshot(screenshot_names[0])
            page.unroute(missing_source_route, simulate_missing_source)
            context_panel.get_by_role("button", name="重试", exact=True).click()
            context_panel.get_by_text(SHARED_TODO_TEXT, exact=True).wait_for(timeout=15000)
            context_panel.get_by_text(CORRECTION_TEXTS["alpha"], exact=True).wait_for(timeout=15000)
            context_panel.get_by_role("button", name="查看更早消息", exact=True).wait_for(timeout=15000)
            context_panel.get_by_role("button", name="查看更新消息", exact=True).wait_for(timeout=15000)
            evidence.record({"type": "ui_action", "action": "retry_source_context_and_verify_pagination", "result": "passed"})
            save_screenshot(screenshot_names[1])

            context_panel.get_by_role("button", name="查看更早消息", exact=True).click()
            context_panel.get_by_text(earlier_message, exact=True).wait_for(timeout=15000)
            evidence.record({"type": "ui_action", "action": "paginate_to_earlier_messages", "result": "passed"})
            save_screenshot(screenshot_names[2])

            context_panel.get_by_role("button", name="查看更新消息", exact=True).click()
            context_panel.get_by_text(latest_message, exact=True).wait_for(timeout=15000)
            evidence.record({"type": "ui_action", "action": "paginate_to_updated_messages", "result": "passed"})
            save_screenshot(screenshot_names[3])
        finally:
            browser.close()


def _extract_todo(base_url: str, case: dict[str, str], evidence: ReplayEvidence) -> dict:
    path = TODO_PATH.format(conversation_id=urllib.parse.quote(case["conversation_id"], safe=""))
    status, payload = _json_request(base_url, "POST", path, headers=_api_headers())
    if len(payload.get("items", [])) != 1:
        raise AssertionError(f"每个会话应只提取到一条共同原文待办：{payload}")
    todo = payload["items"][0]
    if todo.get("source_message_id") != case["source_message_id"]:
        raise AssertionError(f"待办来源消息 ID 不匹配：{todo}")
    if todo.get("source_text") != SHARED_TODO_TEXT:
        raise AssertionError(f"待办来源文本未精确匹配共同原文：{todo}")
    if case["correction_text"] in json.dumps(payload, ensure_ascii=False):
        raise AssertionError("待办提取结果混入了更正消息。")
    evidence.record({"type": "http", "method": "POST", "path": path, "status": status,
                     "operation": "extract_todo", "payload": payload})
    return payload


def _get_context(
    base_url: str,
    case: dict[str, str],
    evidence: ReplayEvidence,
    *,
    expected_status: int = 200,
) -> tuple[int, dict]:
    path = CONTEXT_PATH.format(
        conversation_id=urllib.parse.quote(case["conversation_id"], safe=""),
        message_id=urllib.parse.quote(case["source_message_id"], safe=""),
    )
    path += "?before=0&after=1"
    status, payload = _json_request(
        base_url, "GET", path, headers=_api_headers(), expected_status=expected_status,
    )
    evidence.record({"type": "http", "method": "GET", "path": path, "status": status,
                     "operation": "get_todo_source_context", "payload": payload})
    return status, payload


def _assert_context(
    payload: dict,
    case: dict[str, str],
    absent_text: str,
) -> None:
    messages = payload.get("messages")
    if payload.get("conversation_id") != case["conversation_id"]:
        raise AssertionError(f"上下文会话 ID 不匹配：{payload}")
    if payload.get("message_id") != case["source_message_id"]:
        raise AssertionError(f"上下文来源消息 ID 不匹配：{payload}")
    if not isinstance(messages, list) or len(messages) != 2:
        raise AssertionError(f"来源上下文应精确包含来源消息和后一条更正：{payload}")
    source, correction = messages
    if source.get("message_id") != case["source_message_id"] or source.get("text") != SHARED_TODO_TEXT:
        raise AssertionError(f"上下文未精确定位共同来源原文：{payload}")
    if source.get("is_source") is not True:
        raise AssertionError(f"来源消息未被标记：{payload}")
    if correction.get("message_id") != case["correction_message_id"]:
        raise AssertionError(f"相邻更正消息 ID 不匹配：{payload}")
    if correction.get("text") != case["correction_text"]:
        raise AssertionError(f"相邻更正文本不可见或不匹配：{payload}")
    if correction.get("is_source") is not False:
        raise AssertionError(f"更正消息被误标为来源：{payload}")
    if absent_text in json.dumps(payload, ensure_ascii=False):
        raise AssertionError(f"检测到另一会话的更正内容泄漏：{absent_text}")


def _stop_and_restart(
    process: subprocess.Popen,
    state_dir: Path,
    evidence: ReplayEvidence,
) -> tuple[subprocess.Popen, str]:
    _stop_server(process)
    return _start_server(state_dir, evidence, "after-restart")


def _run_replay(evidence: ReplayEvidence) -> None:
    state_dir = evidence.directory / "state"
    state_dir.mkdir()
    process, base_url = _start_server(state_dir, evidence, "before-restart")
    try:
        _probe_console(base_url, evidence)
        run_tag = uuid.uuid4().hex[:8]
        cases = {
            "alpha": _ingest_case(
                base_url, f"openid-replay-alpha-{run_tag}", f"replay-{run_tag}-alpha",
                CORRECTION_TEXTS["alpha"], evidence,
            ),
            "beta": _ingest_case(
                base_url, f"openid-replay-beta-{run_tag}", f"replay-{run_tag}-beta",
                CORRECTION_TEXTS["beta"], evidence,
            ),
        }
        if cases["alpha"]["conversation_id"] == cases["beta"]["conversation_id"]:
            raise AssertionError("两个合成会话必须彼此隔离。")
        if cases["alpha"]["source_message_id"] == cases["beta"]["source_message_id"]:
            raise AssertionError("共同待办原文必须使用不同的来源消息 ID。")

        _extract_todo(base_url, cases["alpha"], evidence)
        _extract_todo(base_url, cases["beta"], evidence)
        _run_console_ui(base_url, cases["alpha"], evidence)
        _, alpha_context = _get_context(base_url, cases["alpha"], evidence)
        _, beta_context = _get_context(base_url, cases["beta"], evidence)
        _assert_context(alpha_context, cases["alpha"], CORRECTION_TEXTS["beta"])
        _assert_context(beta_context, cases["beta"], CORRECTION_TEXTS["alpha"])

        cross_status, cross_payload = _get_context(
            base_url,
            {
                "conversation_id": cases["beta"]["conversation_id"],
                "source_message_id": cases["alpha"]["source_message_id"],
            },
            evidence,
            expected_status=404,
        )
        if cross_status != 404 or "未找到" not in str(cross_payload.get("detail", "")):
            raise AssertionError(f"跨会话来源消息应返回明确缺失提示：{cross_payload}")

        evidence.record({
            "type": "assertions_passed",
            "checks": [
                "identical_todo_text_has_distinct_message_ids",
                "source_text_and_message_id_match_exactly",
                "contexts_are_conversation_scoped",
                "distinct_corrections_are_visible_without_cross_leakage",
                "cross_conversation_message_id_returns_missing_source_notice",
            ],
        })
        _stop_server(process)
        process = None
    finally:
        if process is not None:
            _stop_server(process)

    process, restarted_url = _start_server(state_dir, evidence, "after-restart")
    try:
        for key in ("alpha", "beta"):
            case = cases[key]
            _extract_todo(restarted_url, case, evidence)
            _, context = _get_context(restarted_url, case, evidence)
            other_key = "beta" if key == "alpha" else "alpha"
            _assert_context(context, case, CORRECTION_TEXTS[other_key])
        evidence.record({
            "type": "assertions_passed",
            "checks": ["todo_and_source_context_remain_locatable_after_server_restart"],
        })
    finally:
        _stop_server(process)


def _sanitized_event(event: dict) -> dict:
    event_type = event.get("type")
    if event_type == "git_revision":
        return {
            "type": event_type,
            "head_sha": event.get("head_sha"),
            "worktree_clean": event.get("worktree_clean"),
        }
    if event_type == "application_start":
        return {
            "type": event_type,
            "label": event.get("label"),
            "command": event.get("command"),
            "health_path": event.get("health_path"),
            "health_status": event.get("health_status"),
        }
    if event_type == "wechat_callback":
        return {
            "type": event_type,
            "path": event.get("path"),
            "status": event.get("status"),
            "message_id": "[synthetic message id]",
            "text": "[synthetic message text]",
            "reply": "[redacted]",
        }
    if event_type == "http":
        path = event.get("path", "")
        parts = path.split("/")
        if len(parts) > 3 and parts[1:3] == ["api", "service-inbox"]:
            parts[3:4] = ["{conversation_id}"]
            if len(parts) > 5 and parts[4] == "messages":
                parts[5:6] = ["{message_id}"]
            path = "/".join(parts)
        return {
            "type": event_type,
            "method": event.get("method"),
            "path": path,
            "status": event.get("status"),
            "operation": event.get("operation"),
        }
    if event_type == "replay_failed":
        return {"type": event_type, "error": "[details omitted]"}
    return event


def _print_sanitized_log(events: list[dict]) -> None:
    print("脱敏控制台操作记录 / 回放日志：")
    for event in events:
        print(json.dumps(_sanitized_event(event), ensure_ascii=False, separators=(",", ":")))


def main() -> int:
    evidence_dir = Path(tempfile.mkdtemp(prefix="g4w-todo-source-context-replay-"))
    evidence = ReplayEvidence(evidence_dir)
    try:
        head_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=_WORKSPACE,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        worktree_clean = not subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=_WORKSPACE,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        evidence.record({
            "type": "git_revision",
            "head_sha": head_sha,
            "worktree_clean": worktree_clean,
        })
        _run_replay(evidence)
    except Exception as error:
        evidence.record({"type": "replay_failed", "error": str(error)})
        evidence.close("failed", f"{type(error).__name__} (details omitted)")
        _print_sanitized_log(evidence.events)
        print(f"回放验证失败；证据保留于：{evidence_dir}", file=sys.stderr)
        return 1
    evidence.close("passed")
    print("待办来源上下文回放验证通过。")
    _print_sanitized_log(evidence.events)
    print(f"脱敏回放日志与控制台证据：{evidence_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
