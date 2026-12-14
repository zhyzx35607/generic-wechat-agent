"""Persistent per-group settings for deciding when the bot should respond."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from ..core.storage import JsonStore


DEFAULT_ENTRY: dict[str, Any] = {
    "enabled": True,
    "trigger_mode": "mention",
    "wake_words": [],
    "bot_alias": "",
}
DEFAULT_CONFIG: dict[str, Any] = {"version": 1, "groups": {}}
TRIGGER_MODES = {"mention", "reply", "keyword", "always", "disabled"}

_FIELD_ALIASES = {
    "enabled": ("enabled",),
    "trigger_mode": ("trigger_mode", "triggerMode"),
    "wake_words": ("wake_words", "wakeWords"),
    "bot_alias": ("bot_alias", "botAlias"),
}
_GROUP_ID_ALIASES = ("group_id", "groupId", "chat_id", "chatId", "group", "id")
_GROUPS_ALIASES = ("groups", "group_configs", "groupConfigs", "bindings")


def normalize_entry(value: Any, group_id: str = "") -> dict[str, Any]:
    """Return a canonical group entry, retaining fields unknown to this module."""
    source = value if isinstance(value, dict) else {}
    result = {
        key: copy.deepcopy(item)
        for key, item in source.items()
        if key not in {alias for aliases in _FIELD_ALIASES.values() for alias in aliases}
        and key not in _GROUP_ID_ALIASES
    }

    enabled_value = _first(source, _FIELD_ALIASES["enabled"], DEFAULT_ENTRY["enabled"])
    result["enabled"] = _normalize_bool(enabled_value, DEFAULT_ENTRY["enabled"])

    mode_value = _first(source, _FIELD_ALIASES["trigger_mode"], DEFAULT_ENTRY["trigger_mode"])
    mode = str(mode_value or DEFAULT_ENTRY["trigger_mode"]).strip().casefold()
    result["trigger_mode"] = mode if mode in TRIGGER_MODES else DEFAULT_ENTRY["trigger_mode"]

    words_value = _first(source, _FIELD_ALIASES["wake_words"], DEFAULT_ENTRY["wake_words"])
    result["wake_words"] = _normalize_words(words_value)

    alias_value = _first(source, _FIELD_ALIASES["bot_alias"], DEFAULT_ENTRY["bot_alias"])
    result["bot_alias"] = str(alias_value or "").strip()
    return result


def normalize_config(value: Any) -> dict[str, Any]:
    """Normalize current and legacy group-trigger JSON shapes."""
    if isinstance(value, list):
        raw_groups = value
        result: dict[str, Any] = {}
    elif isinstance(value, dict):
        result = {
            key: copy.deepcopy(item)
            for key, item in value.items()
            if key not in _GROUPS_ALIASES and key != "version"
        }
        raw_groups = _first(value, _GROUPS_ALIASES, None)
        if raw_groups is None and _looks_like_group_map(value):
            raw_groups = value
            result = {}
    else:
        result = {}
        raw_groups = {}

    groups: dict[str, dict[str, Any]] = {}
    if isinstance(raw_groups, dict):
        items = raw_groups.items()
    elif isinstance(raw_groups, list):
        items = (
            (_entry_group_id(entry), entry)
            for entry in raw_groups
            if isinstance(entry, dict)
        )
    else:
        items = ()

    for raw_group_id, raw_entry in items:
        group_id = _clean_group_id(raw_group_id or _entry_group_id(raw_entry))
        if not group_id or not isinstance(raw_entry, dict):
            continue
        groups[group_id] = normalize_entry(raw_entry)

    result["version"] = 1
    result["groups"] = groups
    return result


class GroupTriggerStore:
    """Store per-group trigger settings in the runtime state directory."""

    def __init__(self, state_dir_or_path: str | Path) -> None:
        path = Path(state_dir_or_path)
        if path.suffix.casefold() != ".json":
            path = path / "group-trigger-config.json"
        self.path = path
        self.store = JsonStore(path, DEFAULT_CONFIG)

    def read(self) -> dict[str, Any]:
        return normalize_config(self.store.read())

    def write(self, value: Any) -> dict[str, Any]:
        normalized = normalize_config(value)
        self.store.write(normalized)
        return copy.deepcopy(normalized)

    def get_config(self) -> dict[str, Any]:
        """Compatibility alias used by service/configuration callers."""
        return self.read()

    def save_config(self, value: Any) -> dict[str, Any]:
        """Compatibility alias for :meth:`write`."""
        return self.write(value)

    def get(self, group_id: str) -> dict[str, Any]:
        return self.get_for_group(group_id)

    def get_for_group(self, group_id: str) -> dict[str, Any]:
        key = _clean_group_id(group_id)
        if not key:
            return normalize_entry(DEFAULT_ENTRY)
        return normalize_entry(self.read()["groups"].get(key, DEFAULT_ENTRY))

    def upsert(self, group_id: str, value: dict[str, Any]) -> dict[str, Any]:
        key = _required_group_id(group_id)
        if not isinstance(value, dict):
            raise ValueError("Group trigger configuration must be an object.")
        entry = normalize_entry(value)

        def save(config: dict[str, Any]) -> dict[str, Any]:
            config["groups"][key] = copy.deepcopy(entry)
            return copy.deepcopy(entry)

        return self._update_config(save)

    def update(self, group_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        key = _required_group_id(group_id)
        if not isinstance(patch, dict):
            raise ValueError("Group trigger configuration patch must be an object.")

        normalized_patch = {
            name: copy.deepcopy(value)
            for name, value in patch.items()
            if not any(name in aliases for aliases in _FIELD_ALIASES.values())
        }
        for name, aliases in _FIELD_ALIASES.items():
            for alias in aliases:
                if alias in patch:
                    normalized_patch[name] = copy.deepcopy(patch[alias])
                    break

        def apply(config: dict[str, Any]) -> dict[str, Any]:
            current = config["groups"].get(key, normalize_entry(DEFAULT_ENTRY))
            merged = copy.deepcopy(current)
            merged.update(copy.deepcopy(normalized_patch))
            entry = normalize_entry(merged)
            config["groups"][key] = entry
            return copy.deepcopy(entry)

        return self._update_config(apply)

    def remove(self, group_id: str) -> bool:
        key = _clean_group_id(group_id)
        if not key:
            return False

        def delete(config: dict[str, Any]) -> bool:
            removed = config["groups"].pop(key, None) is not None
            return removed

        return bool(self._update_config(delete))

    def delete(self, group_id: str) -> bool:
        return self.remove(group_id)

    def all(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self.read()["groups"])

    def list(self) -> list[dict[str, Any]]:
        return [
            {"group_id": group_id, **copy.deepcopy(entry)}
            for group_id, entry in self.read()["groups"].items()
        ]

    def is_enabled(self, group_id: str) -> bool:
        return bool(self.get_for_group(group_id)["enabled"])

    def _update_config(self, mutator):
        """Normalize legacy state before an atomic read/modify/write operation."""
        with self.store.lock:
            config = normalize_config(self.store.read())
            result = mutator(config)
            self.store.write(config)
            return result


def _first(source: dict[str, Any], keys: tuple[str, ...], default: Any) -> Any:
    for key in keys:
        if key in source:
            return source[key]
    return default


def _normalize_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "yes", "on", "1"}:
            return True
        if normalized in {"false", "no", "off", "0"}:
            return False
    return default


def _normalize_words(value: Any) -> list[str]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        return []
    words: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            continue
        word = item.strip()
        normalized = word.casefold()
        if word and normalized not in seen:
            words.append(word)
            seen.add(normalized)
    return words


def _entry_group_id(entry: Any) -> str:
    if not isinstance(entry, dict):
        return ""
    value = _first(entry, _GROUP_ID_ALIASES, "")
    return _clean_group_id(value)


def _looks_like_group_map(value: dict[str, Any]) -> bool:
    """Recognize the pre-versioned ``{group_id: entry}`` shape."""
    if not value:
        return False
    return all(isinstance(item, dict) for item in value.values())


def _clean_group_id(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _required_group_id(value: Any) -> str:
    group_id = _clean_group_id(value)
    if not group_id:
        raise ValueError("A non-empty group ID is required.")
    return group_id
