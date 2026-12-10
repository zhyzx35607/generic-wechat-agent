from __future__ import annotations

from pathlib import Path

from generic_wechat_agent.keyword_replies import KeywordReplyStore


class FAQManagerStore:
    """用问题和答案字段管理关键词回复，共用应用现有持久化数据。"""

    def __init__(self, state_dir: str | Path, replies: KeywordReplyStore | None = None) -> None:
        self._replies = replies or KeywordReplyStore(state_dir)

    def list_faqs(self) -> list[dict]:
        return [self._faq(rule) for rule in self._replies.list_rules()]

    def create_faq(self, payload: dict) -> dict:
        return self._faq(self._replies.create_rule(self._rule(payload)))

    def update_faq(self, faq_id: str, payload: dict) -> dict:
        return self._faq(self._replies.update_rule(faq_id, self._rule(payload, partial=True)))

    def set_enabled(self, faq_id: str, enabled: bool) -> dict:
        return self._faq(self._replies.set_enabled(faq_id, enabled))

    def delete_faq(self, faq_id: str) -> None:
        self._replies.delete_rule(faq_id)

    def match(self, text: str) -> dict | None:
        matched = self._replies.match(text)
        return self._faq(matched) if matched else None

    def preview(
        self,
        text: str,
        draft: dict | None = None,
        replacing_faq_id: str | None = None,
    ) -> dict:
        result = self._replies.preview(
            text,
            self._rule(draft) if draft is not None else None,
            replacing_faq_id,
        )
        faq = self._faq(result["rule"]) if result["rule"] else None
        return {
            "matched": result["matched"],
            "faq": faq,
            "answer": faq["answer"] if faq else None,
            "match_mode": result["match_mode"],
            "draft": result["draft"],
        }

    @staticmethod
    def _rule(payload: dict, *, partial: bool = False) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("常见问题必须是 JSON 对象。")
        result = dict(payload)
        if "question" in result:
            result["name"] = result.pop("question")
        if "answer" in result:
            result["reply"] = result.pop("answer")
        if partial:
            result = {key: value for key, value in result.items() if key in {
                "name", "keywords", "match_mode", "reply", "enabled",
            }}
        return result

    @staticmethod
    def _faq(rule: dict) -> dict:
        faq = dict(rule)
        faq["question"] = faq.pop("name")
        faq["answer"] = faq.pop("reply")
        return faq
