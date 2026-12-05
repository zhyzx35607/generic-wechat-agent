from generic_wechat_agent.appointment_booking.callback import AppointmentConversation
from generic_wechat_agent.appointment_booking.store import AppointmentBookingStore


def test_callback_guides_follower_from_service_to_owner_confirmed_appointment(tmp_path):
    store = AppointmentBookingStore(tmp_path)
    store.update_settings(
        {
            "services": [
                {
                    "id": "consultation",
                    "name": "咨询服务",
                    "description": "",
                    "duration_minutes": 60,
                    "active": True,
                }
            ],
            "weekly_availability": {
                weekday: [{"start": "09:00", "end": "10:00"}]
                for weekday in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
            },
            "blackout_dates": [],
            "slot_capacity": 1,
            "confirmation_template": "预约申请已提交：{service}，{date} {time}。联系人 {name}，电话 {phone}。",
        }
    )

    conversation = AppointmentConversation(store)
    assert conversation.respond("follower-1", "随便聊聊") is None
    assert "1. 咨询服务" in conversation.respond("follower-1", "预约")

    # Recreate the handler between messages to exercise persisted follower state.
    conversation = AppointmentConversation(store)
    slots = conversation.respond("follower-1", "1")
    assert "09:00" in slots and "1." in slots
    assert "姓名和联系电话" in AppointmentConversation(store).respond("follower-1", "1")

    confirmation = AppointmentConversation(store).respond("follower-1", "张三 13800138000")
    assert "等待商家确认" in confirmation
    assert "发送「我的预约」" in confirmation
    assert "发送「取消 " in confirmation
    appointments = store.list_appointments()
    assert len(appointments) == 1
    assert appointments[0]["start"].replace("T", " ") in confirmation
    assert appointments[0]["status"] == "pending"
    assert appointments[0]["name"] == "张三"
    assert appointments[0]["phone"] == "13800138000"
    assert appointments[0]["code"] in confirmation

    code = appointments[0]["code"]
    lookup = AppointmentConversation(store).respond("follower-1", "我的预约")
    assert code in lookup and "待商家确认" in lookup
    assert "没有找到" in AppointmentConversation(store).respond("follower-2", f"查询预约 {code}")

    confirmed = store.confirm_booking(appointments[0]["id"])
    assert confirmed["status"] == "confirmed"
    lookup = AppointmentConversation(store).respond("follower-1", "我的预约")
    assert code in lookup and "已确认" in lookup

    cancellation = AppointmentConversation(store).respond("follower-1", f"取消 {code}")
    assert "已取消预约" in cancellation
    assert store.list_appointments()[0]["status"] == "cancelled"
