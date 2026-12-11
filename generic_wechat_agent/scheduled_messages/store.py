from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from typing import Callable

from G4W.core.storage import JsonStore


SHANGHAI = timezone(timedelta(hours=8))


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 and char not in "\n\t" for char in result):
        raise ValueError(f"{label}长度必须为 1 到 {limit} 个字符。")
    return result


def _timestamp(value) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
        if isfinite(result):
            return result
        raise ValueError("发送时间无效。")
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("请选择发送时间。")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("发送时间须使用 ISO 日期时间格式。") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.timestamp()


class ScheduledMessageStore:
    """保存会话预约消息，并在到期时通过注入的微信客服发送流程投递。"""

    def __init__(
        self,
        state_dir: str | Path,
        sender: Callable[[str, str, dict], object],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = JsonStore(Path(state_dir) / "scheduled-messages.json", {"messages": []})
        self._sender = sender
        self._clock = clock
        self._dispatch_lock = threading.Lock()
        self._recover_interrupted_sends()

    def _recover_interrupted_sends(self) -> None:
        """Close attempts left in progress by a process that stopped unexpectedly."""
        now = self._clock()

        def recover(state: dict) -> None:
            for message in state.get("messages", []):
                if message.get("status") == "sending":
                    message.update({
                        "status": "failed",
                        "result": {
                            "status": "failed",
                            "error": "应用在发送过程中停止，发送结果无法确认；请核对微信客服记录。",
                        },
                        "updated_at": now,
                    })

        self._store.update(recover)

    def create(
        self,
        conversation_id: dict | str,
        text: str | None = None,
        send_at: str | float | None = None,
        *,
        follower_id: str | None = None,
        recipient_name: str = "",
    ) -> dict:
        payload = self._payload(conversation_id, text, send_at, follower_id, recipient_name)
        message = self._normalize(payload)
        now = self._clock()
        message.update({
            "id": f"scheduled-message-{uuid.uuid4().hex[:12]}",
            "status": "scheduled",
            "created_at": now,
            "updated_at": now,
            "result": None,
        })

        def add(state: dict) -> dict:
            state.setdefault("messages", []).append(message)
            return dict(message)

        return self._store.update(add)

    def update(
        self,
        message_id: str,
        payload: dict | None = None,
        *,
        conversation_id: str | None = None,
        text: str | None = None,
        send_at: str | float | None = None,
        follower_id: str | None = None,
        recipient_name: str | None = None,
    ) -> dict:
        changes = dict(payload or {})
        changes.update({
            key: value for key, value in {
                "conversation_id": conversation_id,
                "text": text,
                "send_at": send_at,
                "follower_id": follower_id,
                "recipient_name": recipient_name,
            }.items() if value is not None
        })

        def apply(state: dict) -> dict:
            message = self._find(state, message_id)
            if message.get("status") != "scheduled":
                raise ValueError("只有待发送的预约消息可以编辑。")
            message.update(self._normalize({**message, **changes}))
            message["updated_at"] = self._clock()
            return dict(message)

        return self._store.update(apply)

    def cancel(self, message_id: str) -> dict:
        def apply(state: dict) -> dict:
            message = self._find(state, message_id)
            if message.get("status") != "scheduled":
                raise ValueError("只有待发送的预约消息可以取消。")
            message.update({"status": "cancelled", "updated_at": self._clock()})
            return dict(message)

        return self._store.update(apply)

    def get(self, message_id: str) -> dict:
        return dict(self._find(self._store.read(), message_id))

    def list_messages(
        self, conversation_id: str | None = None, status: str | None = None,
    ) -> list[dict]:
        messages = self._store.read().get("messages", [])
        if conversation_id is not None:
            target = str(conversation_id).strip()
            messages = [item for item in messages if item.get("conversation_id") == target]
        if status is not None:
            messages = [item for item in messages if item.get("status") == status]
        return [dict(item) for item in sorted(messages, key=lambda item: item.get("send_at", 0))]

    def dispatch_due(self, now: float | None = None, limit: int = 20) -> int:
        """投递到期消息并保存发送结果；返回完成处理的消息数。"""
        if not self._dispatch_lock.acquire(blocking=False):
            return 0
        try:
            current_time = self._clock() if now is None else float(now)
            due = [
                item for item in self._store.read().get("messages", [])
                if item.get("status") == "scheduled" and float(item.get("send_at", 0)) <= current_time
            ]
            due.sort(key=lambda item: item.get("send_at", 0))
            processed = 0
            for candidate in due[:max(0, int(limit))]:
                message = self._store.update(
                    lambda state, item=candidate: self._claim(state, item["id"], current_time)
                )
                if message is None:
                    continue
                result = {"sent_at": self._clock()}
                try:
                    response = self._sender(message["follower_id"], message["text"], dict(message))
                    if isinstance(response, dict) and response.get("errcode") not in (None, 0, "0"):
                        raise RuntimeError(str(response.get("errmsg") or f"微信发送失败（{response['errcode']}）。"))
                    result["status"] = "sent"
                    if isinstance(response, dict):
                        result["response"] = response
                except Exception as exc:
                    result["status"] = "failed"
                    result["error"] = str(exc).strip()[:500] or "发送失败。"
                self._store.update(
                    lambda state, item_id=message["id"], delivery=result: self._finish(state, item_id, delivery)
                )
                processed += 1
            return processed
        finally:
            self._dispatch_lock.release()

    @staticmethod
    def _payload(
        conversation_id: dict | str,
        text: str | None,
        send_at: str | float | None,
        follower_id: str | None,
        recipient_name: str,
    ) -> dict:
        if isinstance(conversation_id, dict):
            return dict(conversation_id)
        return {
            "conversation_id": conversation_id,
            "text": text,
            "send_at": send_at,
            "follower_id": follower_id,
            "recipient_name": recipient_name,
        }

    def _normalize(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("预约消息必须是 JSON 对象。")
        conversation_id = _text(payload.get("conversation_id"), "会话标识", 200)
        follower_id = _text(payload.get("follower_id"), "微信用户标识", 200)
        text = _text(payload.get("text", payload.get("content")), "消息内容", 4000)
        if len(text.encode("utf-8")) > 2048:
            raise ValueError("消息内容不能超过微信公众号客服文本消息的 2048 字节限制。")
        send_at = _timestamp(payload.get("send_at"))
        if send_at <= self._clock():
            raise ValueError("发送时间必须晚于当前时间。")
        return {
            "conversation_id": conversation_id,
            "follower_id": follower_id,
            "recipient_name": str(payload.get("recipient_name") or "").strip()[:120],
            "text": text,
            "send_at": send_at,
        }

    @staticmethod
    def _find(state: dict, message_id: str) -> dict:
        item = next((row for row in state.get("messages", []) if row.get("id") == message_id), None)
        if item is None:
            raise KeyError(message_id)
        return item

    def _claim(self, state: dict, message_id: str, now: float) -> dict | None:
        message = self._find(state, message_id)
        if message.get("status") != "scheduled" or float(message.get("send_at", 0)) > now:
            return None
        message.update({"status": "sending", "updated_at": self._clock()})
        return dict(message)

    def _finish(self, state: dict, message_id: str, result: dict) -> None:
        message = self._find(state, message_id)
        message.update({
            "status": result["status"],
            "result": result,
            "updated_at": self._clock(),
        })
