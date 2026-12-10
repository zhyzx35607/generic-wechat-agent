from __future__ import annotations

from generic_wechat_agent.reply_snippets import ReplySnippetStore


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
