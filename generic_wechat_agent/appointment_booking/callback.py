from __future__ import annotations

import re
import threading
from datetime import date, datetime

from G4W.core.storage import JsonStore

from .store import AppointmentBookingStore


_PHONE = re.compile(r"(?:\+?[0-9][0-9 ()-]{5,18}[0-9])")
_ENTRY_WORDS = {"预约", "预约服务", "book", "booking", "appointment", "book appointment"}
_LOOKUP_CODE = re.compile(r"^(?:查询预约|查看预约|booking)\s+([a-z0-9]{6,16})$", re.IGNORECASE)
_CANCEL_CODE = re.compile(r"^(?:取消预约|取消|cancel)\s+([a-z0-9]{6,16})$", re.IGNORECASE)
_LOOKUP_WORDS = {"我的预约", "查询预约", "查看预约", "my bookings", "my booking"}
_CANCEL_WORDS = {"取消", "取消预约"}
_SLOTS_PER_PAGE = 10


class AppointmentConversation:
    """Small persisted per-follower flow for choosing and confirming a booking."""

    def __init__(self, store: AppointmentBookingStore) -> None:
        self.store = store
        self._state = JsonStore(store.state_dir / "appointment-conversations.json", {})
        self._lock = threading.RLock()

    def has_active_conversation(self, follower_id: str) -> bool:
        follower = str(follower_id or "").strip()
        if not follower:
            return False
        with self._lock:
            return follower in self._state.read()

    @staticmethod
    def is_customer_command(text: str) -> bool:
        normalized = re.sub(r"\s+", " ", str(text or "").strip()).casefold()
        return (
            normalized in _ENTRY_WORDS
            or normalized in _LOOKUP_WORDS
            or normalized in _CANCEL_WORDS
            or _LOOKUP_CODE.fullmatch(normalized) is not None
            or _CANCEL_CODE.fullmatch(normalized) is not None
        )

    def respond(self, follower_id: str, text: str) -> str | None:
        follower = str(follower_id or "").strip()
        message = str(text or "").strip()
        if not follower or not message:
            return None

        with self._lock:
            states = self._state.read()
            state = states.get(follower)
            normalized = re.sub(r"\s+", " ", message).casefold()
            lookup = _LOOKUP_CODE.fullmatch(normalized)
            if lookup:
                return self._lookup_customer_booking(follower, lookup.group(1))
            cancellation = _CANCEL_CODE.fullmatch(normalized)
            if cancellation:
                return self._cancel_customer_booking(follower, cancellation.group(1))
            if normalized in _LOOKUP_WORDS:
                return self._customer_bookings_reply(follower)
            if normalized in _CANCEL_WORDS:
                return self._cancel_instructions(follower)
            if self._is_entry(normalized):
                state = {"step": "service"}
                states[follower] = state
                self._state.write(states)
                return self._services_reply()
            if state is None:
                return None
            if normalized in {"0", "退出", "exit", "cancel"}:
                states.pop(follower, None)
                self._state.write(states)
                return "已退出预约。需要预约时，发送「预约」重新开始。"
            if normalized in {"home", "首页", "返回"}:
                states[follower] = {"step": "service"}
                self._state.write(states)
                return self._services_reply()

            if state.get("step") == "service":
                return self._select_service(states, follower, message)
            if state.get("step") == "slot":
                return self._select_slot(states, follower, message, state)
            if state.get("step") == "contact":
                return self._confirm_booking(states, follower, message, state)
            states.pop(follower, None)
            self._state.write(states)
            return None

    @staticmethod
    def _is_entry(normalized: str) -> bool:
        compact = normalized.replace(" ", "")
        return normalized in _ENTRY_WORDS or "预约" in compact

    def _services_reply(self) -> str:
        services = [service for service in self.store.get_settings()["services"] if service["active"]]
        if not services:
            return "目前还没有可预约的服务，请稍后再试。"
        lines = ["请选择预约服务："]
        for index, service in enumerate(services, 1):
            line = f"{index}. {service['name']}（{service['duration_minutes']} 分钟）"
            if service["description"]:
                line += f"：{service['description']}"
            lines.append(line)
        lines.append("发送数字选择，或发送 0 退出。")
        return "\n".join(lines)

    def _select_service(self, states: dict, follower: str, message: str) -> str:
        services = [service for service in self.store.get_settings()["services"] if service["active"]]
        selected = self._numbered_choice(message, services)
        if selected is None:
            return self._services_reply()

        slots = self.store.available_slots(selected["id"], date.today().isoformat(), days=14)
        if not slots:
            return f"{selected['name']} 暂无可预约时段。发送「预约」重新查看服务，或稍后再试。"

        states[follower] = {
            "step": "slot",
            "service_id": selected["id"],
            "service_name": selected["name"],
            "slots": [slot["start"] for slot in slots],
            "slot_page": 0,
        }
        self._state.write(states)
        return self._render_slots(states[follower])

    def _select_slot(self, states: dict, follower: str, message: str, state: dict) -> str:
        slots = state.get("slots", [])
        page = int(state.get("slot_page", 0))
        if message.casefold() in {"more", "next", "下一页", "更多"}:
            if (page + 1) * _SLOTS_PER_PAGE >= len(slots):
                return "已经显示全部可预约时段，请回复编号选择，或发送 0 退出。"
            state["slot_page"] = page + 1
            states[follower] = state
            self._state.write(states)
            return self._render_slots(state)

        page_size = min(_SLOTS_PER_PAGE, max(0, len(slots) - page * _SLOTS_PER_PAGE))
        selected_index = self._choice_index(message, page_size)
        if selected_index is None:
            return "请回复当前页中的时段编号，发送「下一页」查看更多，或发送 0 退出。"

        start = slots[page * _SLOTS_PER_PAGE + selected_index]
        states[follower] = {
            "step": "contact",
            "service_id": state["service_id"],
            "service_name": state["service_name"],
            "start": start,
        }
        self._state.write(states)
        return (
            f"已选择 {state['service_name']}，时段为 {self._format_slot(start)}。"
            "\n请回复姓名和联系电话，例如：张三 13800138000。"
        )

    def _confirm_booking(self, states: dict, follower: str, message: str, state: dict) -> str:
        contact = self._parse_contact(message)
        if contact is None:
            return "请按“姓名 联系电话”的格式发送，例如：张三 13800138000。"
        name, phone = contact
        try:
            booking = self.store.create_booking(
                follower,
                state["service_id"],
                state["start"],
                name,
                phone,
            )
        except ValueError as error:
            states.pop(follower, None)
            self._state.write(states)
            return f"预约未能提交：{error}。发送「预约」重新选择时段。"

        states.pop(follower, None)
        self._state.write(states)
        return self.store.confirmation_text(booking)

    def _customer_bookings_reply(self, follower: str) -> str:
        bookings = self.store.customer_appointments(follower)
        if not bookings:
            return "目前没有预约记录。发送「预约」查看可预约服务。"
        lines = ["您的预约记录："]
        for booking in reversed(bookings[-5:]):
            status = self._status_label(booking["status"])
            lines.append(
                f"{booking['code']} · {booking['service_name']} · "
                f"{self._format_slot(booking['start'])} · {status}"
            )
        active = [booking for booking in bookings if booking["status"] in {"pending", "confirmed"}]
        if active:
            sample_code = active[-1]["code"]
            lines.append(
                f"查询单条记录请发送「查询预约 编号」。取消预约请发送「取消 编号」，"
                f"例如「取消 {sample_code}」。"
            )
        return "\n".join(lines)

    def _lookup_customer_booking(self, follower: str, code: str) -> str:
        booking = next(
            (
                item for item in self.store.customer_appointments(follower)
                if item.get("code") == code.upper()
            ),
            None,
        )
        if booking is None:
            return "没有找到该预约编号对应的记录。发送「我的预约」查看您的预约编号。"
        status = self._status_label(booking["status"])
        return (
            f"预约编号：{booking['code']}\n"
            f"服务：{booking['service_name']}\n"
            f"时间：{self._format_slot(booking['start'])}\n"
            f"状态：{status}"
        )

    @staticmethod
    def _status_label(status: str) -> str:
        return {
            "pending": "待商家确认",
            "confirmed": "已确认",
            "cancelled": "已取消",
        }.get(status, "处理中")

    def _cancel_customer_booking(self, follower: str, code: str) -> str:
        booking = self.store.cancel_customer_booking(follower, code)
        if booking is None:
            return "没有找到该预约编号对应的记录。发送「我的预约」查看您的预约编号。"
        return (
            f"已取消预约 {booking['code']}（{booking['service_name']}，"
            f"{self._format_slot(booking['start'])}）。如需其他时段，请发送「预约」。"
        )

    def _cancel_instructions(self, follower: str) -> str:
        bookings = [
            item for item in self.store.customer_appointments(follower)
            if item["status"] in {"pending", "confirmed"}
        ]
        if not bookings:
            return "目前没有可取消的预约。发送「我的预约」查看预约记录。"
        lines = ["可取消的预约："]
        lines.extend(
            f"{item['code']} · {self._format_slot(item['start'])} · 发送「取消 {item['code']}」取消"
            for item in bookings[-5:]
        )
        return "\n".join(lines)

    @staticmethod
    def _numbered_choice(message: str, options: list[dict]) -> dict | None:
        index = AppointmentConversation._choice_index(message, len(options))
        return options[index] if index is not None else None

    @staticmethod
    def _choice_index(message: str, count: int) -> int | None:
        if not message.isascii() or not message.isdecimal():
            return None
        value = int(message)
        return value - 1 if 1 <= value <= count else None

    @staticmethod
    def _parse_contact(message: str) -> tuple[str, str] | None:
        match = _PHONE.search(message)
        if match is None:
            return None
        phone = match.group(0).strip()
        digits = re.sub(r"\D", "", phone)
        name = (message[:match.start()] + message[match.end():]).strip(" ,，;；\t")
        if not 7 <= len(digits) <= 15 or not name:
            return None
        return name[:80], phone[:24]

    @staticmethod
    def _format_slot(value: str) -> str:
        try:
            return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            return str(value)

    @classmethod
    def _render_slots(cls, state: dict) -> str:
        slots = state["slots"]
        page = int(state.get("slot_page", 0))
        start = page * _SLOTS_PER_PAGE
        visible = slots[start:start + _SLOTS_PER_PAGE]
        lines = [f"{state['service_name']} 可预约时段："]
        lines.extend(f"{index}. {cls._format_slot(slot)}" for index, slot in enumerate(visible, 1))
        if start + len(visible) < len(slots):
            lines.append("发送数字选择，或发送「下一页」查看更多时段。")
        else:
            lines.append("发送数字选择时段，或发送 0 退出。")
        return "\n".join(lines)
