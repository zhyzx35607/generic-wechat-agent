#!/usr/bin/env python3
"""Replay synthetic WeChat conversations through the todo follow-up UI.

This replay deliberately exercises the same browser entry points an operator
uses in the console.  The selected items are sent to the draft endpoint, while
the ordinary reply endpoint is blocked and monitored so a draft can never turn
into an outgoing message during the verification.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import urllib.parse
import uuid

try:
    from . import replay_todo_source_context as source
except ImportError:  # Running this file directly from the scripts directory.
    import replay_todo_source_context as source


ACCESS_TOKEN = source.ACCESS_TOKEN
CALLBACK_TOKEN = source.CALLBACK_TOKEN
PLATFORM = source.PLATFORM
_WORKSPACE = source._WORKSPACE

TODO_PATH = "/api/service-inbox/{conversation_id}/todos"
CONVERSATION_PATH = "/api/service-inbox/{conversation_id}"
FOLLOWUP_PATH = "/api/service-inbox/{conversation_id}/todos/followup-draft"

ALPHA_ITEMS = (
    ("麻烦明天帮我查一下订单状态，由小林负责跟进。", "alpha-order"),
    ("请帮我查询物流信息。", "alpha-logistics"),
)
BETA_ITEMS = (
    ("请帮我核实退款，由小王负责处理。", "beta-refund"),
    ("请在12月22日前提供合同扫描件。", "beta-contract"),
)


def _json_request_with_body(
    base_url: str,
    path: str,
    payload: dict,
    *,
    expected_status: int = 200,
) -> tuple[int, dict]:
    status, content = source._request(
        base_url,
        "POST",
        path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={**source._api_headers(), "Content-Type": "application/json"},
    )
    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"POST {path} 未返回 JSON：{content.decode('utf-8', errors='replace')}"
        ) from error
    if status != expected_status:
        raise RuntimeError(f"POST {path} 返回 HTTP {status}：{result}")
    if not isinstance(result, dict):
        raise RuntimeError(f"POST {path} 应返回 JSON 对象：{result}")
    return status, result


def _ingest_case(
    base_url: str,
    sender: str,
    prefix: str,
    items: tuple[tuple[str, str], ...],
    evidence: source.ReplayEvidence,
) -> dict[str, object]:
    """Create one handoff conversation and append two customer todo messages."""
    source._send_message(base_url, sender, "转人工", f"{prefix}-handoff", evidence)
    message_ids: list[str] = []
    for text, suffix in items:
        message_id = f"{prefix}-{suffix}"
        source._send_message(base_url, sender, text, message_id, evidence)
        message_ids.append(message_id)
    conversation_id = source._find_conversation(base_url, sender, evidence)
    return {
        "conversation_id": conversation_id,
        "follower_id": sender,
        "items": [text for text, _ in items],
        "message_ids": message_ids,
    }


def _todo_payload(
    base_url: str,
    case: dict[str, object],
    evidence: source.ReplayEvidence,
) -> dict:
    conversation_id = str(case["conversation_id"])
    path = TODO_PATH.format(conversation_id=urllib.parse.quote(conversation_id, safe=""))
    status, payload = _json_request_with_body(base_url, path, {}, expected_status=200)
    items = payload.get("items")
    if not isinstance(items, list) or len(items) != 2:
        raise AssertionError(f"每个合成会话应提取两条待办：{payload}")
    expected_texts = list(case["items"])
    actual_texts = [item.get("task") for item in items]
    if actual_texts != expected_texts:
        raise AssertionError(f"待办顺序或文本不匹配：{payload}")
    expected_ids = list(case["message_ids"])
    actual_ids = [item.get("source_message_id") for item in items]
    if actual_ids != expected_ids:
        raise AssertionError(f"待办来源消息 ID 不匹配：{payload}")
    for item in items:
        if item.get("source_text") != item.get("task"):
            raise AssertionError(f"待办原文没有保留：{item}")
    evidence.record({
        "type": "http",
        "method": "POST",
        "path": path,
        "status": status,
        "operation": "extract_todos_baseline",
    })
    return payload


def _conversation_messages(
    base_url: str,
    case: dict[str, object],
    evidence: source.ReplayEvidence,
    operation: str,
) -> list[dict]:
    conversation_id = str(case["conversation_id"])
    path = CONVERSATION_PATH.format(conversation_id=urllib.parse.quote(conversation_id, safe=""))
    status, payload = source._json_request(base_url, "GET", path, headers=source._api_headers())
    conversation = payload.get("conversation")
    if not isinstance(conversation, dict):
        raise AssertionError(f"会话详情缺少 conversation：{payload}")
    messages = conversation.get("messages")
    if not isinstance(messages, list):
        raise AssertionError(f"会话详情缺少消息列表：{payload}")
    if any(message.get("role") == "operator" for message in messages if isinstance(message, dict)):
        raise AssertionError(f"{operation} 前后不应出现客服消息：{messages}")
    evidence.record({
        "type": "http",
        "method": "GET",
        "path": path,
        "status": status,
        "operation": operation,
    })
    return [
        {
            "message_id": message.get("message_id"),
            "platform_message_id": message.get("platform_message_id"),
            "role": message.get("role"),
            "text": message.get("text"),
        }
        for message in messages
        if isinstance(message, dict)
    ]


def _save_screenshot(
    page,
    locator,
    evidence: source.ReplayEvidence,
    name: str,
) -> None:
    locator.screenshot(path=str(evidence.directory / name), animations="disabled")
    evidence.screenshots.append(name)
    evidence.record({"type": "ui_screenshot_saved", "file": name})


def _set_stage(evidence: source.ReplayEvidence, stage: str) -> None:
    evidence.current_stage = stage
    evidence.record({"type": "replay_stage", "stage": stage})


def _run_console_ui(
    base_url: str,
    alpha: dict[str, object],
    beta: dict[str, object],
    evidence: source.ReplayEvidence,
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("真实控制台回放需要安装 Python Playwright。") from error

    browser_errors: list[dict[str, str]] = []
    console_errors: list[str] = []
    failed_requests: list[dict[str, str]] = []
    request_paths: list[str] = []
    reply_attempts: list[dict[str, str]] = []

    def path_for(request) -> str:
        return urllib.parse.urlsplit(request.url).path

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.add_init_script(
            "sessionStorage.setItem('g4w-console-token', "
            + json.dumps(ACCESS_TOKEN)
            + ");"
            "window.__copiedText = '';"
            "try { Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {"
            "writeText: async (text) => { window.__copiedText = String(text); }}}); } catch (error) {"
            "window.__clipboardStubError = String(error); }"
        )

        def on_page_error(error) -> None:
            browser_errors.append({"type": "pageerror", "message": str(error)})

        def on_console(message) -> None:
            if message.type == "error":
                console_errors.append(message.text)

        def on_request(request) -> None:
            request_path = path_for(request)
            request_paths.append(request_path)
            if request_path.endswith("/reply"):
                reply_attempts.append({"method": request.method, "path": request_path})

        def on_request_failed(request) -> None:
            failed_requests.append({
                "method": request.method,
                "path": path_for(request),
                "failure": request.failure or "unknown",
            })

        def block_reply(route) -> None:
            request = route.request
            request_path = path_for(request)
            if request_path.endswith("/reply"):
                reply_attempts.append({"method": request.method, "path": request_path})
                route.abort()
                return
            route.continue_()

        page.on("pageerror", on_page_error)
        page.on("console", on_console)
        page.on("request", on_request)
        page.on("requestfailed", on_request_failed)
        page.route("**/reply", block_reply)
        try:
            page.goto(base_url, wait_until="domcontentloaded")
            connection = page.locator("#connection")
            connection.wait_for(state="visible", timeout=30000)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if connection.inner_text().strip() == "已连接":
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("控制台在 30 秒内未建立连接。")

            detail = page.locator("#service-inbox-detail")

            def open_case(case: dict[str, object]) -> None:
                card = page.locator("#service-inbox-list .service-inbox-card-open").filter(
                    has_text=str(case["follower_id"]),
                )
                card.wait_for(timeout=15000)
                if card.count() != 1:
                    raise AssertionError(f"未唯一定位合成会话：{case['follower_id']}")
                card.click()
                detail.locator(
                    f'.service-inbox-todos[data-conversation-id="{case["conversation_id"]}"]',
                ).wait_for(timeout=15000)
                evidence.record({
                    "type": "ui_action",
                    "action": "open_synthetic_conversation",
                    "follower_id": str(case["follower_id"]),
                    "result": "passed",
                })

            def extract_and_verify(case: dict[str, object]) -> object:
                extract = detail.get_by_role("button", name="提取待办", exact=True)
                extract.wait_for(timeout=15000)
                extract.click()
                cards = detail.locator(".service-inbox-todo-card")
                cards.nth(1).wait_for(timeout=15000)
                if cards.count() != 2:
                    raise AssertionError(f"控制台待办卡片数量错误：{cards.count()}")
                tasks = cards.locator(".service-inbox-todo-task").all_inner_texts()
                if tasks != list(case["items"]):
                    raise AssertionError(f"控制台待办文本错误：{tasks}")
                return cards

            open_case(alpha)
            alpha_cards = extract_and_verify(alpha)
            alpha_details = alpha_cards.locator(".service-inbox-todo-details").all_inner_texts()
            if "负责人：小林" not in alpha_details[0] or "时间：明天" not in alpha_details[0]:
                raise AssertionError(f"有完整字段的待办详情错误：{alpha_details[0]}")
            if "负责人：未明确" not in alpha_details[1] or "时间：未明确" not in alpha_details[1]:
                raise AssertionError(f"缺失字段的待办详情错误：{alpha_details[1]}")
            evidence.record({
                "type": "ui_action",
                "action": "extract_todos_and_verify_missing_field_labels",
                "result": "passed",
            })

            generate = detail.get_by_role("button", name="生成跟进草稿", exact=True)
            if not generate.is_disabled():
                raise AssertionError("未选择待办时生成按钮应处于禁用状态。")
            checkboxes = alpha_cards.locator("input[data-source-message-id]")
            if checkboxes.count() != 2:
                raise AssertionError("控制台待办选择框数量错误。")
            checkboxes.nth(0).check()
            if checkboxes.nth(1).is_checked():
                raise AssertionError("未选择的待办不应被勾选。")
            generate.click()
            draft_text = detail.locator(".service-inbox-todo-followup-text")
            draft_text.wait_for(timeout=15000)
            draft_text_value = draft_text.input_value()
            if list(alpha["items"])[0] not in draft_text_value:
                raise AssertionError("生成的草稿缺少已选择待办。")
            if list(alpha["items"])[1] in draft_text_value:
                raise AssertionError("生成的草稿混入未选择待办。")
            if "负责人：小林" not in draft_text_value or "时间要求：明天" not in draft_text_value:
                raise AssertionError("生成的草稿缺少待办显式字段。")
            evidence.record({
                "type": "ui_action",
                "action": "select_one_todo_and_generate_draft",
                "result": "passed",
            })

            edited = draft_text_value + "\n已由回放编辑。"
            draft_text.fill(edited)
            if draft_text.input_value() != edited:
                raise AssertionError("跟进草稿编辑内容没有保留。")
            copy_button = detail.get_by_role("button", name="复制草稿", exact=True)
            copy_button.click()
            copied_text = page.evaluate("window.__copiedText")
            if copied_text != edited:
                raise AssertionError("复制草稿没有写入剪贴板桩。")
            evidence.record({
                "type": "ui_action",
                "action": "edit_and_copy_draft",
                "result": "passed",
            })
            _save_screenshot(page, detail, evidence, "console-todo-followup-draft-alpha.png")

            _set_stage(evidence, "open_beta_conversation")
            open_case(beta)
            _set_stage(evidence, "extract_beta_todos")
            beta_cards = extract_and_verify(beta)
            beta_detail_text = detail.inner_text()
            if list(alpha["items"])[0] in beta_detail_text or list(alpha["items"])[1] in beta_detail_text:
                raise AssertionError("切换会话后混入了第一个会话的待办文本。")
            beta_checkboxes = beta_cards.locator("input[data-source-message-id]")
            beta_checkboxes.nth(0).check()
            beta_generate = detail.get_by_role("button", name="生成跟进草稿", exact=True)
            _set_stage(evidence, "generate_beta_draft")
            beta_generate.click()
            beta_draft = detail.locator(".service-inbox-todo-followup-text")
            beta_draft.wait_for(timeout=15000)
            beta_draft_value = beta_draft.input_value()
            if list(beta["items"])[0] not in beta_draft_value:
                raise AssertionError("第二个会话草稿缺少已选择待办。")
            if list(beta["items"])[1] in beta_draft_value:
                raise AssertionError("第二个会话草稿混入未选择待办。")
            if list(alpha["items"])[0] in beta_draft_value:
                raise AssertionError("第二个会话草稿混入第一个会话内容。")
            evidence.record({
                "type": "ui_action",
                "action": "switch_conversation_and_generate_isolated_draft",
                "result": "passed",
            })
            _save_screenshot(page, detail, evidence, "console-todo-followup-draft-beta.png")

            _set_stage(evidence, "switch_back_to_alpha")
            open_case(alpha)
            restored = detail.locator(".service-inbox-todo-followup-text")
            _set_stage(evidence, "verify_edited_alpha_draft_restoration")
            restored.wait_for(timeout=15000)
            if restored.input_value() != edited:
                raise AssertionError("切换会话后已编辑的草稿没有保留。")
            evidence.record({
                "type": "ui_action",
                "action": "return_to_first_conversation_and_verify_edit_persistence",
                "result": "passed",
            })
        finally:
            evidence.record({
                "type": "browser_error_events",
                "page_errors": browser_errors,
                "console_errors": console_errors,
                "failed_requests": failed_requests,
                "reply_attempts": reply_attempts,
            })
            evidence.record({
                "type": "browser_request_paths",
                "paths": request_paths,
            })
            if reply_attempts:
                raise AssertionError(f"UI 不得调用普通回复接口：{reply_attempts}")
            browser.close()


def _run_replay(evidence: source.ReplayEvidence) -> None:
    state_dir = evidence.directory / "state"
    state_dir.mkdir()
    _set_stage(evidence, "start_local_server")
    process, base_url = source._start_server(state_dir, evidence.directory, "before-restart")
    cases: dict[str, dict[str, object]] = {}
    try:
        _set_stage(evidence, "probe_local_console")
        source._probe_console(base_url, evidence)
        _set_stage(evidence, "create_synthetic_conversations")
        run_tag = uuid.uuid4().hex[:8]
        cases["alpha"] = _ingest_case(
            base_url,
            f"openid-replay-followup-alpha-{run_tag}",
            f"replay-{run_tag}-alpha",
            ALPHA_ITEMS,
            evidence,
        )
        cases["beta"] = _ingest_case(
            base_url,
            f"openid-replay-followup-beta-{run_tag}",
            f"replay-{run_tag}-beta",
            BETA_ITEMS,
            evidence,
        )
        if cases["alpha"]["conversation_id"] == cases["beta"]["conversation_id"]:
            raise AssertionError("两个合成会话必须彼此隔离。")

        _set_stage(evidence, "verify_todo_api_isolation")
        alpha_payload = _todo_payload(base_url, cases["alpha"], evidence)
        beta_payload = _todo_payload(base_url, cases["beta"], evidence)
        if any(text in json.dumps(beta_payload, ensure_ascii=False) for text in cases["alpha"]["items"]):
            raise AssertionError("第二个会话的待办结果混入第一个会话。")
        if any(text in json.dumps(alpha_payload, ensure_ascii=False) for text in cases["beta"]["items"]):
            raise AssertionError("第一个会话的待办结果混入第二个会话。")

        _set_stage(evidence, "read_histories_before_ui")
        histories_before = {
            name: _conversation_messages(base_url, case, evidence, "history_before_ui")
            for name, case in cases.items()
        }
        _set_stage(evidence, "replay_console_ui")
        _run_console_ui(base_url, cases["alpha"], cases["beta"], evidence)
        _set_stage(evidence, "read_histories_after_ui")
        histories_after = {
            name: _conversation_messages(base_url, case, evidence, "history_after_ui")
            for name, case in cases.items()
        }
        if histories_after != histories_before:
            raise AssertionError("待办提取与跟进草稿操作改变了会话消息历史。")
        evidence.record({
            "type": "assertions_passed",
            "checks": [
                "todo_extraction_is_conversation_scoped",
                "missing_assignee_and_deadline_are_explicit_in_ui",
                "draft_contains_only_selected_todo",
                "draft_edit_and_clipboard_copy_are_client_side",
                "switching_conversations_does_not_leak_todos_or_drafts",
                "operator_messages_are_absent_and_message_histories_unchanged",
                "ordinary_reply_endpoint_was_not_called",
            ],
        })
        _set_stage(evidence, "stop_server_before_restart")
        source._stop_server(process)
        process = None
    finally:
        if process is not None:
            source._stop_server(process)

    _set_stage(evidence, "restart_local_server")
    process, restarted_url = source._start_server(state_dir, evidence.directory, "after-restart")
    try:
        _set_stage(evidence, "verify_persistence_after_restart")
        for case in cases.values():
            payload = _todo_payload(restarted_url, case, evidence)
            if len(payload.get("items", [])) != 2:
                raise AssertionError("重启后待办数量发生变化。")
            _conversation_messages(restarted_url, case, evidence, "history_after_restart")
        evidence.record({
            "type": "assertions_passed",
            "checks": ["todo_extraction_and_message_history_remain_stable_after_restart"],
        })
    finally:
        source._stop_server(process)


def main() -> int:
    evidence_dir = Path(tempfile.mkdtemp(prefix="g4w-todo-followup-draft-replay-"))
    evidence = source.ReplayEvidence(evidence_dir)
    try:
        evidence.current_stage = "initialize_replay"
        _run_replay(evidence)
    except Exception as error:
        evidence.record({
            "type": "failure_diagnostic",
            "stage": evidence.current_stage,
            "exception_type": type(error).__name__,
        })
        evidence.record({"type": "replay_failed", "error": str(error)})
        evidence.close("failed", f"{type(error).__name__} (details omitted)")
        source._print_sanitized_log(evidence.events)
        print(f"回放验证失败；证据保留于：{evidence_dir}", file=sys.stderr)
        return 1
    evidence.close("passed")
    print("待办跟进草稿回放验证通过。")
    source._print_sanitized_log(evidence.events)
    print(f"脱敏回放日志与控制台证据：{evidence_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
