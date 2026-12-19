from __future__ import annotations

from collections.abc import Mapping
import json
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from G4W.core.storage import JsonStore
from generic_wechat_agent.conversation_pins import sort_key, with_status_defaults


_STATUSES = {"pending", "active", "closed"}
_OPEN_STATUSES = {"pending", "active"}
_FOLLOW_UP_STATUSES = {"todo", "in_progress", "done"}
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_UNSET = object()


def _export_boundary(value, *, end: bool = False) -> tuple[datetime, bool] | None:
    """Return a UTC boundary and whether it is exclusive for date-only end values."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None

    is_date_only = False
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min, _SHANGHAI)
        is_date_only = True
    else:
        normalized = str(value).strip()
        try:
            parsed_date = date.fromisoformat(normalized)
        except ValueError:
            parsed_date = None
        if parsed_date is not None and parsed_date.isoformat() == normalized:
            parsed = datetime.combine(parsed_date, time.min, _SHANGHAI)
            is_date_only = True
        else:
            try:
                parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
            except ValueError as error:
                raise ValueError("时间范围必须使用 YYYY-MM-DD 或 ISO 日期时间格式。") from error

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=_SHANGHAI)
    exclusive = end and is_date_only
    if exclusive:
        parsed += timedelta(days=1)
    return parsed.astimezone(timezone.utc), exclusive


def _created_at_range(
    start_time: str | date | datetime | None,
    end_time: str | date | datetime | None,
) -> tuple[tuple[datetime, bool] | None, tuple[datetime, bool] | None]:
    start = _export_boundary(start_time)
    end = _export_boundary(end_time, end=True)
    if start is not None and end is not None and (
        start[0] > end[0] or (start[0] == end[0] and end[1])
    ):
        raise ValueError("开始时间不能晚于结束时间。")
    return start, end


def _message_timestamp(value) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(value, timezone.utc)
    else:
        normalized = str(value).strip()
        try:
            timestamp = float(normalized)
        except (TypeError, ValueError):
            timestamp = None
        if timestamp is not None:
            parsed = datetime.fromtimestamp(timestamp, timezone.utc)
        else:
            legacy_zone_suffix = " Asia/Shanghai"
            if normalized.endswith(legacy_zone_suffix):
                parsed = datetime.fromisoformat(
                    normalized[:-len(legacy_zone_suffix)].strip()
                )
                if parsed.tzinfo is None or parsed.utcoffset() is None:
                    parsed = parsed.replace(tzinfo=_SHANGHAI)
                return parsed.astimezone(timezone.utc)

            parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _timestamp(value: str | float | int | None = None) -> str:
    if isinstance(value, (float, int)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromtimestamp(float(value), timezone.utc)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError as error:
                raise ValueError("消息时间必须是 ISO 时间或 Unix 时间戳。") from error
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _follow_up_due_timestamp(value: str | datetime | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        normalized = value.strip()
        try:
            parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("跟进截止时间必须是带时区的 ISO 日期时间，传入 None 可取消。") from error
    else:
        raise ValueError("跟进截止时间必须是带时区的 ISO 日期时间，传入 None 可取消。")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("跟进截止时间必须包含时区，传入 None 可取消。")
    return parsed.astimezone(timezone.utc).isoformat()


def _text(value: str, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    normalized = value.strip()
    if not normalized or len(normalized) > limit or any(
        ord(char) < 32 and char not in "\n\t" for char in normalized
    ):
        raise ValueError(f"{label}长度必须为 1 至 {limit} 个字符。")
    return normalized


class ServiceInboxStore:
    """Persist one human-service conversation at a time for each WeChat follower."""

    def __init__(self, state_dir: str | Path) -> None:
        self._store = JsonStore(Path(state_dir) / "service-inbox.json", {
            "conversations": [],
            "message_ids": {},
        })
        self._lock = threading.RLock()

    def request_handoff(
        self,
        follower_id: str,
        text: str,
        message_id: str = "",
        occurred_at: str | float | int | None = None,
        platform: str = "",
    ) -> dict:
        follower = _text(follower_id, "微信用户标识", 200)
        message = _text(text, "消息", 4000)
        platform_key = str(platform or "").strip()[:200]
        timestamp = _timestamp(occurred_at)
        return self._receive(follower, message, message_id, timestamp, platform_key, create=True)

    def append_customer_message(
        self,
        follower_id: str,
        text: str,
        message_id: str = "",
        occurred_at: str | float | int | None = None,
        platform: str = "",
    ) -> dict | None:
        follower = _text(follower_id, "微信用户标识", 200)
        message = _text(text, "消息", 4000)
        platform_key = str(platform or "").strip()[:200]
        return self._receive(
            follower, message, message_id, _timestamp(occurred_at), platform_key, create=False,
        )

    def list_conversations(
        self,
        status: str | None = None,
        limit: int = 200,
        follow_up_status: str | None = None,
        pinned: bool | None = None,
        unread: bool | None = None,
        sort_by: str = "activity",
        unanswered_over_hours: int | None = None,
        follow_up_due: str | None = None,
        created_at_start: str | date | datetime | None = None,
        created_at_end: str | date | datetime | None = None,
    ) -> list[dict]:
        if status is not None and status not in _STATUSES:
            raise ValueError("状态必须是 pending、active 或 closed。")
        if follow_up_status is not None and follow_up_status not in _FOLLOW_UP_STATUSES:
            raise ValueError("跟进状态必须是 todo、in_progress 或 done。")
        if pinned is not None and not isinstance(pinned, bool):
            raise ValueError("置顶筛选必须是布尔值。")
        if unread is not None and not isinstance(unread, bool):
            raise ValueError("未读筛选必须是布尔值。")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("列表数量必须是 1 至 1000 的整数。")
        if sort_by not in {"activity", "unanswered"}:
            raise ValueError("排序方式必须是 activity 或 unanswered。")
        if unanswered_over_hours is not None and (
            isinstance(unanswered_over_hours, bool)
            or not isinstance(unanswered_over_hours, int)
            or unanswered_over_hours <= 0
        ):
            raise ValueError("未回复时长阈值必须是正整数小时。")
        if follow_up_due is not None and follow_up_due not in {"due", "scheduled"}:
            raise ValueError("跟进时间筛选必须是 None、due 或 scheduled。")
        created_at_range = _created_at_range(created_at_start, created_at_end)
        return self._list_conversations(
            status, follow_up_status, limit, pinned, unread,
            sort_by=sort_by, unanswered_over_hours=unanswered_over_hours,
            follow_up_due=follow_up_due,
            created_at_range=created_at_range,
        )

    def filter_conversations(
        self,
        status: str | None = None,
        created_at_start: str | date | datetime | None = None,
        created_at_end: str | date | datetime | None = None,
    ) -> list[dict]:
        """Return all conversations matching the shared status and creation-time filters."""
        if status is not None and status not in _STATUSES:
            raise ValueError("状态必须是 pending、active 或 closed。")
        created_at_range = _created_at_range(created_at_start, created_at_end)
        return self._list_conversations(
            status, None, None, None, None, created_at_range=created_at_range,
        )

    def list_all_conversations(self) -> list[dict]:
        """Return every service conversation, newest first, without the UI list cap."""
        return self._list_conversations(None, None, None, None, None)

    def _list_conversations(
        self,
        status: str | None,
        follow_up_status: str | None,
        limit: int | None,
        pinned: bool | None,
        unread: bool | None,
        *,
        sort_by: str = "activity",
        unanswered_over_hours: int | None = None,
        follow_up_due: str | None = None,
        created_at_range: tuple[
            tuple[datetime, bool] | None,
            tuple[datetime, bool] | None,
        ] = (None, None),
    ) -> list[dict]:
        conversations = self._store.read().get("conversations", [])
        now = datetime.now(timezone.utc)
        created_at_start, created_at_end = created_at_range
        selected = []
        for item in conversations:
            if (status is not None and item.get("status") != status):
                continue
            if created_at_start is not None or created_at_end is not None:
                created_at = item.get("created_at")
                if not isinstance(created_at, str) or not created_at.strip():
                    continue
                try:
                    created_at_time = _message_timestamp(created_at)
                except (ValueError, TypeError, OverflowError):
                    continue
                if created_at_start is not None and created_at_time < created_at_start[0]:
                    continue
                if created_at_end is not None:
                    if created_at_end[1] and created_at_time >= created_at_end[0]:
                        continue
                    if not created_at_end[1] and created_at_time > created_at_end[0]:
                        continue
            if (follow_up_status is not None
                    and item.get("follow_up_status", "todo") != follow_up_status):
                continue
            if pinned is not None and item.get("pinned", False) is not pinned:
                continue
            if unread is not None and item.get("unread", False) is not unread:
                continue

            conversation = self._with_follow_up_defaults(item)
            due_at_value = conversation.get("follow_up_due_at")
            due_at = (
                _follow_up_due_timestamp(due_at_value)
                if due_at_value is not None else None
            )
            due_time = (
                datetime.fromisoformat(due_at.replace("Z", "+00:00"))
                if due_at is not None else None
            )
            if follow_up_due == "due" and (due_time is None or due_time > now):
                continue
            if follow_up_due == "scheduled" and (due_time is None or due_time <= now):
                continue
            if (follow_up_due is None and status == "pending"
                    and due_time is not None and due_time > now):
                continue
            unanswered_since, unanswered_seconds = self._unanswered_wait(conversation, now)
            conversation["unanswered_since"] = unanswered_since
            conversation["unanswered_seconds"] = unanswered_seconds
            if unanswered_over_hours is not None and (
                unanswered_seconds is None
                or unanswered_seconds < unanswered_over_hours * 3600
            ):
                continue
            selected.append(conversation)

        if sort_by == "unanswered":
            selected.sort(
                key=lambda item: (
                    item["unanswered_seconds"] is not None,
                    item["unanswered_seconds"] if item["unanswered_seconds"] is not None else -1,
                    sort_key(item),
                ),
                reverse=True,
            )
        else:
            selected.sort(key=sort_key, reverse=True)
        return selected if limit is None else selected[:limit]

    @staticmethod
    def _unanswered_wait(conversation: dict, now: datetime) -> tuple[str | None, int | None]:
        if conversation.get("status") not in _OPEN_STATUSES:
            return None, None

        messages = conversation.get("messages")
        if not isinstance(messages, list):
            return None, None

        customer_timestamps = []
        operator_timestamps = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            if role == "customer":
                timestamps = customer_timestamps
            elif role == "operator" and message.get("delivery_status") == "sent":
                timestamps = operator_timestamps
            else:
                continue

            created_at = message.get("created_at")
            if not isinstance(created_at, str) or not created_at.strip():
                return None, None
            try:
                timestamps.append(_message_timestamp(created_at))
            except (ValueError, TypeError, OverflowError):
                return None, None

        if not customer_timestamps:
            return None, None
        latest_customer = max(customer_timestamps)
        if operator_timestamps and latest_customer <= max(operator_timestamps):
            return None, None

        seconds = max(0, int((now - latest_customer).total_seconds()))
        return latest_customer.isoformat(), seconds

    def set_pinned(self, conversation_id: str, pinned: bool) -> dict:
        if not isinstance(pinned, bool):
            raise ValueError("置顶状态必须是布尔值。")
        return self._update_conversation(
            conversation_id, lambda item: item.__setitem__("pinned", pinned), touch_activity=False,
        )

    def set_unread(self, conversation_id: str, unread: bool) -> dict:
        if not isinstance(unread, bool):
            raise ValueError("未读状态必须是布尔值。")
        return self._update_conversation(
            conversation_id, lambda item: item.__setitem__("unread", unread), touch_activity=False,
        )

    def unread_count(self) -> int:
        return sum(
            bool(item.get("unread", False))
            for item in self._store.read().get("conversations", [])
        )

    def get_conversation(self, conversation_id: str) -> dict | None:
        target = str(conversation_id or "").strip()
        item = next(
            (row for row in self._store.read().get("conversations", []) if row.get("id") == target),
            None,
        )
        return self._with_follow_up_defaults(item) if item is not None else None

    def get_message_context(
        self,
        conversation_id: str,
        message_id: str,
        before: int = 5,
        after: int = 5,
    ) -> dict:
        if isinstance(before, bool) or not isinstance(before, int) or not 0 <= before <= 100:
            raise ValueError("前置消息数量必须是 0 至 100 的整数。")
        if isinstance(after, bool) or not isinstance(after, int) or not 0 <= after <= 100:
            raise ValueError("后续消息数量必须是 0 至 100 的整数。")

        state = self._store.read()
        conversation = next((
            row for row in state.get("conversations", [])
            if row.get("id") == conversation_id
        ), None)
        if conversation is None:
            raise KeyError("未找到指定咨询或消息。")

        messages = conversation.get("messages", [])
        if not isinstance(messages, list):
            messages = []
        matches = [
            (index, message)
            for index, message in enumerate(messages)
            if isinstance(message, dict)
            and (message.get("message_id") == message_id
                 or message.get("platform_message_id") == message_id)
        ]
        if len(matches) != 1:
            raise KeyError("未找到唯一的指定消息。")

        source_index = matches[0][0]
        start = max(0, source_index - before)
        end = min(len(messages), source_index + after + 1)
        context = []
        for index in range(start, end):
            message = messages[index]
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "").strip().lower()
            operator = str(message.get("operator") or "").strip()
            if role == "customer":
                sender = "客户"
                source_message_id = message.get("message_id") or message.get("platform_message_id") or ""
            elif role == "operator":
                sender = f"客服（{operator}）" if operator else "客服"
                source_message_id = message.get("platform_message_id") or message.get("message_id") or ""
            else:
                sender = "其他"
                source_message_id = message.get("message_id") or message.get("platform_message_id") or ""
            context.append({
                "message_id": str(source_message_id),
                "role": role,
                "sender": sender,
                "created_at": str(message.get("created_at") or ""),
                "text": str(message.get("text") or ""),
                "is_source": index == source_index,
            })

        return {
            "conversation_id": conversation_id,
            "message_id": message_id,
            "messages": context,
            "has_more_before": start > 0,
            "has_more_after": end < len(messages),
        }

    def export_jsonl(
        self,
        conversation_id: str,
        start_time: str | date | datetime | None = None,
        end_time: str | date | datetime | None = None,
    ) -> str:
        """Export one service conversation as one stable JSON record per message."""
        conversation = self.get_conversation(conversation_id)
        if conversation is None:
            target = str(conversation_id or "").strip()
            raise KeyError(f"未找到咨询：{target}")

        start, end = _created_at_range(start_time, end_time)
        records = []
        messages = conversation.get("messages", [])
        if not isinstance(messages, list):
            messages = []
        selected_messages = []
        for position, message in enumerate(messages):
            if not isinstance(message, Mapping) or message.get("text") is None:
                continue
            try:
                message_time = _message_timestamp(message.get("created_at"))
            except (ValueError, TypeError, OverflowError):
                continue
            if start is not None and message_time < start[0]:
                continue
            if end is not None:
                if end[1] and message_time >= end[0]:
                    continue
                if not end[1] and message_time > end[0]:
                    continue
            selected_messages.append((message_time, position, message))

        selected_messages.sort(key=lambda item: (item[0], item[1]))
        for message_time, position, message in selected_messages:
            role = str(message.get("role", "")).strip().lower()
            sender = (
                conversation.get("follower_id", "")
                if role == "customer"
                else message.get("operator", "")
            )
            records.append({
                "record_type": "service_message",
                "schema_version": 1,
                "conversation_id": conversation.get("id", conversation_id),
                "message_index": position,
                "follower_id": conversation.get("follower_id", ""),
                "platform": message.get("platform", conversation.get("platform", "")),
                "created_at": message_time.isoformat().replace("+00:00", "Z"),
                "role": role,
                "sender": str(sender),
                "text": str(message.get("text", "")),
                "operator": str(message.get("operator", "")),
                "message_id": str(message.get("message_id", "")),
                "platform_message_id": str(message.get("platform_message_id", "")),
                "delivery_status": str(message.get("delivery_status", "")),
            })
        return "".join(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            for record in records
        )

    def export_markdown(
        self,
        conversation_id: str,
        start_time: str | date | datetime | None = None,
        end_time: str | date | datetime | None = None,
    ) -> str:
        """Export one service conversation with optional inclusive time bounds.

        Date-only boundaries and naive date-times use Asia/Shanghai. A date-only
        end includes the entire local calendar day. Message timestamps without
        an offset are interpreted as UTC to match the store's timestamp format.
        """
        conversation = self.get_conversation(conversation_id)
        if conversation is None:
            target = str(conversation_id or "").strip()
            raise KeyError(f"未找到咨询：{target}")

        start, end = _created_at_range(start_time, end_time)

        selected_messages = []
        messages = conversation.get("messages", [])
        if not isinstance(messages, list):
            messages = []
        for position, message in enumerate(messages):
            if not isinstance(message, Mapping):
                continue
            text = message.get("text")
            created_at = message.get("created_at")
            if text is None:
                continue
            text = str(text)
            try:
                message_time = _message_timestamp(created_at)
            except Exception:
                continue
            if start is not None and message_time < start[0]:
                continue
            if end is not None:
                if end[1] and message_time >= end[0]:
                    continue
                if not end[1] and message_time > end[0]:
                    continue
            role = str(message.get("role", "")).strip().lower()
            if role == "customer":
                sender = "客户"
            elif role == "operator":
                operator = str(message.get("operator", "")).strip()
                sender = f"客服（{operator}）" if operator else "客服"
            else:
                sender = "其他"
            selected_messages.append((message_time, position, sender, text))

        selected_messages.sort(key=lambda item: (item[0], item[1]))
        if not selected_messages:
            return "所选会话在指定时间范围内没有消息。"

        def format_boundary(boundary, *, end_boundary: bool = False) -> str:
            if boundary is None:
                return "不限"
            value, is_exclusive = boundary
            if end_boundary and is_exclusive:
                value -= timedelta(microseconds=1)
            return value.astimezone(_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")

        lines = [
            "# 客服会话记录",
            "",
            f"- 会话 ID：`{conversation.get('id', '')}`",
            f"- 微信用户：`{conversation.get('follower_id', '')}`",
            f"- 时间范围：{format_boundary(start)} 至 {format_boundary(end, end_boundary=True)}（Asia/Shanghai）",
        ]
        for message_time, _position, sender, text in selected_messages:
            local_time = message_time.astimezone(_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
            lines.extend(["", f"## {local_time} · {sender}", "", text])
        return "\n".join(lines).rstrip() + "\n"

    def get_open_conversation(self, follower_id: str, platform: str | None = None) -> dict | None:
        follower = str(follower_id or "").strip()
        platform_key = str(platform or "").strip() if platform is not None else None
        conversations = self._store.read().get("conversations", [])
        item = next((
            row for row in reversed(conversations)
            if row.get("follower_id") == follower
            and row.get("status") in _OPEN_STATUSES
            and (platform_key is None or row.get("platform", "") == platform_key)
        ), None)
        return self._with_follow_up_defaults(item) if item is not None else None

    def claim(self, conversation_id: str, operator: str) -> dict:
        assignee = _text(operator, "接待人员", 120)
        return self._update_conversation(conversation_id, lambda item: self._claim(item, assignee))

    def finish(self, conversation_id: str) -> dict:
        def close(item: dict) -> None:
            if item.get("status") == "closed":
                return
            item["status"] = "closed"
            item["closed_at"] = _timestamp()

        return self._update_conversation(conversation_id, close)

    def update_follow_up(
        self,
        conversation_id: str,
        *,
        status: str | None = None,
        assignee: str | None = None,
        note: str | None = None,
        follow_up_due_at: str | datetime | None | object = _UNSET,
    ) -> dict:
        if status is not None and status not in _FOLLOW_UP_STATUSES:
            raise ValueError("跟进状态必须是 todo、in_progress 或 done。")
        normalized_assignee = self._optional_text(assignee, "跟进负责人", 120)
        normalized_note = self._optional_text(note, "跟进备注", 2000)
        normalized_due_at = (
            _follow_up_due_timestamp(follow_up_due_at)
            if follow_up_due_at is not _UNSET else _UNSET
        )

        def update(item: dict) -> None:
            item.setdefault("follow_up_status", "todo")
            item.setdefault("follow_up_assignee", "")
            item.setdefault("follow_up_note", "")
            if status is not None:
                item["follow_up_status"] = status
            if normalized_assignee is not None:
                item["follow_up_assignee"] = normalized_assignee
            if normalized_note is not None:
                item["follow_up_note"] = normalized_note
            if normalized_due_at is not _UNSET:
                item["follow_up_due_at"] = normalized_due_at

        return self._update_conversation(conversation_id, update)

    def record_sent_reply(
        self,
        conversation_id: str,
        operator: str,
        text: str,
        platform: str,
        platform_message_id: str = "",
        sent_at: str | float | int | None = None,
    ) -> dict:
        assignee = _text(operator, "接待人员", 120)
        reply = _text(text, "回复内容", 4000)
        platform_key = _text(platform, "发送平台", 200)
        timestamp = _timestamp(sent_at)

        def append(item: dict) -> None:
            if item.get("status") != "active":
                raise ValueError("请先领取待处理咨询，再发送回复。")
            item.setdefault("messages", []).append({
                "role": "operator",
                "operator": assignee,
                "text": reply,
                "created_at": timestamp,
                "platform": platform_key,
                "platform_message_id": str(platform_message_id or "").strip()[:200],
                "delivery_status": "sent",
            })
            item["unread"] = False
            item["last_operator_message_at"] = timestamp

        return self._update_conversation(conversation_id, append, timestamp=timestamp)

    def update_reply_availability(
        self,
        conversation_id: str,
        available: bool,
        reason: str,
        platform: str,
        window_seconds: int,
        checked_at: str | float | int | None = None,
    ) -> dict:
        if not isinstance(available, bool):
            raise ValueError("可回复状态必须是布尔值。")
        if isinstance(window_seconds, bool) or not isinstance(window_seconds, int) or window_seconds < 0:
            raise ValueError("回复时限必须是非负整数。")
        platform_key = _text(platform, "发送平台", 200)
        explanation = str(reason or "").strip()[:500]
        timestamp = _timestamp(checked_at)

        def update(item: dict) -> None:
            item["reply_availability"] = {
                "available": available,
                "reason": explanation,
                "platform": platform_key,
                "window_seconds": window_seconds,
                "checked_at": timestamp,
            }

        return self._update_conversation(conversation_id, update, timestamp=timestamp)

    def _receive(
        self,
        follower: str,
        message: str,
        message_id: str,
        timestamp: str,
        platform: str,
        *,
        create: bool,
    ) -> dict | None:
        key = self._message_key(message_id, platform)

        def apply(state: dict) -> dict | None:
            conversations = state.setdefault("conversations", [])
            seen = state.setdefault("message_ids", {})
            if key and key in seen:
                existing = next(
                    (item for item in conversations if item.get("id") == seen[key]), None,
                )
                return self._with_follow_up_defaults(existing) if existing is not None else None

            conversation = next((
                item for item in reversed(conversations)
                if item.get("follower_id") == follower
                and item.get("platform", "") == platform
                and item.get("status") in _OPEN_STATUSES
            ), None)
            if conversation is None:
                if not create:
                    return None
                conversation = {
                    "id": uuid.uuid4().hex,
                    "follower_id": follower,
                    "platform": platform,
                    "status": "pending",
                    "assigned_to": "",
                    "follow_up_status": "todo",
                    "follow_up_assignee": "",
                    "follow_up_note": "",
                    "follow_up_due_at": None,
                    "pinned": False,
                    "unread": True,
                    "messages": [],
                    "created_at": timestamp,
                    "updated_at": timestamp,
                    "closed_at": "",
                    "last_customer_message_at": timestamp,
                    "last_message_at": timestamp,
                    "reply_availability": {
                        "available": False,
                        "reason": "尚未检查当前账号的客服消息发送能力。",
                        "platform": platform,
                        "window_seconds": 0,
                        "checked_at": timestamp,
                    },
                }
                conversations.append(conversation)

            conversation.setdefault("follow_up_status", "todo")
            conversation.setdefault("follow_up_assignee", "")
            conversation.setdefault("follow_up_note", "")
            conversation.setdefault("follow_up_due_at", None)
            conversation.setdefault("pinned", False)
            conversation["unread"] = True

            conversation.setdefault("messages", []).append({
                "role": "customer",
                "text": message,
                "created_at": timestamp,
                "message_id": str(message_id or "").strip()[:200],
            })
            conversation["updated_at"] = timestamp
            conversation["last_message_at"] = timestamp
            conversation["last_customer_message_at"] = timestamp
            if key:
                seen[key] = conversation["id"]
                if len(seen) > 10000:
                    retained = set(seen.keys())
                    for old in list(seen)[:len(seen) - 8000]:
                        retained.discard(old)
                        del seen[old]
            return self._with_follow_up_defaults(conversation)

        with self._lock:
            return self._store.update(apply)

    @staticmethod
    def _message_key(message_id: str, platform: str) -> str:
        normalized = str(message_id or "").strip()[:200]
        return f"{platform}:{normalized}" if normalized else ""

    @staticmethod
    def _claim(item: dict, operator: str) -> None:
        if item.get("status") == "closed":
            raise ValueError("已结束的咨询不能领取。")
        item["status"] = "active"
        item["assigned_to"] = operator
        item["closed_at"] = ""

    def _update_conversation(
        self, conversation_id: str, update, timestamp: str | None = None, *, touch_activity: bool = True,
    ) -> dict:
        target = str(conversation_id or "").strip()
        if not target:
            raise KeyError("未找到咨询。")
        updated_at = timestamp or _timestamp()

        def apply(state: dict) -> dict:
            item = next((row for row in state.get("conversations", []) if row.get("id") == target), None)
            if item is None:
                raise KeyError(f"未找到咨询：{target}")
            item.setdefault("follow_up_status", "todo")
            item.setdefault("follow_up_assignee", "")
            item.setdefault("follow_up_note", "")
            item.setdefault("follow_up_due_at", None)
            item.setdefault("pinned", False)
            item.setdefault("unread", False)
            update(item)
            if touch_activity:
                item["updated_at"] = updated_at
                item["last_message_at"] = item.get("last_customer_message_at", updated_at)
                if item.get("messages") and item["messages"][-1].get("role") == "operator":
                    item["last_message_at"] = item["messages"][-1].get("created_at", updated_at)
            return self._with_follow_up_defaults(item)

        with self._lock:
            return self._store.update(apply)

    @staticmethod
    def _with_follow_up_defaults(item: dict) -> dict:
        conversation = dict(item)
        conversation.setdefault("follow_up_status", "todo")
        conversation.setdefault("follow_up_assignee", "")
        conversation.setdefault("follow_up_note", "")
        conversation.setdefault("follow_up_due_at", None)
        return with_status_defaults(conversation)

    @staticmethod
    def _optional_text(value: str | None, label: str, limit: int) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError(f"{label}必须是文本。")
        normalized = value.strip()
        if len(normalized) > limit or any(
            ord(char) < 32 and char not in "\n\t" for char in normalized
        ):
            raise ValueError(f"{label}不能超过 {limit} 个字符或包含控制字符。")
        return normalized
