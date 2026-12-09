"""Resolve WeChat rich-menu click events to configured text replies."""

from __future__ import annotations

from typing import Protocol


class ClickLookup(Protocol):
    def find_click(self, event_key: str) -> dict | None: ...


def resolve_click(store: ClickLookup, event_key: str) -> str | None:
    """Return the published text reply for a native WeChat CLICK action.

    URL menu actions are published as native WeChat VIEW actions and therefore
    open in the user's client without generating a callback. Unknown keys and
    non-text actions are left for the caller's normal callback handling.
    """
    key = event_key.strip() if isinstance(event_key, str) else ""
    if not key:
        return None
    action = store.find_click(key)
    if not isinstance(action, dict) or action.get("type") != "text":
        return None
    value = action.get("value")
    if not isinstance(value, str):
        return None
    reply = value.strip()
    return reply or None
