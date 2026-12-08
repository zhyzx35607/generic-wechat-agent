from __future__ import annotations

import re
import secrets
import string
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from G4W.core.storage import JsonStore


_COMMANDS = {"我的报名", "我的活动", "取消报名", "取消活动报名", "活动报名"}
_ACTIVE_STATUSES = {"registered", "attended"}
_CODE_ALPHABET = string.ascii_uppercase + string.digits


class KeywordConflictError(ValueError):
    """活动关键词与消息入口或其他活动关键词重复。"""

    def __init__(self, keyword: str, source: str) -> None:
        self.keyword = keyword
        self.source = source
        super().__init__(f"报名关键词「{keyword}」与{source}冲突，请更换关键词。")


@contextmanager
def _exclusive_file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock_file:
        import fcntl

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _normalize_keyword(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def _assert_keyword_available_for_commands(keyword: str) -> None:
    normalized = _normalize_keyword(keyword)
    if normalized in {_normalize_keyword(command) for command in _COMMANDS}:
        raise KeywordConflictError(keyword, "活动报名指令")
    if "预约" in normalized:
        raise KeywordConflictError(keyword, "预约功能")
    if normalized.startswith("取消报名 "):
        raise KeywordConflictError(keyword, "活动报名取消指令")


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本。")
    result = value.strip()
    if not result or len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"{label}需填写 1 至 {limit} 个字符。")
    return result


