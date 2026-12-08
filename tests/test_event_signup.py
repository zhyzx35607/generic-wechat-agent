import pytest

from generic_wechat_agent.event_signup import EventSignupConversation, EventSignupStore, KeywordConflictError


def _event(store, *, capacity=2, keyword="读书会"):
    return store.create_event({
        "name": "周末读书会",
        "event_time": "2030-01-12T19:00",
        "location": "社区活动室",
        "capacity": capacity,
        "keyword": keyword,
    })


def test_message_registration_full_cancel_releases_seat_and_checkin(tmp_path):
    store = EventSignupStore(tmp_path)
    event = _event(store)
    store.publish_event(event["id"])
    conversation = EventSignupConversation(store)

    first_reply = conversation.respond("用户甲", "读书会")
    second_reply = conversation.respond("用户乙", "读书会")
    assert "报名成功" in first_reply
    assert "签到码" in first_reply
    assert "报名成功" in second_reply
    assert "名额已满" in conversation.respond("用户丙", "读书会")

    first = store.customer_registrations("用户甲")[0]
    code = first["code"]
    assert code in first_reply
    assert "名额已释放" in conversation.respond("用户甲", f"取消报名 {code}")

    third_reply = conversation.respond("用户丙", "读书会")
    third = store.customer_registrations("用户丙")[0]
    assert "报名成功" in third_reply
    assert third["code"] in third_reply
    assert store.check_in(third["code"])["status"] == "attended"
    assert store.list_events()[0]["registered_count"] == 2
    assert store.list_events()[0]["attended_count"] == 1


def test_signup_code_is_private_and_published_keyword_conflicts_are_clear(tmp_path):
    store = EventSignupStore(tmp_path)
    event = _event(store, capacity=1)
    store.publish_event(event["id"], reserved_keywords=["资料领取"])
    registration = store.register(event["id"], "用户甲")

    with pytest.raises((KeyError, ValueError), match="属于|本人|用户"):
        store.cancel_registration(registration["code"], "用户乙")
    assert store.registration_by_code(registration["code"])["status"] == "registered"

    conflicting = _event(store, capacity=1, keyword="资料领取")
    with pytest.raises(ValueError, match="冲突"):
        store.publish_event(conflicting["id"], reserved_keywords=["资料领取"])


@pytest.mark.parametrize("keyword,source", [
    ("预约读书会", "预约功能"),
    ("取消报名 ABCD1234", "活动报名取消指令"),
    ("我的活动", "活动报名指令"),
])
def test_keywords_consumed_by_existing_commands_are_rejected(tmp_path, keyword, source):
    store = EventSignupStore(tmp_path)
    with pytest.raises(KeywordConflictError, match=source):
        _event(store, keyword=keyword)
