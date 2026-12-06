"""Small file-backed keyword FAQ used by the WeChat XML callback."""
from __future__ import annotations

import re
from pathlib import Path

from ..core.storage import JsonStore


def faq_store(state_dir: Path) -> JsonStore:
    return JsonStore(Path(state_dir) / "keyword-faq.json", {"groups": []})


def normalize_faq(value: dict | None) -> dict:
    groups = []
    for group in (value or {}).get("groups", []):
        if not isinstance(group, dict):
            continue
        name = str(group.get("name") or "").strip()
        answer = str(group.get("answer") or "").strip()
        lead_form_id = str(group.get("lead_form_id") or "").strip()
        keywords = group.get("keywords")
        if not name or (not answer and not lead_form_id) or not isinstance(keywords, list):
            continue
        keywords = [str(keyword).strip() for keyword in keywords if str(keyword).strip()]
        if keywords:
            group = {"name": name, "keywords": keywords, "answer": answer}
            if lead_form_id:
                group["lead_form_id"] = lead_form_id
            groups.append(group)
    return {"groups": groups}


def help_reply(faq: dict) -> str:
    topics = [
        f"{group['name']}（{'、'.join(group['keywords'])}）"
        for group in faq["groups"]
    ]
    if not topics:
        return "目前还没有可咨询的常见问题。发送「评价」可为本次体验打分。"
    return "可咨询的主题：" + "、".join(topics) + "。发送对应关键词查看详情，或发送「评价」为本次体验打分。"


def reply_for(faq: dict, text: str) -> tuple[str | None, str | None]:
    """Return a configured reply and group name, or a help reply, if matched."""
    normalized_text = re.sub(r"\s+", "", text).casefold()
    if normalized_text in {"/help", "help", "faq", "菜单"} or "帮助" in normalized_text:
        return help_reply(faq), None

    for group in faq["groups"]:
        for keyword in group["keywords"]:
            if re.sub(r"\s+", "", keyword).casefold() in normalized_text:
                return group["answer"], group["name"]
    return None, None
