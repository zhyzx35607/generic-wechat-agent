from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _text(value: str, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}必须是文本。")
    value = value.strip()
    if not value or len(value) > limit or any(ord(char) < 32 for char in value):
        raise ValueError(f"{field}长度必须为 1 至 {limit} 个字符。")
    return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ConversationLabelStore:
    """Persist labels and their assignments to WeChat service conversations."""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "conversation-labels.json", {
            "labels": [],
            "assignments": {},
        })

    def list_labels(self) -> list[dict]:
        return [dict(label) for label in self._store.read().get("labels", [])]

    def create_label(self, name: str, color: str = "#64748b") -> dict:
        name = _text(name, "标签名称", 40)
        color = self._color(color)
        timestamp = _now()
        label = {
            "id": uuid.uuid4().hex,
            "name": name,
            "color": color,
            "created_at": timestamp,
            "updated_at": timestamp,
        }

        def add(state: dict) -> dict:
            labels = state.setdefault("labels", [])
            if any(item.get("name", "").casefold() == name.casefold() for item in labels):
                raise ValueError("已存在同名标签。")
            labels.append(label)
            return dict(label)

        return self._store.update(add)

    def update_label(
        self, label_id: str, *, name: str | None = None, color: str | None = None,
    ) -> dict:
        target = self._identifier(label_id, "标签标识")
        normalized_name = _text(name, "标签名称", 40) if name is not None else None
        normalized_color = self._color(color) if color is not None else None

        def update(state: dict) -> dict:
            labels = state.setdefault("labels", [])
            label = next((item for item in labels if item.get("id") == target), None)
            if label is None:
                raise ValueError("未找到该标签。")
            if normalized_name is not None and any(
                item.get("id") != target
                and item.get("name", "").casefold() == normalized_name.casefold()
                for item in labels
            ):
                raise ValueError("已存在同名标签。")
            if normalized_name is not None:
                label["name"] = normalized_name
            if normalized_color is not None:
                label["color"] = normalized_color
            label["updated_at"] = _now()
            return dict(label)

        return self._store.update(update)

    def delete_label(self, label_id: str) -> dict:
        target = self._identifier(label_id, "标签标识")

        def delete(state: dict) -> dict:
            labels = state.setdefault("labels", [])
            label = next((item for item in labels if item.get("id") == target), None)
            if label is None:
                raise ValueError("未找到该标签。")
            labels.remove(label)
            assignments = state.setdefault("assignments", {})
            for conversation_id, assigned in list(assignments.items()):
                remaining = [item for item in assigned if item != target]
                if remaining:
                    assignments[conversation_id] = remaining
                else:
                    assignments.pop(conversation_id, None)
            return dict(label)

        return self._store.update(delete)

    def assign_label(self, conversation_id: str, label_id: str) -> list[dict]:
        conversation = self._identifier(conversation_id, "会话标识")
        target = self._identifier(label_id, "标签标识")

        def assign(state: dict) -> list[dict]:
            label = next(
                (item for item in state.setdefault("labels", []) if item.get("id") == target), None,
            )
            if label is None:
                raise ValueError("未找到该标签。")
            assignments = state.setdefault("assignments", {})
            assigned = assignments.setdefault(conversation, [])
            if target not in assigned:
                assigned.append(target)
            return [dict(item) for item in state["labels"] if item.get("id") in assigned]

        return self._store.update(assign)

    def remove_label(self, conversation_id: str, label_id: str) -> list[dict]:
        conversation = self._identifier(conversation_id, "会话标识")
        target = self._identifier(label_id, "标签标识")

        def remove(state: dict) -> list[dict]:
            assignments = state.setdefault("assignments", {})
            assigned = [item for item in assignments.get(conversation, []) if item != target]
            if assigned:
                assignments[conversation] = assigned
            else:
                assignments.pop(conversation, None)
            return [dict(item) for item in state.setdefault("labels", []) if item.get("id") in assigned]

        return self._store.update(remove)

    def labels_for_conversation(self, conversation_id: str) -> list[dict]:
        conversation = self._identifier(conversation_id, "会话标识")
        state = self._store.read()
        assigned = set(state.get("assignments", {}).get(conversation, []))
        return [dict(item) for item in state.get("labels", []) if item.get("id") in assigned]

    def filter_conversations(
        self, conversations: list[dict], label_id: str | list[str] | None = None,
    ) -> list[dict]:
        if label_id is None:
            return list(conversations)
        values = [label_id] if isinstance(label_id, str) else label_id
        targets = {self._identifier(value, "标签标识") for value in values if value.strip()}
        if not targets:
            return list(conversations)
        assignments = self._store.read().get("assignments", {})
        return [
            item for item in conversations
            if targets.issubset(set(assignments.get(str(item.get("id") or ""), [])))
        ]

    @staticmethod
    def _identifier(value: str, field: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
            raise ValueError(f"{field}不能为空。")
        return value.strip()

    @staticmethod
    def _color(value: str) -> str:
        if not isinstance(value, str) or not _COLOR.fullmatch(value.strip()):
            raise ValueError("标签颜色必须是六位十六进制颜色。")
        return value.strip().lower()
