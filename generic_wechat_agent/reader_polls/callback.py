from __future__ import annotations

from urllib.parse import urlencode

from .store import ReaderPollStore


class ReaderPollConversation:
    """从已验证的微信文本回调中识别关键词并签发投票入口。"""

    def __init__(self, store: ReaderPollStore) -> None:
        self.store = store

    def respond(self, follower_id: str, text: str, base_url: str) -> str | None:
        poll = self.store.match_keyword(text)
        if poll is None:
            return None
        ticket = self.store.issue_ticket(poll["id"], follower_id)
        query = urlencode({"ticket": ticket})
        entry = f"{base_url.rstrip('/')}/reader-polls/{poll['id']}?{query}"
        return (
            f"投票：{poll['title']}\n截止时间：{poll['deadline']}\n"
            f"请打开页面选择，截止前可修改：\n{entry}"
        )
