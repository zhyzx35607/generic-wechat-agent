#!/usr/bin/env python3
"""通过隔离的本地 HTTP 应用验证会话消息收藏的完整流程。"""

from __future__ import annotations

from contextlib import contextmanager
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


ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = "local-conversation-message-bookmarks-smoke-token"
PRIMARY_SENDER = "wx-smoke-conversation-bookmarks-customer"
SECONDARY_SENDER = "wx-smoke-conversation-bookmarks-other"
OPERATOR = "烟测客服"
TARGET_TEXT = "CONVERSATION-BOOKMARK-SMOKE-TARGET-73"
SERVER = r"""
import os
from pathlib import Path
import uvicorn
from G4W.core.config import Config
from G4W.web.app import create_app

app = create_app(config=Config(state_dir=Path(os.environ["G4W_STATE_DIR"])))
inbox = app.state.service_inbox
sender = "wx-smoke-conversation-bookmarks-customer"
platform = "gh-smoke-conversation-bookmarks"
if not inbox.list_all_conversations():
    primary = inbox.request_handoff(
        sender, "收藏目标消息之前的上下文。", "conversation-bookmark-before",
        "2026-12-09T09:00:00+00:00", platform,
    )
    inbox.append_customer_message(
        sender, "请保留 CONVERSATION-BOOKMARK-SMOKE-TARGET-73 这条消息。",
        "conversation-bookmark-target", "2026-12-09T09:10:00+00:00", platform,
    )
    inbox.claim(primary["id"], "烟测客服")
    inbox.record_sent_reply(
        primary["id"], "烟测客服", "这是紧邻目标消息的客服回复。",
        platform, "conversation-bookmark-reply", "2026-12-09T09:20:00+00:00",
    )
    inbox.append_customer_message(
        sender, "收藏目标消息之后的上下文。", "conversation-bookmark-after",
        "2026-12-09T09:30:00+00:00", platform,
    )
    inbox.request_handoff(
        "wx-smoke-conversation-bookmarks-other", "另一个会话中的收藏样例。",
        "conversation-bookmark-secondary", "2026-12-10T10:00:00+00:00", platform,
    )

uvicorn.run(
    app, host="127.0.0.1", port=int(os.environ["G4W_SMOKE_PORT"]), log_level="critical",
)
"""


def request(base, path, *, method="GET", payload=None, authenticated=True, expected=200, **query):
    if query:
        path += "?" + urllib.parse.urlencode(query)
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if authenticated:
        headers["Authorization"] = f"Bearer {ACCESS_TOKEN}"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    assert status == expected, f"{method} {path} 应返回 HTTP {expected}，实际为 {status}：{body!r}"
    return json.loads(body) if body else None


@contextmanager
def server(state_dir: Path, scratch: Path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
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
        "TMPDIR": str(scratch),
        "TZ": "UTC",
    })
    log_path = scratch / f"server-{port}.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-c", SERVER], cwd=ROOT, env=environment,
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-5000:]
                    raise RuntimeError(f"隔离的本地应用未能启动：\n{log_tail}")
                try:
                    if request(base, "/health", authenticated=False)["status"] == "ok":
                        break
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError("隔离的本地应用启动超时。")
            yield base
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def bookmark_message(base, text, tags, note=""):
    search = request(base, "/api/conversation-search", q=text, context_window=0)
    assert len(search["results"]) == 1, f"目标消息应唯一命中：{search}"
    source = search["results"][0]
    bookmark = request(base, "/api/message-bookmarks", method="POST", expected=201, payload={
        "conversation_id": source["conversation_id"],
        "message_index": source["message_index"],
        "tags": tags,
        "note": note,
    })
    assert isinstance(bookmark["id"], str) and bookmark["id"]
    return source, bookmark


def main() -> int:
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    with tempfile.TemporaryDirectory(
        prefix="g4w-conversation-message-bookmarks-", dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        with server(state_dir, scratch) as base:
            request(base, "/api/message-bookmarks", authenticated=False, expected=401)
            tags, note = ["urgent", "orders"], "核实订单的处理进度。"
            target, created = bookmark_message(base, TARGET_TEXT, tags, note)
            primary_id = created["id"]
            primary_path = "/api/message-bookmarks/" + urllib.parse.quote(primary_id, safe="")
            assert target["sender"] == PRIMARY_SENDER
            assert isinstance(target["message_index"], int)
            assert created["conversation_id"] == target["conversation_id"]
            assert created["message_index"] == target["message_index"]
            assert created["text"] == target["text"]
            assert created["message_created_at"] == target["created_at"]
            assert created["sender"] == PRIMARY_SENDER
            assert created["tags"] == tags
            assert created["note"] == note

            secondary, other = bookmark_message(base, "另一个会话中的收藏样例", ["reading"])
            reply, operator = bookmark_message(base, "这是紧邻目标消息的客服回复", ["reply"])
            assert secondary["sender"] == SECONDARY_SENDER
            assert reply["conversation_id"] == target["conversation_id"]
            assert operator["sender"] == OPERATOR
            for sender, identifier in ((PRIMARY_SENDER, primary_id), (OPERATOR, operator["id"])):
                filtered = request(
                    base, "/api/message-bookmarks",
                    conversation_id=target["conversation_id"], sender=sender,
                )
                assert [item["id"] for item in filtered["bookmarks"]] == [identifier], filtered

            filtered = request(
                base, "/api/message-bookmarks", conversation_id=target["conversation_id"],
                sender=PRIMARY_SENDER, tag="orders", start_time="2026-12-09", end_time="2026-12-09",
            )
            assert [item["id"] for item in filtered["bookmarks"]] == [primary_id]
            exact = request(
                base, "/api/message-bookmarks",
                start_time=target["created_at"], end_time=target["created_at"],
            )
            assert [item["id"] for item in exact["bookmarks"]] == [primary_id]

            context = request(base, primary_path + "/context", window=1)
            assert context["bookmark"]["id"] == primary_id
            assert [message["text"] for message in context["messages"]] == [
                "收藏目标消息之前的上下文。", target["text"], "这是紧邻目标消息的客服回复。",
            ], context
            sources = [message for message in context["messages"] if message["is_source"]]
            assert len(sources) == 1 and sources[0]["index"] == target["message_index"]
            assert context["has_more_before"] is False
            assert context["has_more_after"] is True

            updated = request(base, primary_path, method="PUT", payload={
                "tags": ["archived", "verified"], "note": "已核实并归档订单记录。",
            })
            assert updated["id"] == primary_id
            assert updated["tags"] == ["archived", "verified"]
            assert updated["note"] == "已核实并归档订单记录。"
            assert request(base, "/api/message-bookmarks", tag="urgent")["bookmarks"] == []
            archived = request(base, "/api/message-bookmarks", tag="archived")
            assert archived["bookmarks"] == [updated]

        with server(state_dir, scratch) as base:
            restored = request(base, "/api/message-bookmarks", tag="archived")
            assert restored["bookmarks"] == [updated]
            request(base, primary_path, method="DELETE", expected=204)
            after_delete = request(base, "/api/message-bookmarks", tag="archived")
            assert after_delete["bookmarks"] == []
            assert "没有找到匹配收藏" in after_delete["message"]
            remaining = request(base, "/api/message-bookmarks")
            assert {item["id"] for item in remaining["bookmarks"]} == {other["id"], operator["id"]}

    print(
        "会话消息收藏 HTTP 冒烟验证通过：真实消息定位、收藏快照、双向发送者与组合筛选、"
        "精确时间、上下文、备注和标签更新、重启恢复、取消收藏及中文空结果提示均正常。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
