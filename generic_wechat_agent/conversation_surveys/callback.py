from __future__ import annotations

from .store import SurveyStore


class SurveyConversation:
    """将已验证的微信文本消息交给问卷会话状态机。"""

    def __init__(self, store: SurveyStore) -> None:
        self.store = store

    def respond(self, follower_id: str, text: str) -> str | None:
        return self.store.respond(follower_id, text)

    def has_active_conversation(self, follower_id: str) -> bool:
        return self.store.has_active_conversation(follower_id)

    def has_paused_conversation(self, follower_id: str) -> bool:
        return self.store.has_paused_conversation(follower_id)
