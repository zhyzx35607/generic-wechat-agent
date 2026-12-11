from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


def _identifier(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
        raise ValueError(f"{field}不能为空。")
    return value.strip()


def _position(value: int, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field}必须是非负整数。")
    return value


class ConversationDraftStore:
    """持久化操作员私有的会话文字草稿和编辑位置。"""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "conversation-drafts.json", {"drafts": {}})

    def save(
        self,
        operator_id: str,
        conversation_id: str,
        text: str,
        selection_start: int = 0,
        selection_end: int | None = None,
    ) -> dict | None:
        operator = _identifier(operator_id, "操作员标识")
        conversation = _identifier(conversation_id, "会话标识")
        if not isinstance(text, str):
            raise ValueError("草稿内容必须是文本。")
        if not text:
            self.clear(operator, conversation)
            return None
        start = _position(selection_start, "编辑位置")
        end = _position(selection_end if selection_end is not None else start, "选择结束位置")
        draft = {
            "conversation_id": conversation,
            "text": text,
            "selection_start": start,
            "selection_end": end,
            "status": "unsent",
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        }

        def save_to(state: dict) -> dict:
            state.setdefault("drafts", {}).setdefault(operator, {})[conversation] = draft
            return dict(draft)

        return self._store.update(save_to)

    def get(self, operator_id: str, conversation_id: str) -> dict | None:
        operator = _identifier(operator_id, "操作员标识")
        conversation = _identifier(conversation_id, "会话标识")
        draft = self._store.read().get("drafts", {}).get(operator, {}).get(conversation)
        return dict(draft) if draft else None

    def list_for_operator(self, operator_id: str) -> list[dict]:
        operator = _identifier(operator_id, "操作员标识")
        drafts = self._store.read().get("drafts", {}).get(operator, {})
        return sorted(
            (dict(draft) for draft in drafts.values()),
            key=lambda draft: draft.get("updated_at", ""),
            reverse=True,
        )

    def clear(self, operator_id: str, conversation_id: str) -> bool:
        operator = _identifier(operator_id, "操作员标识")
        conversation = _identifier(conversation_id, "会话标识")

        def remove(state: dict) -> bool:
            owners = state.setdefault("drafts", {})
            drafts = owners.get(operator, {})
            existed = drafts.pop(conversation, None) is not None
            if not drafts:
                owners.pop(operator, None)
            return existed

        return self._store.update(remove)
