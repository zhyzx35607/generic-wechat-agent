from __future__ import annotations

import argparse
import csv
import hashlib
import io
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
from datetime import datetime, timedelta, timezone
from pathlib import Path


_WORKSPACE = Path(__file__).resolve().parents[1]
_CALLBACK_TOKEN = "event-signup-local-smoke-token"


def _free_port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return int(server.getsockname()[1])


def _wait_for_server(base_url: str, process: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"G4W 进程已退出，启动日志：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            _request(base_url, "GET", "/health")
            return
        except (OSError, urllib.error.URLError):
            time.sleep(0.2)
    raise RuntimeError(f"等待 G4W 启动超时，启动日志：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def _request(
    base_url: str,
    method: str,
    path: str,
    body: dict | None = None,
) -> tuple[bytes, str]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"} if data is not None else {}
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}", data=data, headers=headers, method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{detail}") from error


def _json_request(base_url: str, method: str, path: str, body: dict | None = None) -> dict:
    payload, _ = _request(base_url, method, path, body)
    try:
        return json.loads(payload)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{method} {path} 未返回 JSON：{payload.decode(errors='replace')}") from error


def _signed_query() -> str:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hashlib.sha1("".join(sorted((_CALLBACK_TOKEN, timestamp, nonce))).encode()).hexdigest()
    return urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})


def _message_xml(sender: str, text: str, message_id: int) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_local_smoke"),
        ("FromUserName", sender),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", text),
        ("MsgId", str(message_id)),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _send_message(base_url: str, sender: str, text: str, message_id: int) -> str:
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/wechat/callback?{_signed_query()}",
        data=_message_xml(sender, text, message_id),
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
    reply = root.findtext("Content", default="").strip()
    if not reply:
        raise RuntimeError(f"微信 XML 回调没有文本回复：{payload.decode(errors='replace')}")
    return reply


def _event_id(payload: dict) -> str:
    event = payload.get("event", payload)
    identifier = event.get("id") or event.get("event_id")
    if not identifier:
        raise RuntimeError(f"创建活动响应缺少活动编号：{payload}")
    return str(identifier)


def _checkin_code(reply: str) -> str:
    for line in reply.splitlines():
        if "签到码" in line and (":" in line or "：" in line):
            code = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            if code:
                return code
    raise RuntimeError(f"报名回复中没有签到码：{reply}")


def _csv_rows(base_url: str, event_id: str) -> list[dict[str, str]]:
    payload, _ = _request(base_url, "GET", f"/api/event-signup/{event_id}/export.csv")
    content = payload.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(content)))
    if not rows:
        raise RuntimeError(f"报名导出 CSV 没有报名记录：{content}")
    return rows


def _find_csv_row(rows: list[dict[str, str]], follower: str) -> dict[str, str]:
    for row in rows:
        if row.get("微信用户") == follower or row.get("follower_id") == follower:
            return row
    raise RuntimeError(f"CSV 中找不到微信用户 {follower} 的记录：{rows}")


def _run_flow(base_url: str) -> None:
    event_time = (datetime.now(timezone.utc) + timedelta(days=7)).replace(microsecond=0).isoformat()
    created = _json_request(base_url, "POST", "/api/event-signup", {
        "name": "本地冒烟读书会",
        "event_time": event_time,
        "location": "社区阅读室",
        "capacity": 2,
        "keyword": "小型读书会报名",
    })
    event_id = _event_id(created)
    _json_request(base_url, "POST", f"/api/event-signup/{event_id}/publish", {})

    first = _send_message(base_url, "smoke_reader_one", "小型读书会报名", 1)
    second = _send_message(base_url, "smoke_reader_two", "小型读书会报名", 2)
    first_code = _checkin_code(first)
    second_code = _checkin_code(second)
    if "报名成功" not in first or "报名成功" not in second:
        raise RuntimeError(f"前两位用户未收到成功报名回复：\n{first}\n{second}")

    full = _send_message(base_url, "smoke_reader_three", "小型读书会报名", 3)
    if "满" not in full and "名额" not in full:
        raise RuntimeError(f"第三位用户未收到满额提示：{full}")

    cancelled = _send_message(base_url, "smoke_reader_one", f"取消报名 {first_code}", 4)
    if "取消" not in cancelled:
        raise RuntimeError(f"取消报名未得到确认：{cancelled}")
    replacement = _send_message(base_url, "smoke_reader_three", "小型读书会报名", 5)
    replacement_code = _checkin_code(replacement)
    if "报名成功" not in replacement:
        raise RuntimeError(f"取消释放名额后补报未成功：{replacement}")

    checked_in = _json_request(
        base_url, "POST", f"/api/event-signup/{event_id}/check-in", {"code": second_code},
    )
    if checked_in.get("status") not in {"attended", "checked_in", "已签到"}:
        raise RuntimeError(f"控制台签到结果不正确：{checked_in}")

    rows = _csv_rows(base_url, event_id)
    cancelled_row = _find_csv_row(rows, "smoke_reader_one")
    checked_row = _find_csv_row(rows, "smoke_reader_two")
    replacement_row = _find_csv_row(rows, "smoke_reader_three")
    if "已签到" not in str(checked_row) and "checked_in" not in str(checked_row):
        raise RuntimeError(f"CSV 未记录签到状态：{checked_row}")
    if "已取消" not in str(cancelled_row) and "cancelled" not in str(cancelled_row):
        raise RuntimeError(f"CSV 未记录取消状态：{cancelled_row}")
    if replacement_code not in str(replacement_row):
        raise RuntimeError(f"CSV 中的补报名签到码不正确：{replacement_row}")
    if "已报名" not in str(replacement_row) and "registered" not in str(replacement_row):
        raise RuntimeError(f"CSV 未记录补报名状态：{replacement_row}")
    print("本地真实应用 HTTP 冒烟通过：两人报名、第三人满额、取消释放名额、补报、控制台签到与 CSV 状态核对。")
    print("此脚本使用本地 XML HTTP 请求，不代表已通过微信测试号实机验收。")


def run() -> None:
    temporary_root = _WORKSPACE / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="event-signup-smoke-", dir=temporary_root) as directory:
            isolated_state = Path(directory) / "state"
            log_path = Path(directory) / "server.log"
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            environment = os.environ.copy()
            environment.update({
                "G4W_STATE_DIR": str(isolated_state),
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
                try:
                    _wait_for_server(base_url, process, log_path)
                    _run_flow(base_url)
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
    finally:
        try:
            temporary_root.rmdir()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动隔离的 G4W 应用并通过 HTTP 验收活动报名流程。")
    parser.parse_args(argv)
    run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
