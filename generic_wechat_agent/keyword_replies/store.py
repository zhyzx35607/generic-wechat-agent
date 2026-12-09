from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


_MATCH_MODES = {"contains", "exact"}


def _normalize(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 and char not in "\n\t" for char in result):
        raise ValueError(f"{label}长度必须为 1 到 {limit} 个字符。")
    return result


class KeywordReplyStore:
    """将微信关键词回复规则保存在应用状态目录中。"""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "keyword-replies.json", {"rules": []})

    def list_rules(self) -> list[dict]:
        return [dict(rule) for rule in self._read_rules()]

    def create_rule(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("规则必须是 JSON 对象。")
        rule = self._normalize_rule(payload)
        now = _now()
        rule.update({"id": uuid.uuid4().hex, "created_at": now, "updated_at": now})

        def add(state: dict) -> dict:
            rules = state.setdefault("rules", [])
            rules.append(rule)
            return dict(rule)

        return self._store.update(add)

    def update_rule(self, rule_id: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("规则必须是 JSON 对象。")

        def update(state: dict) -> dict:
            for rule in state.setdefault("rules", []):
                if rule.get("id") != rule_id:
                    continue
                fields = {key: rule.get(key) for key in ("name", "keywords", "match_mode", "reply", "enabled")}
                fields.update(payload)
                normalized = self._normalize_rule(fields)
                rule.update(normalized)
                rule["updated_at"] = _now()
                return dict(rule)
            raise KeyError(rule_id)

        return self._store.update(update)

    def set_enabled(self, rule_id: str, enabled: bool) -> dict:
        if not isinstance(enabled, bool):
            raise ValueError("启用状态必须是布尔值。")
        return self.update_rule(rule_id, {"enabled": enabled})

    def delete_rule(self, rule_id: str) -> None:
        def remove(state: dict) -> None:
            rules = state.setdefault("rules", [])
            for index, rule in enumerate(rules):
                if rule.get("id") == rule_id:
                    del rules[index]
                    return
            raise KeyError(rule_id)

        self._store.update(remove)

    def match(self, text: str) -> dict | None:
        return self._match_rules(text, self._read_rules())

    def preview(
        self,
        text: str,
        draft: dict | None = None,
        replacing_rule_id: str | None = None,
    ) -> dict:
        rules = self._read_rules()
        draft_id = None
        if draft is not None:
            draft_rule = self._normalize_rule(draft)
            draft_id = replacing_rule_id or f"draft-{uuid.uuid4().hex}"
            draft_rule["id"] = draft_id
            if replacing_rule_id:
                for index, rule in enumerate(rules):
                    if rule.get("id") == replacing_rule_id:
                        rules[index] = draft_rule
                        break
                else:
                    raise KeyError(replacing_rule_id)
            else:
                rules.append(draft_rule)

        rule = self._match_rules(text, rules)
        return {
            "matched": rule is not None,
            "rule": rule,
            "reply": rule["reply"] if rule else None,
            "match_mode": rule["match_mode"] if rule else None,
            "draft": rule is not None and rule.get("id") == draft_id,
        }

    @staticmethod
    def _match_rules(text: str, rules: list[dict]) -> dict | None:
        if not isinstance(text, str):
            return None
        message = _normalize(text)
        if not message:
            return None
        for rule in rules:
            if not rule.get("enabled", True):
                continue
            keywords = [_normalize(keyword) for keyword in rule.get("keywords", [])]
            if rule.get("match_mode") == "exact":
                matched = message in keywords
            else:
                matched = any(keyword in message for keyword in keywords)
            if matched:
                return dict(rule)
        return None

    def _read_rules(self) -> list[dict]:
        state = self._store.read()
        rules = state.get("rules", []) if isinstance(state, dict) else []
        return [rule for rule in rules if isinstance(rule, dict)] if isinstance(rules, list) else []

    @staticmethod
    def _normalize_rule(payload: dict) -> dict:
        name = _text(payload.get("name"), "规则名称", 80)
        reply = _text(payload.get("reply"), "回复内容", 4000)
        raw_keywords = payload.get("keywords")
        if not isinstance(raw_keywords, list) or not raw_keywords or len(raw_keywords) > 24:
            raise ValueError("关键词数量必须为 1 到 24 个。")
        keywords: list[str] = []
        normalized_keywords: set[str] = set()
        for value in raw_keywords:
            keyword = _text(value, "关键词", 100)
            normalized = _normalize(keyword)
            if normalized not in normalized_keywords:
                keywords.append(keyword)
                normalized_keywords.add(normalized)
        if not keywords:
            raise ValueError("至少需要一个有效关键词。")
        match_mode = payload.get("match_mode", "contains")
        if match_mode not in _MATCH_MODES:
            raise ValueError("匹配方式必须是 contains 或 exact。")
        enabled = payload.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("启用状态必须是布尔值。")
        return {
            "name": name,
            "keywords": keywords,
            "match_mode": match_mode,
            "reply": reply,
            "enabled": enabled,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
