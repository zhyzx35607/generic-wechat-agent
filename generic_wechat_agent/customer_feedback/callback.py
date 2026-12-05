from __future__ import annotations

import re
import threading

from G4W.core.storage import JsonStore

from .store import CustomerFeedbackStore


_ENTRY_WORDS = {"评价", "评价反馈", "feedback", "rate", "review"}
_EXIT_WORDS = {"0", "退出", "exit", "cancel", "取消"}
_SKIP_WORDS = {"跳过", "不填", "无", "没有", "skip"}


class FeedbackConversation:
    """Collect one short rating through persisted per-follower callback state."""

    def __init__(self, store: CustomerFeedbackStore) -> None:
        self.store = store
        self._state = JsonStore(store._feedback.path.with_name("customer-feedback-conversations.json"), {})
        self._lock = threading.RLock()

    def has_active_conversation(self, follower_id: str) -> bool:
        follower = str(follower_id or "").strip()
        if not follower:
            return False
        with self._lock:
            return follower in self._state.read()

    @staticmethod
    def is_customer_command(text: str) -> bool:
        return re.sub(r"\s+", " ", str(text or "").strip()).casefold() in _ENTRY_WORDS

    def respond(
        self,
        follower_id: str,
        text: str,
        *,
        occurred_at: str | float | int | None = None,
        message_id: str = "",
    ) -> str | None:
        follower = str(follower_id or "").strip()
        message = str(text or "").strip()
        if not follower or not message:
            return None

        normalized = re.sub(r"\s+", " ", message).casefold()
        with self._lock:
            states = self._state.read()
            state = states.get(follower)
            if normalized in _ENTRY_WORDS:
                states[follower] = {"step": "score"}
                self._state.write(states)
                invitation = self.store.get_settings()["invitation_text"]
                return f"{invitation}\n请回复 1–5 分（1 分最低，5 分最高），或发送「0」退出。"
            if state is None:
                return None
            if normalized in _EXIT_WORDS:
                states.pop(follower, None)
                self._state.write(states)
                return "已退出本次评价，您的反馈尚未提交。需要评价时，发送「评价」重新开始。"

            if state.get("step") == "score":
                if normalized not in {"1", "2", "3", "4", "5"}:
                    return "请回复 1、2、3、4 或 5 选择评分，也可发送「0」退出。"
                state = {"step": "comment", "score": int(normalized)}
                states[follower] = state
                self._state.write(states)
                return "谢谢！请补充一句感受；如不想留言，回复「跳过」。发送「0」可退出。"

            if state.get("step") == "comment":
                comment = "" if normalized in _SKIP_WORDS else message
                if len(comment) > 500:
                    return "留言请控制在 500 字以内，或回复「跳过」。"
                saved = self.store.create_feedback(
                    follower, state["score"], comment,
                    occurred_at=occurred_at, message_id=message_id,
                )
                states.pop(follower, None)
                self._state.write(states)
                suffix = f"留言：{saved['comment']}" if saved["comment"] else "未添加留言。"
                return f"感谢您的评价！已记录 {saved['score']} 分，{suffix}"

            states.pop(follower, None)
            self._state.write(states)
            return None