def _event_fields(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("活动资料格式不正确。")
    name = _text(payload.get("name"), "活动名称", 100)
    event_time = _text(payload.get("event_time"), "活动时间", 40)
    try:
        datetime.fromisoformat(event_time.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("活动时间请使用有效的 ISO 日期时间格式。") from error
    location = _text(payload.get("location"), "活动地点", 200)
    keyword = _text(payload.get("keyword"), "报名关键词", 80)
    capacity = payload.get("capacity")
    if isinstance(capacity, bool) or not isinstance(capacity, int) or not 1 <= capacity <= 10000:
        raise ValueError("活动名额需为 1 至 10000 的整数。")
    _assert_keyword_available_for_commands(keyword)
    return {
        "name": name,
        "event_time": event_time,
        "location": location,
        "capacity": capacity,
        "keyword": keyword,
    }


class EventSignupStore:
    """保存活动配置、报名和签到状态，并串行处理名额变更。"""

    def __init__(self, state_dir: str | Path) -> None:
        self.state_dir = Path(state_dir)
        self._store = JsonStore(self.state_dir / "event-signup.json", {"events": [], "registrations": []})
        self._transaction_lock = self.state_dir / "event-signup.lock"
        self._lock = threading.RLock()

    def list_events(self) -> list[dict]:
        state = self._store.read()
        registrations = state.get("registrations", [])
        events = [self._with_counts(item, registrations) for item in state.get("events", [])]
        return sorted(events, key=lambda item: item.get("created_at", ""), reverse=True)

    def get_event(self, event_id: str) -> dict:
        state = self._store.read()
        event = self._find_event(state, event_id)
        return self._with_counts(event, state.get("registrations", []))

    def create_event(self, payload: dict) -> dict:
        fields = _event_fields(payload)
        now = self._now()
        event = {
            "id": uuid.uuid4().hex,
            **fields,
            "status": "draft",
            "created_at": now,
            "updated_at": now,
        }
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            state.setdefault("events", []).append(event)
            self._store.write(state)
        return self._with_counts(event, [])

    def update_event(self, event_id: str, payload: dict, reserved_keywords=()) -> dict:
        fields = _event_fields(payload)
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            event = self._find_event(state, event_id)
            if event.get("status") == "published":
                self._assert_keyword_available(state, fields["keyword"], event_id, reserved_keywords)
            active_count = sum(
                1 for item in state.get("registrations", [])
                if item.get("event_id") == event_id and item.get("status") in _ACTIVE_STATUSES
            )
            if fields["capacity"] < active_count:
                raise ValueError(f"名额不能低于当前有效报名人数（{active_count} 人）。")
            event.update(fields)
            event["updated_at"] = self._now()
            self._store.write(state)
            return self._with_counts(event, state.get("registrations", []))

    def publish_event(self, event_id: str, reserved_keywords=()) -> dict:
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            event = self._find_event(state, event_id)
            self._assert_keyword_available(state, event["keyword"], event_id, reserved_keywords)
            event["status"] = "published"
            event["updated_at"] = self._now()
            self._store.write(state)
            return self._with_counts(event, state.get("registrations", []))

    def stop_event(self, event_id: str) -> dict:
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            event = self._find_event(state, event_id)
            event["status"] = "stopped"
            event["updated_at"] = self._now()
            self._store.write(state)
            return self._with_counts(event, state.get("registrations", []))

    def find_by_keyword(self, keyword: str, include_inactive: bool = False) -> dict | None:
        normalized = _normalize_keyword(keyword)
        if not normalized:
            return None
        for event in self.list_events():
            if _normalize_keyword(event.get("keyword", "")) != normalized:
                continue
            if event.get("status") == "published" or (
                include_inactive and event.get("status") == "stopped"
            ):
                return event
        return None

    def register(self, event_id: str, follower_id: str) -> dict:
        follower = _text(str(follower_id or "").strip(), "微信用户标识", 160)
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            event = self._find_event(state, event_id)
            if event.get("status") != "published":
                raise ValueError("该活动已停止报名。")
            registrations = state.setdefault("registrations", [])
            existing = next((
                item for item in registrations
                if item.get("event_id") == event_id
                and item.get("follower_id") == follower
                and item.get("status") in _ACTIVE_STATUSES
            ), None)
            if existing is not None:
                raise ValueError(f"您已报名该活动，签到码为 {existing['code']}。发送「我的报名」查看状态。")
            occupied = sum(
                1 for item in registrations
                if item.get("event_id") == event_id and item.get("status") in _ACTIVE_STATUSES
            )
            if occupied >= int(event["capacity"]):
                raise ValueError("活动名额已满，暂时无法报名。")
            used_codes = {str(item.get("code", "")).upper() for item in registrations}
            code = self._new_code(used_codes)
            registration = {
                "id": uuid.uuid4().hex,
                "event_id": event_id,
                "event_name": event["name"],
                "follower_id": follower,
                "code": code,
                "status": "registered",
                "registered_at": self._now(),
                "cancelled_at": "",
                "checked_in_at": "",
            }
            registrations.append(registration)
            self._store.write(state)
            return dict(registration)

    def registrations(self, event_id: str) -> list[dict]:
        state = self._store.read()
        self._find_event(state, event_id)
        return [
            dict(item) for item in state.get("registrations", [])
            if item.get("event_id") == event_id
        ]

    def customer_registrations(self, follower_id: str) -> list[dict]:
        follower = str(follower_id or "").strip()
        state = self._store.read()
        return [
            dict(item) for item in state.get("registrations", [])
            if item.get("follower_id") == follower
        ]

    def registration_by_code(self, code: str) -> dict | None:
        normalized = str(code or "").strip().upper()
        if not normalized:
            return None
        state = self._store.read()
        registration = next(
            (item for item in state.get("registrations", []) if item.get("code", "").upper() == normalized),
            None,
        )
        if registration is None:
            return None
        event = next(
            (item for item in state.get("events", []) if item.get("id") == registration.get("event_id")),
            None,
        )
        result = dict(registration)
        if event:
            result["event_name"] = event["name"]
            result["event_time"] = event["event_time"]
            result["location"] = event["location"]
        return result

    def cancel_registration(self, code: str, follower_id: str | None = None) -> dict:
        normalized = str(code or "").strip().upper()
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            registration = next(
                (item for item in state.get("registrations", []) if item.get("code", "").upper() == normalized),
                None,
            )
            if registration is None:
                raise KeyError(normalized)
            if follower_id is not None and registration.get("follower_id") != str(follower_id).strip():
                raise ValueError("签到码与当前微信用户不匹配。")
            if registration.get("status") == "attended":
                raise ValueError("已完成签到的报名不能取消。")
            if registration.get("status") != "cancelled":
                registration["status"] = "cancelled"
                registration["cancelled_at"] = self._now()
                self._store.write(state)
            return dict(registration)

    def cancel_customer_registration(
        self, follower_id: str, event_id: str | None = None, event_name: str | None = None,
    ) -> dict:
        """取消当前微信用户的一项有效报名，无需向用户索取签到码。"""
        follower = _text(str(follower_id or "").strip(), "微信用户标识", 160)
        name = str(event_name or "").strip()
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            matches = [
                item for item in state.get("registrations", [])
                if item.get("follower_id") == follower
                and item.get("status") == "registered"
                and (event_id is None or item.get("event_id") == event_id)
                and (not name or item.get("event_name", "").casefold() == name.casefold())
            ]
            if not matches:
                raise KeyError(event_id or name or follower)
            if len(matches) > 1:
                raise ValueError("您有多项同名的有效报名，请联系工作人员协助取消。")
            registration = matches[0]
            registration["status"] = "cancelled"
            registration["cancelled_at"] = self._now()
            self._store.write(state)
            return dict(registration)

    def check_in(self, code: str) -> dict:
        normalized = str(code or "").strip().upper()
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            state = self._store.read()
            registration = next(
                (item for item in state.get("registrations", []) if item.get("code", "").upper() == normalized),
                None,
            )
            if registration is None:
                raise KeyError(normalized)
            if registration.get("status") == "cancelled":
                raise ValueError("该报名已取消，不能签到。")
            if registration.get("status") != "attended":
                registration["status"] = "attended"
                registration["checked_in_at"] = self._now()
                self._store.write(state)
            return dict(registration)

    def csv_rows(self, event_id: str) -> list[dict]:
        event = self.get_event(event_id)
        rows = self.registrations(event_id)
        for row in rows:
            row["event_name"] = event["name"]
            row["event_time"] = event["event_time"]
            row["location"] = event["location"]
        return rows

    @staticmethod
    def _with_counts(event: dict, registrations: list[dict]) -> dict:
        result = dict(event)
        rows = [item for item in registrations if item.get("event_id") == event.get("id")]
        result["registered_count"] = sum(1 for item in rows if item.get("status") in _ACTIVE_STATUSES)
        result["attended_count"] = sum(1 for item in rows if item.get("status") == "attended")
        result["remaining"] = max(0, int(event.get("capacity", 0)) - result["registered_count"])
        return result

    @staticmethod
    def _find_event(state: dict, event_id: str) -> dict:
        event = next((item for item in state.get("events", []) if item.get("id") == event_id), None)
        if event is None:
            raise KeyError(event_id)
        return event

    @staticmethod
    def _assert_keyword_available(state: dict, keyword: str, event_id: str, reserved_keywords) -> None:
        _assert_keyword_available_for_commands(keyword)
        normalized = _normalize_keyword(keyword)
        if any(
            item.get("id") != event_id
            and item.get("status") == "published"
            and _normalize_keyword(item.get("keyword", "")) == normalized
            for item in state.get("events", [])
        ):
            raise KeywordConflictError(keyword, "其他已发布活动")
        for item in reserved_keywords or ():
            if isinstance(item, dict):
                reserved = item.get("keyword", "")
                source = item.get("source") or item.get("name") or "现有微信功能"
            else:
                reserved = item
                source = "现有资料领取或预约功能"
            if _normalize_keyword(reserved) == normalized:
                raise KeywordConflictError(keyword, str(source))

    @staticmethod
    def _new_code(used_codes: set[str]) -> str:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        while code in used_codes:
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        return code

    @staticmethod
    def _now() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")
