from __future__ import annotations

from .store import SurveyStore


class SurveyConversation:
    """将已验证的微信文本消息交给问卷会话状态机。"""

    def __init__(self, store: SurveyStore) -> None:
        self.store = store

    def respond(self, follower_id: str, text: str, message_id: str = "") -> str | None:
        # A retried completion may no longer look like an active survey message.
        # Let the store replay its cached reply before checking the current state.
        if not message_id and not self.should_handle(follower_id, text):
            return None
        return self.store.respond(follower_id, text, message_id=message_id)

    def should_handle(self, follower_id: str, text: str) -> bool:
        """仅接管已开始的答题、明确继续操作或已发布问卷名称。"""
        follower = str(follower_id or "").strip()
        message = str(text or "").strip()
        if not follower or not message:
            return False
        if self.store.has_active_conversation(follower):
            return True
        if self.store.has_paused_conversation(follower) and message in {
            "继续", "继续答题", "退出", "退出问卷",
        }:
            return True
        return self.store.match_keyword(message) is not None

    def has_active_conversation(self, follower_id: str) -> bool:
        return self.store.has_active_conversation(follower_id)

    def has_paused_conversation(self, follower_id: str) -> bool:
        return self.store.has_paused_conversation(follower_id)
