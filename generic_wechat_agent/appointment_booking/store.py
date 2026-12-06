from __future__ import annotations

import fcntl
import re
import string
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

from G4W.core.storage import JsonStore


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TEMPLATE_FIELDS = {"service", "date", "time", "name", "phone"}
_PHONE = re.compile(r"^[+()0-9 .-]{6,32}$")


@contextmanager
def _exclusive_file_lock(path: Path):
    """Serialize appointment read-modify-write operations across app processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def default_settings() -> dict:
    return {
        "services": [],
        "weekly_availability": {day: [] for day in _WEEKDAYS},
        "blackout_dates": [],
        "slot_capacity": 1,
        "confirmation_template": (
            "预约申请已提交：{service}，{date} {time}。联系人 {name}，电话 {phone}。"
        ),
    }


def _text(value, label: str, limit: int, *, optional: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    result = value.strip()
    if not result and optional:
        return ""
    if not result or len(result) > limit or any(ord(char) < 32 for char in result):
        raise ValueError(f"{label} must contain between 1 and {limit} characters.")
    return result


def _parse_time(value, label: str) -> time:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an HH:MM time.")
    try:
        parsed = time.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be an HH:MM time.") from exc
    if parsed.second or parsed.microsecond or parsed.tzinfo is not None:
        raise ValueError(f"{label} must use local HH:MM time.")
    return parsed


def validate_settings(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Appointment settings must be a JSON object.")
    defaults = default_settings()
    services = value.get("services", defaults["services"])
    if not isinstance(services, list) or len(services) > 50:
        raise ValueError("services must be a list with at most 50 entries.")
    normalized_services = []
    service_ids = set()
    for service in services:
        if not isinstance(service, dict):
            raise ValueError("Each service must be a JSON object.")
        service_id = _text(service.get("id"), "service id", 80)
        name = _text(service.get("name"), "service name", 100)
        description = _text(service.get("description", ""), "service description", 500, optional=True)
        duration = service.get("duration_minutes")
        if isinstance(duration, bool) or not isinstance(duration, int) or not 5 <= duration <= 480:
            raise ValueError("duration_minutes must be an integer between 5 and 480.")
        active = service.get("active", True)
        if not isinstance(active, bool):
            raise ValueError("service active must be true or false.")
        if service_id in service_ids:
            raise ValueError("Service ids must be unique.")
        service_ids.add(service_id)
        normalized_services.append({
            "id": service_id,
            "name": name,
            "description": description,
            "duration_minutes": duration,
            "active": active,
        })

    availability = value.get("weekly_availability", defaults["weekly_availability"])
    if not isinstance(availability, dict):
        raise ValueError("weekly_availability must be an object keyed by weekday.")
    normalized_availability = {}
    for weekday in _WEEKDAYS:
        intervals = availability.get(weekday, [])
        if not isinstance(intervals, list) or len(intervals) > 12:
            raise ValueError(f"{weekday} availability must be a list with at most 12 intervals.")
        normalized_intervals = []
        for interval in intervals:
            if not isinstance(interval, dict):
                raise ValueError("Availability intervals must be JSON objects.")
            start = _parse_time(interval.get("start"), "Availability start")
            end = _parse_time(interval.get("end"), "Availability end")
            if start >= end:
                raise ValueError("Availability end must be later than start.")
            normalized_intervals.append({"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M")})
        normalized_intervals.sort(key=lambda item: item["start"])
        for previous, current in zip(normalized_intervals, normalized_intervals[1:]):
            if previous["end"] > current["start"]:
                raise ValueError(f"{weekday} availability intervals cannot overlap.")
        normalized_availability[weekday] = normalized_intervals

    blackouts = value.get("blackout_dates", [])
    if not isinstance(blackouts, list) or len(blackouts) > 500:
        raise ValueError("blackout_dates must be a list with at most 500 dates.")
    normalized_blackouts = []
    for item in blackouts:
        try:
            parsed = date.fromisoformat(_text(item, "Blackout date", 10))
        except ValueError as exc:
            raise ValueError("Blackout dates must use YYYY-MM-DD format.") from exc
        normalized_blackouts.append(parsed.isoformat())

    capacity = value.get("slot_capacity", 1)
    if isinstance(capacity, bool) or not isinstance(capacity, int) or not 1 <= capacity <= 100:
        raise ValueError("slot_capacity must be an integer between 1 and 100.")
    template = _text(value.get("confirmation_template", defaults["confirmation_template"]), "confirmation template", 1000)
    try:
        parsed_template = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ValueError("Confirmation template has invalid braces.") from exc
    if any(conversion is not None or format_spec for _, _, format_spec, conversion in parsed_template):
        raise ValueError("Confirmation template fields do not accept format options.")
    fields = {name for _, name, _, _ in parsed_template if name is not None}
    if fields - _TEMPLATE_FIELDS:
        raise ValueError("Confirmation template can use service, date, time, name, and phone fields.")

    return {
        "services": normalized_services,
        "weekly_availability": normalized_availability,
        "blackout_dates": sorted(set(normalized_blackouts)),
        "slot_capacity": capacity,
        "confirmation_template": template,
    }


class AppointmentBookingStore:
    """File-backed owner settings and appointments with capacity-aware booking."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)
        self._settings = JsonStore(self.state_dir / "appointment-settings.json", default_settings())
        self._appointments = JsonStore(self.state_dir / "appointments.json", {"appointments": []})
        self._transaction_lock = self.state_dir / "appointments.lock"
        self._lock = threading.RLock()

    def get_settings(self) -> dict:
        return validate_settings(self._settings.read())

    def update_settings(self, payload: dict) -> dict:
        validated = validate_settings(payload)
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            self._settings.write(validated)
        return validated

    def available_slots(self, service_id: str, start_date: str | date, days: int = 14) -> list[dict]:
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 60:
            raise ValueError("days must be an integer between 1 and 60.")
        start_day = self._date(start_date)
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            settings = self.get_settings()
            service = self._service(settings, service_id)
            appointments = self._appointments.read().get("appointments", [])
            return self._slots(settings, service, appointments, start_day, days)

    def create_booking(
        self, follower_id: str, service_id: str, start: str, name: str, phone: str,
    ) -> dict:
        follower = _text(str(follower_id or "").strip(), "follower id", 160)
        contact_name = _text(name, "contact name", 100)
        contact_phone = _text(phone, "phone", 32)
        if not _PHONE.fullmatch(contact_phone):
            raise ValueError("Phone must contain 6 to 32 digits or common phone punctuation.")
        slot_start = self._datetime(start)
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            settings = self.get_settings()
            service = self._service(settings, service_id)
            appointments = self._read_appointments()
            slots = self._slots(settings, service, appointments, slot_start.date(), 1)
            slot = next((item for item in slots if item["start"] == slot_start.isoformat(timespec="minutes")), None)
            if slot is None:
                raise ValueError("That appointment slot is no longer available.")
            if any(
                item.get("follower_id") == follower
                and item.get("service_id") == service_id
                and item.get("start") == slot["start"]
                and item.get("status") in {"pending", "confirmed"}
                for item in appointments
            ):
                raise ValueError("You already have this appointment.")
            booking = {
                "id": uuid.uuid4().hex,
                "code": self._new_booking_code({
                    item.get("code") for item in appointments if item.get("code")
                }),
                "follower_id": follower,
                "service_id": service["id"],
                "service_name": service["name"],
                "start": slot["start"],
                "end": slot["end"],
                "name": contact_name,
                "phone": contact_phone,
                "status": "pending",
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
            appointments.append(booking)
            self._appointments.write({"appointments": appointments})
            return dict(booking)

    def list_appointments(self, status: str | None = None) -> list[dict]:
        if status is not None and status not in {"pending", "confirmed", "cancelled"}:
            raise ValueError("status must be pending, confirmed, or cancelled.")
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            appointments = self._read_appointments()
            if status:
                appointments = [item for item in appointments if item.get("status") == status]
            return sorted(
                (dict(item) for item in appointments),
                key=lambda item: (item.get("start", ""), item.get("created_at", "")),
            )

    def customer_appointments(self, follower_id: str) -> list[dict]:
        follower = str(follower_id or "").strip()
        return [
            appointment
            for appointment in self.list_appointments()
            if appointment.get("follower_id") == follower
        ]

    def cancel_customer_booking(self, follower_id: str, code: str) -> dict | None:
        follower = str(follower_id or "").strip()
        booking_code = str(code or "").strip().upper()
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            appointments = self._read_appointments()
            appointment = next(
                (
                    item for item in appointments
                    if item.get("follower_id") == follower and item.get("code") == booking_code
                ),
                None,
            )
            if appointment is None:
                return None
            if appointment.get("status") != "cancelled":
                appointment["status"] = "cancelled"
                appointment["cancelled_at"] = datetime.now().isoformat(timespec="seconds")
                self._appointments.write({"appointments": appointments})
            return dict(appointment)

    def cancel_booking(self, appointment_id: str) -> dict:
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            appointments = self._read_appointments()
            for appointment in appointments:
                if appointment.get("id") != appointment_id:
                    continue
                if appointment.get("status") != "cancelled":
                    appointment["status"] = "cancelled"
                    appointment["cancelled_at"] = datetime.now().isoformat(timespec="seconds")
                    self._appointments.write({"appointments": appointments})
                return dict(appointment)
        raise KeyError(appointment_id)

    def confirm_booking(self, appointment_id: str) -> dict:
        with self._lock, _exclusive_file_lock(self._transaction_lock):
            appointments = self._read_appointments()
            for appointment in appointments:
                if appointment.get("id") != appointment_id:
                    continue
                if appointment.get("status") == "cancelled":
                    raise ValueError("A cancelled appointment cannot be confirmed.")
                if appointment.get("status") == "pending":
                    appointment["status"] = "confirmed"
                    appointment["confirmed_at"] = datetime.now().isoformat(timespec="seconds")
                    self._appointments.write({"appointments": appointments})
                return dict(appointment)
        raise KeyError(appointment_id)

    def confirmation_text(self, booking: dict) -> str:
        settings = self.get_settings()
        start = self._datetime(booking["start"])
        message = settings["confirmation_template"].format(
            service=booking.get("service_name", ""),
            date=start.date().isoformat(),
            time=start.strftime("%H:%M"),
            name=booking.get("name", ""),
            phone=booking.get("phone", ""),
        )
        return (
            f"{message}\n预约编号：{booking['code']}\n当前状态：等待商家确认。\n"
            f"发送「我的预约」查看状态，发送「取消 {booking['code']}」取消。"
        )

    def _read_appointments(self) -> list[dict]:
        appointments = self._appointments.read().get("appointments", [])
        used_codes = {item.get("code") for item in appointments if item.get("code")}
        changed = False
        for appointment in appointments:
            if appointment.get("code"):
                continue
            appointment["code"] = self._new_booking_code(used_codes)
            used_codes.add(appointment["code"])
            changed = True
        if changed:
            self._appointments.write({"appointments": appointments})
        return appointments

    @staticmethod
    def _new_booking_code(used_codes: set[str]) -> str:
        code = uuid.uuid4().hex[:8].upper()
        while code in used_codes:
            code = uuid.uuid4().hex[:8].upper()
        return code

    @staticmethod
    def _date(value: str | date) -> date:
        if isinstance(value, datetime):
            raise ValueError("start_date must be a date, not a datetime.")
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value))
        except ValueError as exc:
            raise ValueError("start_date must use YYYY-MM-DD format.") from exc

    @staticmethod
    def _datetime(value: str) -> datetime:
        if not isinstance(value, str):
            raise ValueError("Appointment start must use YYYY-MM-DDTHH:MM format.")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Appointment start must use YYYY-MM-DDTHH:MM format.") from exc
        if parsed.tzinfo is not None or parsed.second or parsed.microsecond:
            raise ValueError("Appointment start must use local YYYY-MM-DDTHH:MM time.")
        return parsed

    @staticmethod
    def _service(settings: dict, service_id: str) -> dict:
        service = next((item for item in settings["services"] if item["id"] == service_id), None)
        if service is None or not service["active"]:
            raise ValueError("That service is not currently available.")
        return service

    @staticmethod
    def _slots(settings: dict, service: dict, appointments: list[dict], start_day: date, days: int) -> list[dict]:
        capacity = settings["slot_capacity"]
        blackouts = set(settings["blackout_dates"])
        duration = timedelta(minutes=service["duration_minutes"])
        now = datetime.now()
        slots = []
        for offset in range(days):
            day = start_day + timedelta(days=offset)
            if day.isoformat() in blackouts:
                continue
            intervals = settings["weekly_availability"][_WEEKDAYS[day.weekday()]]
            for interval in intervals:
                cursor = datetime.combine(day, time.fromisoformat(interval["start"]))
                end = datetime.combine(day, time.fromisoformat(interval["end"]))
                while cursor + duration <= end:
                    slot_end = cursor + duration
                    start_text = cursor.isoformat(timespec="minutes")
                    end_text = slot_end.isoformat(timespec="minutes")
                    occupied = sum(
                        1 for item in appointments
                        if item.get("service_id") == service["id"]
                        and item.get("start") == start_text
                        and item.get("status") in {"pending", "confirmed"}
                    )
                    if cursor > now and occupied < capacity:
                        slots.append({
                            "service_id": service["id"],
                            "start": start_text,
                            "end": end_text,
                            "remaining": capacity - occupied,
                        })
                    cursor = slot_end
        return slots
