"""Persistent custom role descriptions scoped to WeChat conversations."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from ..core.storage import JsonStore


MAX_DESCRIPTION_CHARS = 4000
_STORE_LOCK = threading.RLock()


def _identifier(value: Any) -> str:
    return "" if value is None else str(value).strip()


class ChatPersonaStore:
    """Store role descriptions by account and either group or DM sender."""

    def __init__(self, path: str | Path) -> None:
        self.store = JsonStore(Path(path), {"version": 1, "personas": []})

    @staticmethod
    def _matches(persona: Any, account_key: str, scope_type: str, scope_id: str) -> bool:
        return (
            isinstance(persona, dict)
            and _identifier(persona.get("accountId")) == account_key
            and _identifier(persona.get("scopeType")) == scope_type
            and _identifier(persona.get("scopeId")) == scope_id
        )

    def _personas(self) -> list[Any]:
        state = self.store.read()
        if not isinstance(state, dict):
            return []
        personas = state.get("personas")
        return personas if isinstance(personas, list) else []

    @staticmethod
    def _scope(account_id: Any, sender_id: Any, group_id: Any = "") -> tuple[str, str, str] | None:
        account_key = _identifier(account_id)
        sender_key = _identifier(sender_id)
        group_key = _identifier(group_id)
        if not account_key or (not group_key and not sender_key):
            return None
        return account_key, "group" if group_key else "dm", group_key or sender_key

    def get(self, account_id: str, sender_id: str, group_id: str = "") -> str | None:
        scope = self._scope(account_id, sender_id, group_id)
        if scope is None:
            return None
        account_key, scope_type, scope_id = scope
        with _STORE_LOCK:
            for persona in reversed(self._personas()):
                if self._matches(persona, account_key, scope_type, scope_id):
                    description = persona.get("description")
                    if isinstance(description, str) and description.strip():
                        return description.strip()[:MAX_DESCRIPTION_CHARS]
                    return None
        return None

    def set(self, account_id: str, sender_id: str, description: str, group_id: str = "") -> str:
        scope = self._scope(account_id, sender_id, group_id)
        if scope is None:
            raise ValueError("缺少账号或会话标识。")
        description_text = description.strip() if isinstance(description, str) else ""
        if not description_text:
            raise ValueError("角色描述不能为空。")
        if len(description_text) > MAX_DESCRIPTION_CHARS:
            raise ValueError(f"角色描述不能超过 {MAX_DESCRIPTION_CHARS} 个字符。")
        account_key, scope_type, scope_id = scope

        with _STORE_LOCK:
            state = self.store.read()
            if not isinstance(state, dict):
                state = {}
            personas = state.get("personas")
            if not isinstance(personas, list):
                personas = []
            state["version"] = 1
            state["personas"] = [
                persona for persona in personas
                if not self._matches(persona, account_key, scope_type, scope_id)
            ]
            state["personas"].append({
                "accountId": account_key,
                "scopeType": scope_type,
                "scopeId": scope_id,
                "description": description_text,
            })
            self.store.write(state)
        return description_text

    def reset(self, account_id: str, sender_id: str, group_id: str = "") -> bool:
        scope = self._scope(account_id, sender_id, group_id)
        if scope is None:
            return False
        account_key, scope_type, scope_id = scope

        with _STORE_LOCK:
            state = self.store.read()
            if not isinstance(state, dict) or not isinstance(state.get("personas"), list):
                return False
            personas = state["personas"]
            retained = [
                persona for persona in personas
                if not self._matches(persona, account_key, scope_type, scope_id)
            ]
            if len(retained) == len(personas):
                return False
            state["personas"] = retained
            self.store.write(state)
            return True
