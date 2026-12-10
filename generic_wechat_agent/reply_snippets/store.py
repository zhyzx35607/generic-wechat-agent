from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


def _name(value: str, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}必须是文本。")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"{field}长度必须为 1 至 {limit} 个字符。")
    return result


def _content(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("回复内容必须是文本。")
    if not value.strip() or len(value.encode("utf-8")) > 2048 or any(
        ord(char) < 32 and char not in "\n\r\t" for char in value
    ):
        raise ValueError("回复内容必须为 1 至 2048 个 UTF-8 字节。")
    return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ReplySnippetStore:
    """将常用回复及分类保存在应用状态目录中。"""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "reply-snippets.json", {
            "categories": [],
            "snippets": [],
        })

    def list_items(self) -> dict:
        state = self._store.read()
        return {
            "categories": [dict(item) for item in state.get("categories", [])],
            "snippets": [dict(item) for item in state.get("snippets", [])],
        }

    def create_category(self, name: str) -> dict:
        normalized_name = _name(name, "分类名称", 40)
        timestamp = _now()
        category = {
            "id": uuid.uuid4().hex,
            "name": normalized_name,
            "created_at": timestamp,
            "updated_at": timestamp,
        }

        def add(state: dict) -> dict:
            categories = state.setdefault("categories", [])
            if any(item.get("name", "").casefold() == normalized_name.casefold() for item in categories):
                raise ValueError("已存在同名分类。")
            categories.append(category)
            return dict(category)

        return self._store.update(add)

    def update_category(self, category_id: str, name: str) -> dict:
        target = self._identifier(category_id, "分类标识")
        normalized_name = _name(name, "分类名称", 40)

        def update(state: dict) -> dict:
            categories = state.setdefault("categories", [])
            category = next((item for item in categories if item.get("id") == target), None)
            if category is None:
                raise KeyError(target)
            if any(
                item.get("id") != target
                and item.get("name", "").casefold() == normalized_name.casefold()
                for item in categories
            ):
                raise ValueError("已存在同名分类。")
            category["name"] = normalized_name
            category["updated_at"] = _now()
            return dict(category)

        return self._store.update(update)

    def delete_category(self, category_id: str) -> dict:
        target = self._identifier(category_id, "分类标识")

        def delete(state: dict) -> dict:
            categories = state.setdefault("categories", [])
            category = next((item for item in categories if item.get("id") == target), None)
            if category is None:
                raise KeyError(target)
            categories.remove(category)
            for snippet in state.setdefault("snippets", []):
                if snippet.get("category_id") == target:
                    snippet["category_id"] = None
                    snippet["updated_at"] = _now()
            return dict(category)

        return self._store.update(delete)

    def create_snippet(self, title: str, category_id: str | None, content: str) -> dict:
        normalized_title = _name(title, "回复标题", 100)
        normalized_content = _content(content)
        normalized_category_id = self._optional_identifier(category_id, "分类标识")
        timestamp = _now()
        snippet = {
            "id": uuid.uuid4().hex,
            "title": normalized_title,
            "category_id": normalized_category_id,
            "content": normalized_content,
            "created_at": timestamp,
            "updated_at": timestamp,
        }

        def add(state: dict) -> dict:
            self._require_category(state, normalized_category_id)
            state.setdefault("snippets", []).append(snippet)
            return dict(snippet)

        return self._store.update(add)

    def update_snippet(
        self, snippet_id: str, *, title: str, category_id: str | None, content: str,
    ) -> dict:
        target = self._identifier(snippet_id, "回复标识")
        normalized_title = _name(title, "回复标题", 100)
        normalized_content = _content(content)
        normalized_category_id = self._optional_identifier(category_id, "分类标识")

        def update(state: dict) -> dict:
            snippet = next(
                (item for item in state.setdefault("snippets", []) if item.get("id") == target), None,
            )
            if snippet is None:
                raise KeyError(target)
            self._require_category(state, normalized_category_id)
            snippet.update({
                "title": normalized_title,
                "category_id": normalized_category_id,
                "content": normalized_content,
                "updated_at": _now(),
            })
            return dict(snippet)

        return self._store.update(update)

    def delete_snippet(self, snippet_id: str) -> dict:
        target = self._identifier(snippet_id, "回复标识")

        def delete(state: dict) -> dict:
            snippets = state.setdefault("snippets", [])
            snippet = next((item for item in snippets if item.get("id") == target), None)
            if snippet is None:
                raise KeyError(target)
            snippets.remove(snippet)
            return dict(snippet)

        return self._store.update(delete)

    @staticmethod
    def _require_category(state: dict, category_id: str | None) -> None:
        if category_id is not None and not any(
            item.get("id") == category_id for item in state.setdefault("categories", [])
        ):
            raise ValueError("未找到该分类。")

    @staticmethod
    def _identifier(value: str, field: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
            raise ValueError(f"{field}不能为空。")
        return value.strip()

    @classmethod
    def _optional_identifier(cls, value: str | None, field: str) -> str | None:
        if value is None or value == "":
            return None
        return cls._identifier(value, field)
