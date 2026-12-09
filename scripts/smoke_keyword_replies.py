from __future__ import annotations

import argparse
import hashlib
import json
import os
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
from pathlib import Path


_WORKSPACE = Path(__file__).resolve().parents[1]
_CALLBACK_TOKEN = "keyword-reply-local-smoke-token"


def _free_port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return int(server.getsockname()[1])


def _request(
    base_url: str,
    method: str,
    path: str,
    body: dict | None = None,
) -> bytes:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"} if data is not None else {}
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}", data=data, headers=headers, method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{detail}") from error


def _json_request(base_url: str, method: str, path: str, body: dict | None = None) -> dict:
    payload = _request(base_url, method, path, body)
    try:
        return json.loads(payload)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{method} {path} 未返回 JSON：{payload.decode(errors='replace')}") from error


def _signed_query() -> str:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hashlib.sha1("".join(sorted((_CALLBACK_TOKEN, timestamp, nonce))).encode()).hexdigest()
    return urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})


def _message_xml(text: str, message_id: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_local_keyword_reply_smoke"),
        ("FromUserName", "smoke_keyword_reply_user"),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", message_id),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _send_message(base_url: str, text: str, message_id: str) -> str:
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/wechat/callback?{_signed_query()}",
        data=_message_xml(text, message_id),
        headers={"Content-Type": "application/xml; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"微信 XML 回调返回 HTTP {error.code}：{detail}") from error
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise RuntimeError(f"微信 XML 回调未返回文本 XML：{payload.decode(errors='replace')}") from error
    return root.findtext("Content", default="").strip()


def _start_server(state_dir: Path, log_path: Path) -> tuple[subprocess.Popen, str]:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WEB_TOKEN": "",
        "G4W_WECHAT_CALLBACK_TOKEN": _CALLBACK_TOKEN,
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
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"G4W 进程已退出，启动日志：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            _request(base_url, "GET", "/health")
            return process, base_url
        except (OSError, urllib.error.URLError):
            time.sleep(0.2)
    _stop_server(process)
    raise RuntimeError(f"等待 G4W 启动超时，启动日志：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def _stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _run_flow(state_dir: Path, log_path: Path) -> None:
    process, base_url = _start_server(state_dir, log_path)
    try:
        page = _request(base_url, "GET", "/keyword-replies").decode("utf-8")
        script = _request(base_url, "GET", "/assets/keyword-replies.js").decode("utf-8")
        if 'id="rule-form"' not in page or 'id="preview-form"' not in page:
            raise RuntimeError("关键词回复管理页面未提供规则编辑和试问表单。")
        if '"/api/keyword-replies/preview"' not in script or "rule_id: selectedId || null" not in script:
            raise RuntimeError("管理页面脚本未将当前规则草稿提交到试问接口。")
        if _json_request(base_url, "GET", "/api/keyword-replies") != {"rules": []}:
            raise RuntimeError("隔离状态目录启动时不为空。")

        draft = {
            "name": "本地冒烟营业时间",
            "keywords": ["smoke营业时间"],
            "match_mode": "contains",
            "reply": "未保存草稿回复",
            "enabled": True,
        }
        initial_preview = _json_request(
            base_url,
            "POST",
            "/api/keyword-replies/preview",
            {"text": "请问 smoke 营业时间", "draft": draft},
        )
        if (
            not initial_preview.get("matched")
            or not initial_preview.get("draft")
            or initial_preview.get("reply") != "未保存草稿回复"
        ):
            raise RuntimeError(f"管理页面的未保存规则草稿未正确试问：{initial_preview}")
        if _json_request(base_url, "GET", "/api/keyword-replies") != {"rules": []}:
            raise RuntimeError("试问未保存草稿时不应创建持久化规则。")

        created = _json_request(base_url, "POST", "/api/keyword-replies", {
            "name": "本地冒烟营业时间",
            "keywords": ["smoke营业时间"],
            "match_mode": "contains",
            "reply": "冒烟回复一",
            "enabled": True,
        })
        rule_id = created.get("id")
        if not rule_id or created.get("match_mode") != "contains":
            raise RuntimeError(f"创建规则返回不正确：{created}")

        storage_path = state_dir / "keyword-replies.json"
        persisted = json.loads(storage_path.read_text(encoding="utf-8"))
        if not any(rule.get("id") == rule_id for rule in persisted.get("rules", [])):
            raise RuntimeError("创建规则未写入状态目录的 keyword-replies.json。")

        listed = _json_request(base_url, "GET", "/api/keyword-replies").get("rules", [])
        if len(listed) != 1 or listed[0].get("match_mode") != "contains":
            raise RuntimeError(f"规则列表未展示已保存的匹配方式：{listed}")
        preview = _json_request(
            base_url, "POST", "/api/keyword-replies/preview", {"text": "请问 smoke 营业时间"},
        )
        if not preview.get("matched") or preview.get("rule", {}).get("id") != rule_id:
            raise RuntimeError(f"包含匹配预览未命中刚保存的规则：{preview}")
        if preview.get("reply") != "冒烟回复一" or preview.get("match_mode") != "contains":
            raise RuntimeError(f"预览结果未展示规则回复和匹配方式：{preview}")
        if _send_message(base_url, "请问 smoke营业时间？", "keyword-smoke-1") != "冒烟回复一":
            raise RuntimeError("包含匹配微信回调未返回规则回复。")

        edit_draft = {
            "name": "本地冒烟精确问法",
            "keywords": ["smoke现在开门吗"],
            "match_mode": "exact",
            "reply": "编辑草稿回复",
            "enabled": True,
        }
        edit_preview = _json_request(
            base_url,
            "POST",
            "/api/keyword-replies/preview",
            {"text": "smoke现在开门吗", "draft": edit_draft, "rule_id": rule_id},
        )
        if (
            not edit_preview.get("matched")
            or not edit_preview.get("draft")
            or edit_preview.get("reply") != "编辑草稿回复"
        ):
            raise RuntimeError(f"编辑中的规则草稿未按当前表单预览：{edit_preview}")
        unchanged = _json_request(base_url, "GET", "/api/keyword-replies").get("rules", [])
        if len(unchanged) != 1 or unchanged[0].get("reply") != "冒烟回复一":
            raise RuntimeError("试问编辑草稿时不应修改已保存规则。")

        updated = _json_request(base_url, "PATCH", f"/api/keyword-replies/{rule_id}", {
            "name": "本地冒烟精确问法",
            "keywords": ["smoke现在开门吗"],
            "match_mode": "exact",
            "reply": "冒烟回复二",
        })
        if updated.get("match_mode") != "exact":
            raise RuntimeError(f"编辑后没有保存精确匹配方式：{updated}")
        exact_miss = _json_request(
            base_url, "POST", "/api/keyword-replies/preview", {"text": "请问smoke现在开门吗"},
        )
        exact_hit = _json_request(
            base_url, "POST", "/api/keyword-replies/preview", {"text": "smoke现在开门吗"},
        )
        if exact_miss.get("matched") or not exact_hit.get("matched") or exact_hit.get("reply") != "冒烟回复二":
            raise RuntimeError(f"精确匹配预览不符合预期：miss={exact_miss} hit={exact_hit}")
        if _send_message(base_url, "smoke现在开门吗", "keyword-smoke-2") != "冒烟回复二":
            raise RuntimeError("精确匹配微信回调未返回编辑后的规则回复。")

        disabled = _json_request(
            base_url, "PATCH", f"/api/keyword-replies/{rule_id}", {"enabled": False},
        )
        if disabled.get("enabled") is not False:
            raise RuntimeError(f"规则未成功停用：{disabled}")
        disabled_preview = _json_request(
            base_url, "POST", "/api/keyword-replies/preview", {"text": "smoke现在开门吗"},
        )
        disabled_reply = _send_message(base_url, "smoke现在开门吗", "keyword-smoke-disabled")
        if disabled_preview.get("matched") or disabled_reply == "冒烟回复二":
            raise RuntimeError("停用规则后预览或微信回调仍命中已停用回复。")
        enabled = _json_request(
            base_url, "PATCH", f"/api/keyword-replies/{rule_id}", {"enabled": True},
        )
        if enabled.get("enabled") is not True:
            raise RuntimeError(f"规则未成功启用：{enabled}")
        enabled_reply = _send_message(base_url, "smoke现在开门吗", "keyword-smoke-enabled")
        if enabled_reply != "冒烟回复二":
            raise RuntimeError("重新启用规则后，微信回调未返回规则回复。")
        _json_request(
            base_url, "PATCH", f"/api/keyword-replies/{rule_id}", {"enabled": False},
        )
    finally:
        _stop_server(process)

    process, base_url = _start_server(state_dir, log_path)
    try:
        rules = _json_request(base_url, "GET", "/api/keyword-replies").get("rules", [])
        if len(rules) != 1 or rules[0].get("id") != rule_id or rules[0].get("enabled") is not False:
            raise RuntimeError(f"应用重启后规则或停用状态未持久化：{rules}")
        if _send_message(base_url, "smoke现在开门吗", "keyword-smoke-restarted") == "冒烟回复二":
            raise RuntimeError("应用重启后，已停用规则仍通过微信回调回复。")
        _request(base_url, "DELETE", f"/api/keyword-replies/{rule_id}")
        if _json_request(base_url, "GET", "/api/keyword-replies") != {"rules": []}:
            raise RuntimeError("删除规则后列表仍有记录。")
    finally:
        _stop_server(process)

    print("本地真实应用 HTTP 冒烟通过：管理页资源、未保存草稿试问、创建和持久化、编辑草稿试问、包含和精确匹配、XML 回调回复、启用与停用、重启验证与删除。")
    print("微信回调使用合成用户和本地签名 XML，不代表已通过微信测试号实机验收。")


def run() -> None:
    temporary_root = _WORKSPACE / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="keyword-replies-smoke-", dir=temporary_root) as directory:
            root = Path(directory)
            _run_flow(root / "state", root / "server.log")
    finally:
        try:
            temporary_root.rmdir()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动隔离的 G4W 应用并通过 HTTP 验收关键词自动回复。")
    parser.parse_args(argv)
    run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
