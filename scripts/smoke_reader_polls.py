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
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _request(url: str, *, method: str = "GET", body: bytes | None = None, headers=None) -> bytes:
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"HTTP {error.code} {method} {url}: {error.read().decode('utf-8', errors='replace')}") from error


def _api(base: str, token: str, path: str, *, method: str = "GET", body=None):
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Authorization": f"Bearer {token}"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    response = _request(base + path, method=method, body=payload, headers=headers)
    return json.loads(response.decode("utf-8"))


def _callback(base: str, callback_token: str, follower: str, keyword: str) -> str:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hashlib.sha1("".join(sorted((callback_token, timestamp, nonce))).encode()).hexdigest()
    query = urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})
    message = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_reader_polls"),
        ("FromUserName", follower),
        ("CreateTime", timestamp),
        ("MsgType", "text"),
        ("Content", keyword),
        ("MsgId", uuid.uuid4().hex),
    ):
        ET.SubElement(message, name).text = value
    response = _request(
        f"{base}/wechat/callback?{query}",
        method="POST",
        body=ET.tostring(message, encoding="utf-8"),
        headers={"Content-Type": "application/xml; charset=utf-8"},
    )
    reply = ET.fromstring(response).findtext("Content", default="")
    match = re.search(r"https?://[^\s]+", reply)
    if not match:
        raise RuntimeError(f"关键词回调没有返回投票链接：{reply}")
    return match.group(0)


def _start(base_state: Path, port: int, web_token: str, callback_token: str, log_file):
    environment = os.environ.copy()
    environment.update({
        "G4W_STATE_DIR": str(base_state),
        "G4W_WORKSPACE_ROOT": str(ROOT),
        "G4W_WEB_TOKEN": web_token,
        "G4W_WECHAT_CALLBACK_TOKEN": callback_token,
        "G4W_ENABLE_LOCATION_SERVER": "0",
    })
    return subprocess.Popen(
        [sys.executable, "-m", "G4W", "web", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=environment, stdout=log_file, stderr=subprocess.STDOUT,
    )


def main() -> None:
    scratch = ROOT / f".reader-polls-smoke-{uuid.uuid4().hex}"
    scratch.mkdir()
    log_path = scratch / "service.log"
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    web_token = uuid.uuid4().hex
    callback_token = uuid.uuid4().hex
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            process = _start(scratch / "state", port, web_token, callback_token, log_file)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"服务启动失败：\n{log_path.read_text(encoding='utf-8')}")
                try:
                    _request(base + "/health")
                    break
                except (OSError, urllib.error.URLError, TimeoutError):
                    time.sleep(0.2)
            else:
                raise RuntimeError(f"服务没有及时启动：\n{log_path.read_text(encoding='utf-8')}")

            console = _request(base + "/")
            assert b"reader-polls-panel" in console, "管理控制台没有加载投票面板"
            assert _request(base + "/assets/reader-poll.js"), "投票页面脚本没有加载"
            assert _request(base + "/assets/reader-poll.css"), "投票页面样式没有加载"
            now = datetime.now(timezone.utc)
            poll = _api(base, web_token, "/api/reader-polls", method="POST", body={
                "title": "选题草稿",
                "keyword": "投票草稿关键词",
                "options": ["草稿选项一", "草稿选项二"],
                "deadline": (now + timedelta(seconds=60)).isoformat(timespec="seconds"),
            })
            poll_id = poll["id"]
            poll = _api(base, web_token, f"/api/reader-polls/{poll_id}", method="PUT", body={
                "title": "读者下期选题",
                "keyword": "选题投票",
                "options": ["产品观察", "使用技巧"],
                "deadline": (datetime.now(timezone.utc) + timedelta(seconds=12)).isoformat(timespec="seconds"),
            })
            options = poll["options"]
            _api(base, web_token, f"/api/reader-polls/{poll_id}/publish", method="POST")

            ticket_urls = [
                _callback(base, callback_token, "openid-reader-a", "选题投票"),
                _callback(base, callback_token, "openid-reader-b", "选题投票"),
            ]
            parsed_urls = [urllib.parse.urlsplit(url) for url in ticket_urls]
            assert all("ticket=" in url.query for url in parsed_urls), "回调入口缺少身份票据"
            page = _request(ticket_urls[0])
            assert "微信读者投票".encode() in page, "H5 页面没有通过真实服务入口加载"
            tickets = [urllib.parse.parse_qs(url.query)["ticket"][0] for url in parsed_urls]

            def vote(index: int, option_index: int):
                return _request(
                    f"{base}/api/reader-polls/{poll_id}/vote",
                    method="POST",
                    body=json.dumps({"ticket": tickets[index], "option_id": options[option_index]["id"]}).encode(),
                    headers={"Content-Type": "application/json"},
                )

            vote(0, 0)
            vote(0, 1)
            vote(1, 0)
            public_path = f"/api/reader-polls/{poll_id}/public?ticket={urllib.parse.quote(tickets[0])}"
            personal_result = json.loads(_request(base + public_path).decode("utf-8"))
            assert personal_result["my_option_id"] == options[1]["id"], "用户改票未生效"
            assert "follower_id" not in json.dumps(personal_result), "公开结果暴露了参与者身份"

            aggregate = _api(base, web_token, f"/api/reader-polls/{poll_id}/results")
            assert aggregate["total"] == 2, "汇总应将改票后的每位用户只计一票"
            assert [item["votes"] for item in aggregate["options"]] == [1, 1], "选项票数汇总错误"
            csv_data = _request(
                f"{base}/api/reader-polls/{poll_id}/export.csv",
                headers={"Authorization": f"Bearer {web_token}"},
            ).decode("utf-8-sig")
            assert "产品观察" in csv_data and "使用技巧" in csv_data
            assert "openid-reader" not in csv_data, "CSV 汇总不应包含参与者身份"

            end_time = datetime.fromisoformat(poll["deadline"])
            while datetime.now(timezone.utc) <= end_time:
                time.sleep(0.1)
            closed_view = json.loads(_request(base + f"/api/reader-polls/{poll_id}/public").decode("utf-8"))
            assert closed_view["poll"]["status"] == "expired", "截止后页面没有显示已截止状态"
            assert closed_view["total"] == 2, "截止后公开结果没有保留"
            try:
                vote(1, 1)
            except RuntimeError as error:
                if "投票已截止" not in str(error):
                    raise
            else:
                raise RuntimeError("截止后仍可提交或修改选择")
            closed = _api(base, web_token, f"/api/reader-polls/{poll_id}/close", method="POST")
            assert closed["status"] == "closed", "关闭操作没有更新投票状态"
            closed_view = json.loads(_request(base + f"/api/reader-polls/{poll_id}/public").decode("utf-8"))
            assert closed_view["poll"]["status"] == "closed", "关闭后的页面没有保持只读"
        print("投票冒烟通过：控制台服务、发布、签名微信回调、两个身份投票与改票、截止结果和 CSV 汇总均符合预期。")
        print("该检查模拟了签名回调请求，未连接微信平台或测试号。")
    finally:
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
