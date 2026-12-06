from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "generic_wechat_agent" / "resource_pickup" / "sample_resource.json"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _request(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> bytes:
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {error.code} {method} {url}: {detail}") from error


def _json_request(
    base_url: str,
    path: str,
    token: str,
    *,
    method: str = "GET",
    body: dict | None = None,
) -> dict:
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Authorization": f"Bearer {token}"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    response = _request(base_url + path, method=method, body=payload, headers=headers)
    return json.loads(response.decode("utf-8"))


def _signed_query(token: str) -> str:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hashlib.sha1("".join(sorted((token, timestamp, nonce))).encode("utf-8")).hexdigest()
    return urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})


def _callback_xml(follower: str, content: str) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_resource_smoke"),
        ("FromUserName", follower),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", content),
        ("MsgId", str(uuid.uuid4().int % 2**63)),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _callback(base_url: str, token: str, follower: str, content: str) -> str:
    query = _signed_query(token)
    response = _request(
        f"{base_url}/wechat/callback?{query}",
        method="POST",
        body=_callback_xml(follower, content),
        headers={"Content-Type": "application/xml; charset=utf-8"},
    )
    try:
        reply = ET.fromstring(response).findtext("Content", default="")
    except ET.ParseError as error:
        raise RuntimeError(f"微信回调没有返回有效 XML：{response.decode('utf-8', errors='replace')}") from error
    if not reply:
        raise RuntimeError("微信回调返回了空文本消息。")
    return reply


