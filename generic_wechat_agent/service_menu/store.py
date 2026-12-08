from __future__ import annotations

import re
import threading
from pathlib import Path

from G4W.core.storage import JsonStore


_NUMBER = re.compile(r"^[1-9][0-9]?$", re.ASCII)
_MAX_DEPTH = 5
_MAX_NODES = 40


def _text(value, label: str, limit: int, *, allow_newlines: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    result = value.strip()
    if not result or len(result) > limit:
        raise ValueError(f"{label} must contain between 1 and {limit} characters.")
    if not allow_newlines and any(ord(char) < 32 for char in result):
        raise ValueError(f"{label} contains unsupported control characters.")
    return result


def validate_menu(menu: dict) -> dict:
    """Validate and normalize the small tree published by the owner console."""
    if not isinstance(menu, dict):
        raise ValueError("Menu must be a JSON object.")
    title = _text(menu.get("title"), "title", 100)
    welcome = _text(menu.get("welcome"), "welcome", 500, allow_newlines=True)
    keywords = menu.get("entry_keywords")
    if not isinstance(keywords, list) or not 1 <= len(keywords) <= 20:
        raise ValueError("entry_keywords must contain between 1 and 20 keywords.")
    entry_keywords = [_text(word, "entry keyword", 80) for word in keywords]
    if len({word.casefold() for word in entry_keywords}) != len(entry_keywords):
        raise ValueError("entry_keywords must be unique.")

    count = 0

    def validate_nodes(raw_nodes, depth: int) -> list[dict]:
        nonlocal count
        if depth > _MAX_DEPTH:
            raise ValueError(f"Menu branches can be at most {_MAX_DEPTH} levels deep.")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise ValueError("Every menu level must contain at least one choice.")
        nodes = []
        numbers = set()
        for raw_node in raw_nodes:
            if not isinstance(raw_node, dict):
                raise ValueError("Each menu choice must be a JSON object.")
            count += 1
            if count > _MAX_NODES:
                raise ValueError(f"A menu can contain at most {_MAX_NODES} choices.")
            number = _text(str(raw_node.get("number", "")), "choice number", 2)
            if not _NUMBER.fullmatch(number):
                raise ValueError("Choice numbers must be 1 to 2 decimal digits.")
            if number in numbers:
                raise ValueError("Choice numbers must be unique within each menu level.")
            numbers.add(number)
            label = _text(raw_node.get("label"), "choice label", 100)
            children = raw_node.get("children")
            if children is not None:
                nodes.append({"number": number, "label": label, "children": validate_nodes(children, depth + 1)})
            else:
                lead_form_id = str(raw_node.get("lead_form_id") or "").strip()
                answer = str(raw_node.get("answer") or "").strip()
                if lead_form_id:
                    if len(lead_form_id) > 80:
                        raise ValueError("lead_form_id must be at most 80 characters.")
                    node = {"number": number, "label": label, "lead_form_id": lead_form_id}
                    if answer:
                        node["answer"] = _text(answer, "answer", 2000, allow_newlines=True)
                    nodes.append(node)
                else:
                    nodes.append({"number": number, "label": label, "answer": _text(
                        answer, "answer", 2000, allow_newlines=True,
                    )})
        return nodes

    return {
        "title": title,
        "entry_keywords": entry_keywords,
        "welcome": welcome,
        "nodes": validate_nodes(menu.get("nodes"), 1),
    }


class ServiceMenuStore:
    """Persistent published menu and independent navigation for each follower."""

    def __init__(self, state_dir: Path) -> None:
        root = Path(state_dir)
        self._menu_store = JsonStore(root / "service-menu.json", {"menu": None})
        self._navigation_store = JsonStore(root / "service-menu-navigation.json", {})
        self._lock = threading.RLock()

    def get_menu(self) -> dict | None:
        menu = self._menu_store.read().get("menu")
        return validate_menu(menu) if menu else None

    def handles_message(self, follower_id: str, text: str) -> bool:
        follower = str(follower_id or "").strip()
        message = str(text or "").strip().casefold()
        if not follower or not message:
            return False
        menu = self.get_menu()
        is_entry = bool(menu) and any(message == item.casefold() for item in menu["entry_keywords"])
        return is_entry or follower in self._navigation_store.read()

    def clear_navigation(self, follower_id: str) -> None:
        follower = str(follower_id or "").strip()
        if not follower:
            return
        with self._lock:
            state = self._navigation_store.read()
            if follower in state:
                state.pop(follower)
                self._navigation_store.write(state)

    def publish(self, menu: dict) -> dict:
        validated = validate_menu(menu)
        with self._lock:
            self._menu_store.write({"menu": validated})
        return validated

    def respond(self, follower_id: str, text: str) -> str | None:
        reply, _form_id, _source_menu = self.respond_with_action(follower_id, text)
        return reply

    def respond_with_action(self, follower_id: str, text: str) -> tuple[str | None, str | None, str | None]:
        """Return a menu reply or a selected lead form action and its menu path."""
        follower = str(follower_id or "").strip()
        message = str(text or "").strip()
        if not follower or not message:
            return None, None, None
        with self._lock:
            menu = self.get_menu()
            if menu is None:
                return None, None, None
            state = self._navigation_store.read()
            navigation = state.get(follower)
            normalized = message.casefold()
            if any(normalized == word.casefold() for word in menu["entry_keywords"]):
                navigation = {"path": []}
                state[follower] = navigation
                self._navigation_store.write(state)
                return self._render(menu, [], welcome=True), None, None
            if navigation is None:
                return None, None, None

            path = list(navigation.get("path") or [])
            if normalized in {"0", "exit", "退出"}:
                state.pop(follower, None)
                self._navigation_store.write(state)
                keywords = "、".join(menu["entry_keywords"])
                return f"已退出帮助菜单。需要帮助时，发送「{keywords}」重新打开。", None, None
            if normalized in {"home", "首页"}:
                path = []
                state[follower] = {"path": path}
                self._navigation_store.write(state)
                return self._render(menu, path, welcome=True), None, None
            if normalized in {"back", "返回"}:
                path = path[:-1]
                state[follower] = {"path": path}
                self._navigation_store.write(state)
                return self._render(menu, path), None, None

            nodes = self._nodes_at(menu, path)
            selected = next((node for node in nodes if node["number"] == message), None)
            if selected is None:
                return self._render(menu, path), None, None
            if "children" in selected:
                path.append(selected["number"])
                state[follower] = {"path": path}
                self._navigation_store.write(state)
                return self._render(menu, path), None, None
            if selected.get("lead_form_id"):
                source_parts = [menu["title"]]
                choices = menu["nodes"]
                for number in path:
                    parent = next(node for node in choices if node["number"] == number)
                    source_parts.append(parent["label"])
                    choices = parent["children"]
                source_parts.append(selected["label"])
                state.pop(follower, None)
                self._navigation_store.write(state)
                return None, selected["lead_form_id"], " / ".join(source_parts)
            return self._render_answer(selected["answer"], menu, path), None, None

    @staticmethod
    def _nodes_at(menu: dict, path: list[str]) -> list[dict]:
        nodes = menu["nodes"]
        for number in path:
            selected = next((node for node in nodes if node["number"] == number), None)
            if selected is None or "children" not in selected:
                return menu["nodes"]
            nodes = selected["children"]
        return nodes

    @classmethod
    def _render(cls, menu: dict, path: list[str], *, welcome: bool = False) -> str:
        nodes = cls._nodes_at(menu, path)
        title = menu["title"]
        if path:
            labels = []
            choices = menu["nodes"]
            for number in path:
                selected = next(node for node in choices if node["number"] == number)
                labels.append(selected["label"])
                choices = selected["children"]
            title += " · " + " · ".join(labels)
        lines = ([menu["welcome"], ""] if welcome else []) + [title]
        lines.extend(f"{node['number']}. {node['label']}" for node in nodes)
        lines.extend([
            "",
            "回复数字选择，发送 back 返回上一级，home 回到首页，0 退出帮助。",
            "发送「评价」可为本次体验留下评分。",
        ])
        return "\n".join(lines)

    @classmethod
    def _render_answer(cls, answer: str, menu: dict, path: list[str]) -> str:
        return f"{answer}\n\n{cls._render(menu, path)}"
