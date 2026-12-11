from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from generic_wechat_agent.reply_snippets import ReplySnippetStore


_PLACEHOLDER = re.compile(
    r"\{\{\s*([A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff -]{0,39}?)\s*\}\}"
)


class QuickReplyStore(ReplySnippetStore):
    """在现有常用回复数据上提供分类搜索和持久排序。"""

    def list_items(
        self, query: str = "", category_id: str | None = None,
    ) -> dict:
        state = self._store.read()
        categories = [dict(item) for item in state.get("categories", [])]
        category_names = {item.get("id"): item.get("name", "") for item in categories}
        snippets = self._ordered(state.get("snippets", []))
        search_term = query.strip().casefold() if isinstance(query, str) else ""
        if category_id:
            snippets = [item for item in snippets if item.get("category_id") == category_id]
        if search_term:
            snippets = [
                item for item in snippets
                if search_term in "\n".join((
                    str(item.get("title", "")),
                    str(item.get("content", "")),
                    str(category_names.get(item.get("category_id"), "")),
                )).casefold()
            ]
        return {"categories": categories, "snippets": snippets}

    @staticmethod
    def extract_placeholders(content: str) -> list[str]:
        """按首次出现顺序提取 {{称呼}} 形式的变量名。"""
        if not isinstance(content, str):
            raise ValueError("回复内容必须是文本。")
        return list(dict.fromkeys(match.group(1).strip() for match in _PLACEHOLDER.finditer(content)))

    @classmethod
    def fill_placeholders(cls, content: str, values: Mapping[str, str]) -> dict[str, Any]:
        """生成可预览草稿；缺少或为空的变量保留原占位符并返回提示。"""
        if not isinstance(content, str):
            raise ValueError("回复内容必须是文本。")
        if not isinstance(values, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in values.items()
        ):
            raise ValueError("变量填写内容必须是文本。")

        names = cls.extract_placeholders(content)
        missing = [name for name in names if not values.get(name, "").strip()]
        rendered = _PLACEHOLDER.sub(
            lambda match: values.get(match.group(1).strip(), "").strip()
            or match.group(0),
            content,
        )
        return {
            "content": rendered,
            "placeholders": names,
            "missing": missing,
            "ready": not missing,
        }

    def create_snippet(self, title: str, category_id: str | None, content: str) -> dict:
        snippet = super().create_snippet(title, category_id, content)

        def add_order(state: dict) -> dict:
            snippets = state.setdefault("snippets", [])
            for index, ordered in enumerate(self._ordered(snippets)):
                item = next((row for row in snippets if row.get("id") == ordered.get("id")), None)
                if item is not None:
                    item["sort_order"] = index
            created = next((item for item in snippets if item.get("id") == snippet["id"]), None)
            return dict(created) if created is not None else snippet

        return self._store.update(add_order)

    def reorder_snippets(self, snippet_ids: list[str]) -> list[dict]:
        if not isinstance(snippet_ids, list):
            raise ValueError("排序内容必须是回复标识列表。")
        ordered_ids = [self._identifier(value, "回复标识") for value in snippet_ids]
        if len(ordered_ids) != len(set(ordered_ids)):
            raise ValueError("排序列表中不能重复出现同一条回复。")

        def reorder(state: dict) -> list[dict]:
            snippets = state.setdefault("snippets", [])
            existing_ids = {item.get("id") for item in snippets}
            if set(ordered_ids) != existing_ids:
                raise ValueError("排序列表必须包含全部常用回复。")
            by_id = {item["id"]: item for item in snippets}
            for index, snippet_id in enumerate(ordered_ids):
                by_id[snippet_id]["sort_order"] = index
            return [dict(by_id[snippet_id]) for snippet_id in ordered_ids]

        return self._store.update(reorder)

    @staticmethod
    def _ordered(snippets: list) -> list[dict]:
        if not isinstance(snippets, list):
            return []
        items = [dict(item) for item in snippets if isinstance(item, dict)]
        indexed = list(enumerate(items))
        indexed.sort(
            key=lambda pair: (
                pair[1].get("sort_order")
                if isinstance(pair[1].get("sort_order"), int)
                and not isinstance(pair[1].get("sort_order"), bool)
                else pair[0],
                pair[0],
            )
        )
        return [item for _, item in indexed]
