from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest

from generic_wechat_agent.appointment_booking import AppointmentBookingStore


def settings(*, capacity=1):
    return {
        "services": [{
            "id": "consult",
            "name": "咨询",
            "description": "",
            "duration_minutes": 30,
            "active": True,
        }],
        "weekly_availability": {
            "mon": [{"start": "09:00", "end": "10:30"}],
            "tue": [],
            "wed": [],
            "thu": [],
            "fri": [],
            "sat": [],
            "sun": [],
        },
        "blackout_dates": [],
        "slot_capacity": capacity,
        "confirmation_template": "{service} {date} {time} {name} {phone}",
    }


def test_weekly_availability_blackouts_and_capacity(tmp_path):
    store = AppointmentBookingStore(tmp_path)
    store.update_settings({
        **settings(),
        "blackout_dates": ["2030-01-07"],  # Monday
    })
    assert store.available_slots("consult", date(2030, 1, 7), days=1) == []

    store.update_settings(settings(capacity=2))
    slots = store.available_slots("consult", "2030-01-07", days=1)
    assert [slot["start"] for slot in slots] == [
        "2030-01-07T09:00", "2030-01-07T09:30", "2030-01-07T10:00",
    ]
    booking = store.create_booking("follower-1", "consult", slots[0]["start"], "Lin", "12345678")
    remaining = store.available_slots("consult", "2030-01-07", days=1)[0]["remaining"]
    assert booking["status"] == "pending"
    assert remaining == 1


def test_owner_confirmation_and_cancellation_release_capacity(tmp_path):
    store = AppointmentBookingStore(tmp_path)
    store.update_settings(settings())
    first = store.create_booking("follower-1", "consult", "2030-01-07T09:00", "Lin", "+86 12345678")
    confirmation = store.confirmation_text(first)
    assert "咨询 2030-01-07 09:00" in confirmation
    assert "等待商家确认" in confirmation
    assert first["code"] in confirmation
    assert "发送「我的预约」" in confirmation
    assert f"发送「取消 {first['code']}」" in confirmation
    assert store.available_slots("consult", "2030-01-07", days=1)[0]["start"] == "2030-01-07T09:30"

    confirmed = store.confirm_booking(first["id"])
    assert confirmed["status"] == "confirmed"
    assert store.list_appointments("confirmed")[0]["id"] == first["id"]

    cancelled = store.cancel_booking(first["id"])
    assert cancelled["status"] == "cancelled"
    assert store.list_appointments("confirmed") == []
    assert store.list_appointments("cancelled")[0]["id"] == first["id"]
    assert store.available_slots("consult", "2030-01-07", days=1)[0]["start"] == "2030-01-07T09:00"


def test_invalid_schedule_and_unavailable_booking_are_rejected(tmp_path):
    store = AppointmentBookingStore(tmp_path)
    invalid = settings()
    invalid["weekly_availability"]["mon"] = [
        {"start": "09:00", "end": "10:00"},
        {"start": "09:30", "end": "10:30"},
    ]
    with pytest.raises(ValueError, match="cannot overlap"):
        store.update_settings(invalid)

    store.update_settings(settings())
    with pytest.raises(ValueError, match="no longer available"):
        store.create_booking("follower-1", "consult", "2030-01-07T10:30", "Lin", "12345678")


def test_concurrent_customers_cannot_take_the_same_last_place(tmp_path):
    AppointmentBookingStore(tmp_path).update_settings(settings())
    start_together = Barrier(2)

    def book(follower_id):
        store = AppointmentBookingStore(tmp_path)
        start_together.wait()
        try:
            return store.create_booking(
                follower_id, "consult", "2030-01-07T09:00", follower_id, "12345678",
            )
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(book, ("follower-1", "follower-2")))

    assert sum(isinstance(result, dict) for result in results) == 1
    assert "no longer available" in next(result for result in results if isinstance(result, str))
    assert len(AppointmentBookingStore(tmp_path).list_appointments("pending")) == 1
