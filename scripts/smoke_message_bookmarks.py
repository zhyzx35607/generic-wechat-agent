#!/usr/bin/env python3
"""通过隔离的本地 HTTP 应用验证消息收藏及标签筛选流程。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "local-message-bookmarks-smoke-token"
SEARCH_TERM = "MESSAGE-BOOKMARK-SMOKE-ALPHA-42"
SERVER = r"""
import os
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

state_dir = Path(os.environ["G4W_STATE_DIR"])
app = create_app(config=Config(state_dir=state_dir))
inbox = app.state.service_inbox

inbox.request_handoff(
    "synthetic-bookmark-primary",
    "请保存 MESSAGE-BOOKMARK-SMOKE-ALPHA-42 的订单记录。",
    "bookmark-primary-message",
    "2026-12-01T09:02:00+00:00",
    "gh-local-bookmark",
)
inbox.request_handoff(
    "synthetic-bookmark-secondary",
    "请跟进 MESSAGE-BOOKMARK-SMOKE-ALPHA-42 的退款进度。",
    "bookmark-secondary-message",
    "2026-12-01T09:03:00+00:00",
    "gh-local-bookmark",
)

uvicorn.run(
    app,
    host="127.0.0.1",
    port=int(os.environ["G4W_SMOKE_PORT"]),
    log_level="critical",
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


def start_server(state_dir: Path, port: int, scratch: Path):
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
        "TZ": "UTC",
    })
    log = (scratch / "server.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-c", SERVER],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, log


def stop_server(process: subprocess.Popen, log) -> None:
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    log.close()


def require_status(status: int, expected: int, action: str, result) -> None:
    assert status == expected, f"{action}应返回 HTTP {expected}，实际为 HTTP {status}：{result}"


def request_path(path: str, **params) -> str:
    return f"{path}?{urllib.parse.urlencode(params)}"


def main() -> int:
    scratch = Path(tempfile.mkdtemp(
        prefix="g4w-message-bookmarks-",
        dir=os.environ.get("TMPDIR") or tempfile.gettempdir(),
    ))
    state_dir = scratch / "state"
    state_dir.mkdir()
    port = reserve_port()
    base = f"http://127.0.0.1:{port}"
    process, log = start_server(state_dir, port, scratch)

    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                log.flush()
                tail = (scratch / "server.log").read_text(encoding="utf-8", errors="replace")[-5000:]
                raise RuntimeError(f"本地消息收藏应用启动失败：\n{tail}")
            try:
                status, health = request(base, "/health", authenticated=False)
                if status == 200 and health.get("status") == "ok":
                    break
            except (OSError, TimeoutError, urllib.error.URLError):
                time.sleep(0.1)
        else:
            raise RuntimeError("本地消息收藏应用启动超时。")

        status, unauthorized = request(base, "/api/message-bookmarks", authenticated=False)
        require_status(status, 401, "未认证的消息收藏读取", unauthorized)

        status, search = request(
            base,
            request_path("/api/conversation-search", q=SEARCH_TERM, context_window=0),
        )
        require_status(status, 200, "读取真实会话搜索结果", search)
        results = search["results"]
        assert len(results) == 2, f"搜索结果应包含两条合成消息：{results}"
        by_follower = {item["follower_id"]: item for item in results}
        primary = by_follower["synthetic-bookmark-primary"]
        secondary = by_follower["synthetic-bookmark-secondary"]
        assert isinstance(primary.get("message_index"), int)
        assert isinstance(secondary.get("message_index"), int)

        primary_tags = ["urgent", "orders"]
        secondary_tags = ["follow-up"]
        status, created_primary = request(
            base,
            "/api/message-bookmarks",
            method="POST",
            payload={
                "conversation_id": primary["conversation_id"],
                "message_index": primary["message_index"],
                "tags": primary_tags,
            },
        )
        require_status(status, 201, "收藏第一条搜索命中消息", created_primary)
        primary_bookmark = created_primary.get("bookmark", created_primary)
        assert isinstance(primary_bookmark.get("id"), str) and primary_bookmark["id"]

        status, created_secondary = request(
            base,
            "/api/message-bookmarks",
            method="POST",
            payload={
                "conversation_id": secondary["conversation_id"],
                "message_index": secondary["message_index"],
                "tags": secondary_tags,
            },
        )
        require_status(status, 201, "收藏第二条搜索命中消息", created_secondary)
        secondary_bookmark = created_secondary.get("bookmark", created_secondary)
        assert isinstance(secondary_bookmark.get("id"), str) and secondary_bookmark["id"]

        status, urgent_response = request(
            base, request_path("/api/message-bookmarks", tag="urgent"),
        )
        require_status(status, 200, "按 urgent 标签筛选收藏", urgent_response)
        urgent_bookmarks = urgent_response["bookmarks"]
        assert len(urgent_bookmarks) == 1, f"urgent 标签应只命中一条收藏：{urgent_bookmarks}"
        stored = urgent_bookmarks[0]
        assert stored["id"] == primary_bookmark["id"]
        assert stored["conversation_id"] == primary["conversation_id"]
        assert stored["message_index"] == primary["message_index"]
        assert stored["text"] == primary["text"]
        assert stored["sender"] == primary["sender"]
        assert stored["message_created_at"] == primary["created_at"]
        assert stored["tags"] == primary_tags

        status, changed = request(
            base,
            f"/api/message-bookmarks/{urllib.parse.quote(primary_bookmark['id'], safe='')}",
            method="PUT",
            payload={"tags": ["archived"]},
        )
        require_status(status, 200, "更新收藏标签", changed)
        changed_bookmark = changed.get("bookmark", changed)
        assert changed_bookmark["id"] == primary_bookmark["id"]
        assert changed_bookmark["tags"] == ["archived"]

        status, old_tag_results = request(
            base, request_path("/api/message-bookmarks", tag="urgent"),
        )
        require_status(status, 200, "确认旧标签筛选已排除收藏", old_tag_results)
        assert old_tag_results["bookmarks"] == []
        status, archived_results = request(
            base, request_path("/api/message-bookmarks", tag="archived"),
        )
        require_status(status, 200, "按新标签筛选收藏", archived_results)
        assert [item["id"] for item in archived_results["bookmarks"]] == [primary_bookmark["id"]]

        status, deleted = request(
            base,
            f"/api/message-bookmarks/{urllib.parse.quote(primary_bookmark['id'], safe='')}",
            method="DELETE",
        )
        require_status(status, 204, "取消消息收藏", deleted)
        status, after_delete = request(
            base, request_path("/api/message-bookmarks", tag="archived"),
        )
        require_status(status, 200, "确认取消收藏后不可见", after_delete)
        assert after_delete["bookmarks"] == []

        status, remaining = request(base, "/api/message-bookmarks")
        require_status(status, 200, "读取剩余收藏", remaining)
        assert [item["id"] for item in remaining["bookmarks"]] == [secondary_bookmark["id"]]

        print(
            "消息收藏 HTTP 冒烟验证通过：搜索结果定位、原始消息信息保存、按标签筛选、"
            "改标签及取消收藏后不可见均正常。"
        )
        return 0
    finally:
        stop_server(process, log)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
