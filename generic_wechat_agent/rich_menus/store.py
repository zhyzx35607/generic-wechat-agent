from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from G4W.core.storage import JsonStore


_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_MAX_REPLY_BYTES = 2048


def _text(value, label: str, limit: int, *, newlines: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    result = value.strip()
    if not result or len(result) > limit:
        raise ValueError(f"{label}长度必须为 1 到 {limit} 个字符。")
    if not newlines and any(ord(char) < 32 for char in result):
        raise ValueError(f"{label}包含不支持的控制字符。")
    return result


def _validate_action(raw_action: object) -> dict:
    if not isinstance(raw_action, dict):
        raise ValueError("菜单项必须配置文字回复或网页链接。")
    action_type = raw_action.get("type")
    value = raw_action.get("value")
    if action_type == "text":
        text = _text(value, "文字回复", 2000, newlines=True)
        if len(text.encode("utf-8")) > _MAX_REPLY_BYTES:
            raise ValueError("文字回复不能超过微信公众号单条文本消息的 2048 字节。")
        return {"type": "text", "value": text}
    if action_type == "url":
        url = _text(value, "网页链接", 1000)
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("网页链接必须是有效的 http:// 或 https:// 地址。")
        return {"type": "url", "value": url}
    raise ValueError("菜单动作类型必须是 text 或 url。")


def validate_rich_menu(menu: dict) -> dict:
    """Validate and normalize the menu shape accepted by the console."""
    if not isinstance(menu, dict):
        raise ValueError("菜单必须是 JSON 对象。")
    buttons = menu.get("buttons")
    if not isinstance(buttons, list) or not 1 <= len(buttons) <= 3:
        raise ValueError("一级菜单必须包含 1 到 3 个菜单项。")

    ids: set[str] = set()

    def validate_button(raw: object, *, child: bool = False) -> dict:
        if not isinstance(raw, dict):
            raise ValueError("每个菜单项必须是 JSON 对象。")
        button_id = str(raw.get("id") or "").strip()
        if not _ID.fullmatch(button_id):
            raise ValueError("菜单项 id 只能包含英文字母、数字、下划线和连字符，长度不超过 32。")
        if button_id in ids:
            raise ValueError("菜单项 id 不能重复。")
        ids.add(button_id)
        name = _text(raw.get("name"), "菜单名称", 60 if child else 16)
        byte_limit = 60 if child else 16
        if len(name.encode("utf-8")) > byte_limit:
            raise ValueError(f"菜单名称不能超过 {byte_limit} 个 UTF-8 字节。")
        children = raw.get("children")
        if children is not None:
            if child:
                raise ValueError("子菜单不能再包含下级菜单。")
            if not isinstance(children, list) or not 1 <= len(children) <= 5:
                raise ValueError("每个一级菜单最多包含 5 个子菜单，且至少有 1 个。")
            return {
                "id": button_id,
                "name": name,
                "children": [validate_button(item, child=True) for item in children],
            }
        return {"id": button_id, "name": name, "action": _validate_action(raw.get("action"))}

    return {"buttons": [validate_button(item) for item in buttons]}


class RichMenuStore:
    """Persist editable and published Official Account menu configurations."""

    def __init__(self, state_dir: Path) -> None:
        self._store = JsonStore(Path(state_dir) / "rich-menus.json", {
            "draft": {"buttons": []}, "published": None, "published_at": None,
            "wechat_synced": False,
        })

    def get_state(self) -> dict:
        state = self._store.read()
        draft = state.get("draft") if isinstance(state, dict) else None
        published = state.get("published") if isinstance(state, dict) else None
        return {
            "draft": validate_rich_menu(draft) if draft and draft.get("buttons") else {"buttons": []},
            "published": validate_rich_menu(published) if published else None,
            "published_at": state.get("published_at") if isinstance(state, dict) else None,
            "wechat_synced": bool(state.get("wechat_synced", False)) if isinstance(state, dict) else False,
        }

    def save_draft(self, menu: dict) -> dict:
        validated = validate_rich_menu(menu)
        def update(state: dict) -> dict:
            state["draft"] = validated
            return validated
        self._store.update(update)
        return validated

    def publish(self, menu: dict | None = None, *, wechat_synced: bool = False) -> dict:
        """Store a menu only after its caller has successfully published it upstream."""
        validated = validate_rich_menu(menu if menu is not None else self.get_state()["draft"])
        def update(state: dict) -> dict:
            state.update({
                "draft": validated,
                "published": validated,
                "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "wechat_synced": bool(wechat_synced),
            })
            return validated
        self._store.update(update)
        return validated

    def find_click(self, event_key: str) -> dict | None:
        """Resolve a stable WeChat click key using the last published snapshot."""
        key = str(event_key or "").strip()
        if not key.startswith("g4w_rich_"):
            return None
        button_id = key.removeprefix("g4w_rich_")
        menu = self.get_state()["published"]
        if not menu:
            return None
        for button in menu["buttons"]:
            choices = button.get("children", [button])
            for choice in choices:
                if choice["id"] == button_id and "action" in choice:
                    return dict(choice["action"])
        return None

    @staticmethod
    def wechat_payload(menu: dict) -> dict:
        """Convert the console model to the Official Account custom-menu API."""
        validated = validate_rich_menu(menu)

        def button_payload(button: dict) -> dict:
            if "children" in button:
                return {
                    "name": button["name"],
                    "sub_button": [button_payload(child) for child in button["children"]],
                }
            action = button["action"]
            if action["type"] == "text":
                return {"type": "click", "name": button["name"], "key": f"g4w_rich_{button['id']}"}
            return {"type": "view", "name": button["name"], "url": action["value"]}

        return {"button": [button_payload(button) for button in validated["buttons"]]}