def _start_app(state_dir: Path, port: int, web_token: str, callback_token: str, log_file):
    environment = os.environ.copy()
    environment.update({
        "G4W_STATE_DIR": str(state_dir),
        "G4W_WORKSPACE_ROOT": str(ROOT),
        "G4W_WEB_TOKEN": web_token,
        "G4W_WECHAT_CALLBACK_TOKEN": callback_token,
        "G4W_ENABLE_LOCATION_SERVER": "0",
    })
    return subprocess.Popen(
        [sys.executable, "-m", "G4W", "web", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=environment,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )


def _wait_for_app(process: subprocess.Popen, base_url: str, timeout: float, log_path: Path) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"应用启动失败，退出码 {process.returncode}。\n{output}")
        try:
            _request(base_url + "/health")
            return
        except (OSError, urllib.error.URLError, TimeoutError):
            time.sleep(0.2)
    raise RuntimeError(f"应用在 {timeout:g} 秒内没有启动。日志：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def _stop_app(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _resource(resources: list[dict], resource_id: str) -> dict:
    match = next((item for item in resources if item.get("id") == resource_id), None)
    if match is None:
        raise RuntimeError(f"持久化资料列表中找不到资料 {resource_id}。")
    return match


def main() -> None:
    sample = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    scratch = ROOT / f".resource-pickup-smoke-{uuid.uuid4().hex}"
    state_dir = scratch / "state"
    scratch.mkdir()
    log_path = scratch / "application.log"
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    web_token = uuid.uuid4().hex
    callback_token = uuid.uuid4().hex
    follower = f"smoke-{uuid.uuid4().hex[:12]}"
    appointment_follower = f"smoke-appointment-{uuid.uuid4().hex[:12]}"
    process = None
    log_file = log_path.open("ab")

    try:
        process = _start_app(state_dir, port, web_token, callback_token, log_file)
        _wait_for_app(process, base_url, 30, log_path)

        console = _request(base_url + "/").decode("utf-8")
        if 'id="resource-pickup-panel"' not in console or "资料管理" not in console:
            raise RuntimeError("管理控制台没有显示资料管理入口。")

        feedback_reply = _callback(base_url, callback_token, follower, "评价")
        if "请回复 1–5 分" not in feedback_reply:
            raise RuntimeError(f"评价命令没有进入评分流程：{feedback_reply!r}")
        feedback_exit = _callback(base_url, callback_token, follower, "0")
        if "已退出本次评价" not in feedback_exit:
            raise RuntimeError(f"评价退出命令没有保留原有行为：{feedback_exit!r}")
        appointment_reply = _callback(base_url, callback_token, appointment_follower, "预约")
        if "目前还没有可预约的服务" not in appointment_reply:
            raise RuntimeError(f"预约命令没有保留原有行为：{appointment_reply!r}")

        query = urllib.parse.urlencode({
            "name": sample["name"],
            "description": sample["description"],
            "keyword": sample["keyword"],
        })
        upload_headers = {
            "Authorization": f"Bearer {web_token}",
            "Content-Type": "application/octet-stream",
            "X-File-Name": sample["file_name"],
        }
        created = json.loads(_request(
            f"{base_url}/api/resources/upload?{query}",
            method="POST",
            body=sample["content"].encode("utf-8"),
            headers=upload_headers,
        ).decode("utf-8"))
        resource_id = str(created.get("id") or "")
        if not resource_id:
            raise RuntimeError(f"資料上傳接口没有返回资料编号：{created}")
        file_keyword = f"{sample['keyword']}-{uuid.uuid4().hex[:6]}"
        edited_file = _json_request(
            base_url,
            f"/api/resources/{resource_id}",
            web_token,
            method="PUT",
            body={
                "name": sample["name"],
                "description": "已编辑：" + sample["description"],
                "keyword": file_keyword,
                "download_url": None,
            },
        )
        if edited_file.get("delivery_type") != "file" or edited_file.get("file_name") != sample["file_name"]:
            raise RuntimeError("编辑文件资料后，原有上传文件没有保留。")
        _json_request(base_url, f"/api/resources/{resource_id}/publish", web_token, method="POST")

        listed = _json_request(base_url, "/api/resources", web_token)
        entry = _resource(listed.get("resources", []), resource_id)
        if not entry.get("active"):
            raise RuntimeError("发布接口返回后，资料仍未上架。")

        list_reply = _callback(base_url, callback_token, follower, "资料列表")
        if sample["name"] not in list_reply or file_keyword not in list_reply:
            raise RuntimeError(f"资料列表命令没有显示已发布资料：{list_reply!r}")

        link_keyword = f"接口说明-{uuid.uuid4().hex[:8]}"
        link_created = _json_request(
            base_url,
            "/api/resources",
            web_token,
            method="POST",
            body={
                "name": "接口健康检查说明",
                "description": "验证下载链接可由微信用户实际打开。",
                "keyword": link_keyword,
                "download_url": f"{base_url}/health",
            },
        )
        link_id = str(link_created.get("id") or "")
        if not link_id:
            raise RuntimeError(f"链接资料接口没有返回资料编号：{link_created}")
        edited_link_keyword = f"更新后的接口说明-{uuid.uuid4().hex[:8]}"
        edited_link = _json_request(
            base_url,
            f"/api/resources/{link_id}",
            web_token,
            method="PUT",
            body={
                "name": "已编辑的接口健康检查说明",
                "description": "验证已编辑的下载链接可由微信用户实际打开。",
                "keyword": edited_link_keyword,
                "download_url": f"{base_url}/health?source=edited",
            },
        )
        if edited_link.get("keyword") != edited_link_keyword:
            raise RuntimeError("链接资料编辑后没有保存新关键词。")
        _json_request(base_url, f"/api/resources/{link_id}/publish", web_token, method="POST")
        link_reply = _callback(base_url, callback_token, follower, edited_link_keyword)
        if "验证已编辑的下载链接可由微信用户实际打开。" not in link_reply or f"{base_url}/health?source=edited" not in link_reply:
            raise RuntimeError(f"链接关键词回调没有返回说明和可访问链接：{link_reply!r}")
        health = json.loads(_request(f"{base_url}/health?source=edited").decode("utf-8"))
        if health.get("status") != "ok":
            raise RuntimeError("回调返回的下载链接没有返回预期内容。")

        old_link_reply = _callback(base_url, callback_token, follower, link_keyword)
        if "已编辑的接口健康检查说明" in old_link_reply:
            raise RuntimeError(f"资料关键词更新后，旧关键词仍发放了资料：{old_link_reply!r}")

        claim_reply = _callback(base_url, callback_token, follower, file_keyword)
        if "已编辑：" + sample["description"] not in claim_reply:
            raise RuntimeError(f"关键词回调没有返回资料说明：{claim_reply!r}")
        match = re.search(r"https?://[^\s<>]+", claim_reply)
        if match is None:
            raise RuntimeError(f"文件资料回调没有返回可访问的下载地址：{claim_reply!r}")
        download_url = match.group(0).rstrip(".,;，。；）)")
        downloaded = _request(download_url)
        if downloaded != sample["content"].encode("utf-8"):
            raise RuntimeError("回调中提供的下载地址返回了不同的文件内容。")

        listed = _json_request(base_url, "/api/resources", web_token)
        entry = _resource(listed.get("resources", []), resource_id)
        if int(entry.get("claim_count", -1)) != 1:
            raise RuntimeError(f"领取统计应为 1，实际为 {entry.get('claim_count')!r}。")
        link_entry = _resource(listed.get("resources", []), link_id)
        if int(link_entry.get("claim_count", -1)) != 1:
            raise RuntimeError(f"链接资料领取统计应为 1，实际为 {link_entry.get('claim_count')!r}。")

        _stop_app(process)
        process = _start_app(state_dir, port, web_token, callback_token, log_file)
        _wait_for_app(process, base_url, 30, log_path)
        persisted = _json_request(base_url, "/api/resources", web_token)
        entry = _resource(persisted.get("resources", []), resource_id)
        if int(entry.get("claim_count", -1)) != 1:
            raise RuntimeError(f"应用重启后领取次数未持久化：{entry.get('claim_count')!r}。")
        link_entry = _resource(persisted.get("resources", []), link_id)
        if int(link_entry.get("claim_count", -1)) != 1:
            raise RuntimeError(f"应用重启后链接资料领取次数未持久化：{link_entry.get('claim_count')!r}。")

        _json_request(base_url, f"/api/resources/{resource_id}/unpublish", web_token, method="POST")
        _json_request(base_url, f"/api/resources/{link_id}/unpublish", web_token, method="POST")
        withdrawn = _callback(base_url, callback_token, follower, file_keyword)
        if sample["name"] in withdrawn or download_url in withdrawn:
            raise RuntimeError(f"资料下架后回调仍发放了资料：{withdrawn!r}")
        withdrawn_link = _callback(base_url, callback_token, follower, link_keyword)
        if "接口健康检查说明" in withdrawn_link or f"{base_url}/health" in withdrawn_link:
            raise RuntimeError(f"链接资料下架后回调仍发放了链接：{withdrawn_link!r}")
        listed = _json_request(base_url, "/api/resources", web_token)
        entry = _resource(listed.get("resources", []), resource_id)
        link_entry = _resource(listed.get("resources", []), link_id)
        if entry.get("active") or link_entry.get("active"):
            raise RuntimeError("资料下架后仍显示为上架状态。")

        print("资料领取 smoke 验收通过：已创建并编辑文件和链接资料，签名微信 HTTP 回调可按新关键词发放说明，文件内容与下载链接均可访问，领取次数在重启后仍为 1，两类资料下架后关键词均不再发放。")
    except Exception:
        if process is not None:
            _stop_app(process)
        log_file.flush()
        details = log_path.read_text(encoding="utf-8", errors="replace")
        if details:
            print(f"\n应用日志：\n{details}", file=sys.stderr)
        raise
    finally:
        if process is not None:
            _stop_app(process)
        log_file.close()
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
