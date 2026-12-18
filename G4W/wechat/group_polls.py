"""Persistent poll storage scoped to a WeChat account and group."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.storage import JsonStore


def _identifier(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _public_poll(poll: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in poll.items() if key != "votes"}


class GroupPollStore:
    """Store group polls and immutable, one-per-sender votes in JSON."""

    def __init__(self, path: str | Path) -> None:
        self.store = JsonStore(Path(path), {"polls": []})

    def create(
        self,
        account_id: str,
        group_id: str,
        creator_id: str,
        question: str,
        options: list[str],
    ) -> dict[str, Any]:
        account_key = _identifier(account_id)
        group_key = _identifier(group_id)
        creator_key = _identifier(creator_id)
        question_text = question.strip() if isinstance(question, str) else ""
        if not account_key or not group_key or not creator_key:
            raise ValueError("缺少账号、群聊或发起人标识。")
        if not question_text:
            raise ValueError("投票问题不能为空。")
        if isinstance(options, (str, bytes)) or not isinstance(options, (list, tuple)):
            raise ValueError("投票选项必须使用字符串列表。")
        option_texts = [option.strip() if isinstance(option, str) else "" for option in options]
        if len(option_texts) < 2 or any(not option for option in option_texts):
            raise ValueError("投票至少需要两个非空选项。")
        if len({option.casefold() for option in option_texts}) != len(option_texts):
            raise ValueError("投票选项不能重复。")

        def add(state: dict[str, Any]) -> dict[str, Any]:
            polls = state.setdefault("polls", [])
            poll_id = max(
                (
                    int(existing.get("id", 0))
                    for existing in polls
                    if existing.get("accountId") == account_key
                    and existing.get("groupId") == group_key
                    and str(existing.get("id", "")).isdigit()
                ),
                default=0,
            ) + 1
            poll = {
                "id": poll_id,
                "accountId": account_key,
                "groupId": group_key,
                "creatorId": creator_key,
                "question": question_text,
                "options": option_texts,
                "votes": {},
            }
            polls.append(poll)
            return _public_poll(poll)

        return self.store.update(add)

    def get(self, account_id: str, group_id: str, poll_id: Any) -> dict[str, Any] | None:
        account_key = _identifier(account_id)
        group_key = _identifier(group_id)
        target_id = _identifier(poll_id)
        for poll in self.store.read().get("polls", []):
            if (
                poll.get("accountId") == account_key
                and poll.get("groupId") == group_key
                and str(poll.get("id", "")) == target_id
            ):
                return _public_poll(poll)
        return None

    def cast_vote(
        self,
        account_id: str,
        group_id: str,
        poll_id: Any,
        sender_id: str,
        option: Any,
    ) -> tuple[str, dict[str, Any] | None]:
        account_key = _identifier(account_id)
        group_key = _identifier(group_id)
        target_id = _identifier(poll_id)
        sender_key = _identifier(sender_id)

        def cast(state: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
            for poll in state.setdefault("polls", []):
                if (
                    poll.get("accountId") != account_key
                    or poll.get("groupId") != group_key
                    or str(poll.get("id", "")) != target_id
                ):
                    continue
                public_poll = _public_poll(poll)
                if not sender_key:
                    return "invalid_option", public_poll
                votes = poll.setdefault("votes", {})
                if sender_key in votes:
                    return "duplicate", public_poll
                selected = _option_index(option, poll.get("options", []))
                if selected is None:
                    return "invalid_option", public_poll
                votes[sender_key] = selected
                return "voted", public_poll
            return "not_found", None

        return self.store.update(cast)

    def results(self, account_id: str, group_id: str, poll_id: Any) -> dict[str, Any] | None:
        account_key = _identifier(account_id)
        group_key = _identifier(group_id)
        target_id = _identifier(poll_id)
        for poll in self.store.read().get("polls", []):
            if (
                poll.get("accountId") != account_key
                or poll.get("groupId") != group_key
                or str(poll.get("id", "")) != target_id
            ):
                continue
            votes = poll.get("votes", {})
            counts = [0] * len(poll.get("options", []))
            for selected in votes.values():
                if isinstance(selected, int) and 0 <= selected < len(counts):
                    counts[selected] += 1
            result = _public_poll(poll)
            result["tally"] = [
                {"option": label, "count": counts[index]}
                for index, label in enumerate(poll.get("options", []))
            ]
            result["participant_count"] = len(votes)
            return result
        return None


def _option_index(option: Any, options: list[str]) -> int | None:
    if isinstance(option, str):
        if option in options:
            return options.index(option)
        text = option.strip()
        if text.isdecimal():
            number = int(text)
            return number - 1 if 1 <= number <= len(options) else None
        return None
    if isinstance(option, int) and not isinstance(option, bool):
        return option - 1 if 1 <= option <= len(options) else None
    return None
