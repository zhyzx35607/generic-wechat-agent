#!/usr/bin/env python3
"""Launch an isolated G4W server and smoke-test quick-reply variable preview."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(base_url: str, path: str, *, method: str = "GET", payload=None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"} if data is not None else {}
    req = urllib.request.Request(base_url + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}: {detail}") from error


def json_request(base_url: str, path: str, *, method: str = "GET", payload=None) -> dict:
    status, body = request(base_url, path, method=method, payload=payload)
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{method} {path} 未返回 JSON: {body.decode(errors='replace')}") from error


def start_server(state_dir: Path, log_path: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("G4W_")}
    environment.update({"G4W_STATE_DIR": str(state_dir), "G4W_WEB_TOKEN": ""})
    with log_path.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [sys.executable, "-m", "G4W", "web", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(
                    "G4W 进程提前退出，启动日志：\n"
                    + log_path.read_text(encoding="utf-8", errors="replace")
                )
            try:
                status, _ = request(base_url, "/health")
                if status == 200:
                    return process, base_url
            except (OSError, urllib.error.URLError):
                time.sleep(0.2)
    except Exception:
        stop_server(process)
        raise
    stop_server(process)
    raise RuntimeError(
        "等待 G4W 启动超时，启动日志：\n"
        + log_path.read_text(encoding="utf-8", errors="replace")
    )


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run_smoke(state_dir: Path, log_path: Path) -> None:
    process, base_url = start_server(state_dir, log_path)
    try:
        page_status, page = request(base_url, "/reply-snippets")
        script_status, script = request(base_url, "/assets/reply-snippets.js")
        page = page.decode("utf-8")
        script = script.decode("utf-8")
        assert page_status == script_status == 200, "常用回复管理页面或脚本未正常加载。"
        for element_id in (
            'id="placeholder-preview"',
            'id="placeholder-fields"',
            'id="placeholder-state"',
            'id="placeholder-content"',
        ):
            assert element_id in page, f"管理页面缺少变量预览控件：{element_id}"
        assert '"/api/reply-snippets/preview"' in script, "管理页面脚本未连接变量预览接口。"

        library_path = state_dir / "reply-snippets.json"
        empty_library = {"categories": [], "snippets": []}
        assert json_request(base_url, "/api/reply-snippets") == empty_library, "隔离状态目录启动时不为空。"
        content = "您好，{{称呼}}，预约日期 {{日期}}。"
        partial = json_request(
            base_url,
            "/api/reply-snippets/preview",
            method="POST",
            payload={"content": content, "values": {"称呼": "林女士"}},
        )
        assert partial == {
            "content": "您好，林女士，预约日期 {{日期}}。",
            "placeholders": ["称呼", "日期"],
            "missing": ["日期"],
            "ready": False,
        }, f"未填写变量的预览不正确：{partial}"

        complete = json_request(
            base_url,
            "/api/reply-snippets/preview",
            method="POST",
            payload={"content": content, "values": {"称呼": "林女士", "日期": "周五"}},
        )
        assert complete == {
            "content": "您好，林女士，预约日期 周五。",
            "placeholders": ["称呼", "日期"],
            "missing": [],
            "ready": True,
        }, f"已填写完整变量的预览不正确：{complete}"

        assert json_request(base_url, "/api/reply-snippets") == empty_library, "预览不应保存常用回复。"
        assert not library_path.exists(), "预览不应创建持久化常用回复文件。"
        print("常用回复变量预览实跑通过：页面、脚本、部分/完整填写及不落盘均正常。")
    finally:
        stop_server(process)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="g4w-quick-reply-preview-smoke-") as temp_dir:
        scratch = Path(temp_dir)
        run_smoke(scratch / "state", scratch / "server.log")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
