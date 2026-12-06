from __future__ import annotations

import hashlib
import re
import secrets
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from G4W.core.storage import JsonStore


def _clean_text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"{label} must contain between 1 and {limit} characters.")
    return result


def _deadline(value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("截止时间必须是 ISO-8601 时间。")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("截止时间必须是有效的 ISO-8601 时间。") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_expired(poll: dict) -> bool:
    return datetime.fromisoformat(poll["deadline"]) <= _now()


def _keyword(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


class ReaderPollStore:
    """持久化单选投票、微信身份票据和公开汇总。"""

    def __init__(self, state_dir: str | Path) -> None:
        self._data = JsonStore(Path(state_dir) / "reader-polls.json", {
            "polls": [], "votes": [], "capabilities": [],
        })
        self._lock = threading.RLock()

    def list_polls(self) -> list[dict]:
        with self._lock:
            polls = self._read()["polls"]
            return [self._present(poll) for poll in sorted(polls, key=lambda item: item["created_at"], reverse=True)]

    def create_poll(self, title: str, keyword: str, options: list[str], deadline: str) -> dict:
        normalized = self._validate(title, keyword, options, deadline)
        with self._lock:
            state = self._read()
            poll = {
                "id": uuid.uuid4().hex,
                **normalized,
                "status": "draft",
                "created_at": _now().isoformat(timespec="seconds"),
            }
            state["polls"].append(poll)
            self._data.write(state)
            return self._present(poll)

    def update_poll(self, poll_id: str, title: str, keyword: str, options: list[str], deadline: str) -> dict:
        normalized = self._validate(title, keyword, options, deadline)
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            if poll["status"] == "closed" or (poll["status"] == "published" and self._poll_votes(state, poll_id)):
                raise ValueError("已有投票或已关闭，不能修改投票内容。")
            poll.update(normalized)
            self._data.write(state)
            return self._present(poll)

    def publish(self, poll_id: str) -> dict:
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            if poll["status"] == "closed":
                raise ValueError("已关闭的投票不能重新发布。")
            if _is_expired(poll):
                raise ValueError("截止时间已过，不能发布投票。")
            keyword = _keyword(poll["keyword"])
            conflict = any(
                other["id"] != poll_id
                and other["status"] == "published"
                and not _is_expired(other)
                and _keyword(other["keyword"]) == keyword
                for other in state["polls"]
            )
            if conflict:
                raise ValueError("已有进行中的投票使用该关键词。")
            poll["status"] = "published"
            self._data.write(state)
            return self._present(poll)

    def close(self, poll_id: str) -> dict:
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            poll["status"] = "closed"
            self._data.write(state)
            return self._present(poll)

    def match_keyword(self, text: str) -> dict | None:
        keyword = _keyword(str(text or ""))
        with self._lock:
            state = self._read()
            for poll in state["polls"]:
                if poll["status"] == "published" and not _is_expired(poll) and _keyword(poll["keyword"]) == keyword:
                    return self._present(poll)
        return None

    def issue_ticket(self, poll_id: str, follower_id: str) -> str:
        follower = _clean_text(str(follower_id or "").strip(), "微信用户标识", 200)
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            if poll["status"] != "published" or _is_expired(poll):
                raise ValueError("投票已截止或关闭。")
            token = secrets.token_urlsafe(32)
            state["capabilities"].append({
                "token_hash": hashlib.sha256(token.encode("ascii")).hexdigest(),
                "poll_id": poll_id,
                "follower_id": follower,
            })
            self._data.write(state)
            return token

    def public_view(self, poll_id: str, ticket: str = "") -> dict:
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            if poll["status"] == "draft":
                raise KeyError(f"投票不存在：{poll_id}")
            follower = self._ticket_follower(state, poll_id, ticket) if ticket else ""
            own_vote = next((
                vote for vote in state["votes"]
                if follower and vote["poll_id"] == poll_id and vote["follower_id"] == follower
            ), None)
            return self._public_result(state, poll, own_vote)

    def vote(self, poll_id: str, ticket: str, option_id: str) -> dict:
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            follower = self._ticket_follower(state, poll_id, ticket)
            if poll["status"] != "published" or _is_expired(poll):
                raise ValueError("投票已截止，无法提交或修改选择。")
            if not any(option["id"] == option_id for option in poll["options"]):
                raise ValueError("请选择有效选项。")
            existing = next((
                vote for vote in state["votes"]
                if vote["poll_id"] == poll_id and vote["follower_id"] == follower
            ), None)
            if existing:
                existing["option_id"] = option_id
                existing["updated_at"] = _now().isoformat(timespec="seconds")
            else:
                state["votes"].append({
                    "poll_id": poll_id,
                    "follower_id": follower,
                    "option_id": option_id,
                    "updated_at": _now().isoformat(timespec="seconds"),
                })
            self._data.write(state)
            return self._public_result(state, poll, existing or state["votes"][-1])

    def results(self, poll_id: str) -> dict:
        with self._lock:
            state = self._read()
            poll = self._find(state, poll_id)
            if poll["status"] == "draft":
                raise KeyError(f"投票不存在：{poll_id}")
            return self._public_result(state, poll)

    def export_csv_rows(self, poll_id: str) -> tuple[dict, list[dict]]:
        result = self.results(poll_id)
        return result["poll"], result["options"]

    def _read(self) -> dict:
        state = self._data.read()
        state.setdefault("polls", [])
        state.setdefault("votes", [])
        state.setdefault("capabilities", [])
        return state

    @staticmethod
    def _find(state: dict, poll_id: str) -> dict:
        poll = next((item for item in state["polls"] if item.get("id") == poll_id), None)
        if poll is None:
            raise KeyError(f"未知投票：{poll_id}")
        return poll

    @staticmethod
    def _poll_votes(state: dict, poll_id: str) -> list[dict]:
        return [vote for vote in state["votes"] if vote.get("poll_id") == poll_id]

    @staticmethod
    def _validate(title: str, keyword: str, options: list[str], deadline: str) -> dict:
        clean_title = _clean_text(title, "投票标题", 200)
        clean_keyword = _clean_text(keyword, "关键词", 80)
        if not re.fullmatch(r"[^\s]+(?:\s+[^\s]+)*", clean_keyword):
            raise ValueError("关键词格式无效。")
        if not isinstance(options, list) or not 2 <= len(options) <= 10:
            raise ValueError("投票需要 2 到 10 个选项。")
        clean_options = [_clean_text(item, "选项", 100) for item in options]
        if len({_keyword(item) for item in clean_options}) != len(clean_options):
            raise ValueError("选项内容不能重复。")
        return {
            "title": clean_title,
            "keyword": clean_keyword,
            "options": [{"id": uuid.uuid4().hex, "text": text} for text in clean_options],
            "deadline": _deadline(deadline),
        }

    @staticmethod
    def _ticket_follower(state: dict, poll_id: str, ticket: str) -> str:
        if not isinstance(ticket, str) or len(ticket) > 128:
            raise ValueError("投票链接无效，请从微信关键词回复重新打开。")
        token_hash = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
        capability = next((
            item for item in state["capabilities"]
            if item.get("poll_id") == poll_id and secrets.compare_digest(item.get("token_hash", ""), token_hash)
        ), None)
        if capability is None:
            raise ValueError("投票链接无效，请从微信关键词回复重新打开。")
        return capability["follower_id"]

    def _present(self, poll: dict) -> dict:
        status = poll["status"]
        if status == "published" and _is_expired(poll):
            status = "expired"
        return {
            "id": poll["id"],
            "title": poll["title"],
            "keyword": poll["keyword"],
            "options": [dict(option) for option in poll["options"]],
            "deadline": poll["deadline"],
            "status": status,
            "created_at": poll["created_at"],
        }

    def _public_result(self, state: dict, poll: dict, own_vote: dict | None = None) -> dict:
        votes = self._poll_votes(state, poll["id"])
        presentation = self._present(poll)
        return {
            "poll": presentation,
            "options": [
                {
                    **dict(option),
                    "votes": sum(vote["option_id"] == option["id"] for vote in votes),
                }
                for option in poll["options"]
            ],
            "total": len(votes),
            "my_option_id": own_vote.get("option_id") if own_vote else None,
        }
