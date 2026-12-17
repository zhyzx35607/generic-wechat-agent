import json
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest

from generic_wechat_agent.service_inbox import ServiceInboxStore


def _stored_conversation(identifier, status, customer_at, last_message_at, operator_messages=()):
    messages = [{
        "role": "customer",
        "text": "请帮忙处理",
        "created_at": customer_at,
    }]
    messages.extend(operator_messages)
    return {
        "id": identifier,
        "status": status,
        "messages": messages,
        "last_message_at": last_message_at,
        "updated_at": last_message_at,
    }


def test_inbox_handoff_claim_reply_and_finish(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    first = inbox.request_handoff("openid-1", "转人工", "msg-1", 1_700_000_000, "gh-account")
    duplicate = inbox.request_handoff("openid-1", "转人工", "msg-1", 1_700_000_000, "gh-account")
    assert duplicate["id"] == first["id"]
    assert len(first["messages"]) == 1
    assert first["status"] == "pending"

    follow_up = inbox.append_customer_message(
        "openid-1", "请问订单何时发货？", "msg-2", 1_700_000_010, "gh-account",
    )
    assert len(follow_up["messages"]) == 2
    claimed = inbox.claim(first["id"], "小李")
    assert claimed["status"] == "active"
    inbox.update_reply_availability(first["id"], True, "仍在客服消息时限内。", "微信公众号客服", 172800)
    inbox.record_sent_reply(first["id"], "小李", "明天发货。", "微信公众号客服", "platform-123")

    finished = inbox.finish(first["id"])
    assert finished["status"] == "closed"
    assert finished["messages"][-1]["delivery_status"] == "sent"
    assert finished["reply_availability"]["available"] is True
    assert inbox.append_customer_message("openid-1", "谢谢", "msg-3", platform="gh-account") is None
    assert inbox.list_conversations("closed")[0]["id"] == first["id"]


def test_sent_operator_reply_clears_unanswered_wait(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    now = datetime.now(timezone.utc)
    customer_at = now - timedelta(hours=3)
    reply_at = now - timedelta(hours=1)
    conversation = inbox.request_handoff(
        "openid-replied", "转人工", occurred_at=customer_at.timestamp(),
    )
    inbox.claim(conversation["id"], "小李")
    inbox.record_sent_reply(
        conversation["id"], "小李", "已处理。", "微信公众号客服",
        sent_at=reply_at.timestamp(),
    )

    listed = inbox.list_conversations(status="active")[0]

    assert listed["unanswered_since"] is None
    assert listed["unanswered_seconds"] is None


def test_new_customer_message_restarts_wait_after_sent_reply(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    first_customer_at = now - timedelta(hours=5)
    reply_at = now - timedelta(hours=4)
    latest_customer_at = now - timedelta(hours=2)
    conversation = inbox.request_handoff(
        "openid-followup", "最初的问题", occurred_at=first_customer_at.timestamp(),
    )
    inbox.claim(conversation["id"], "小李")
    inbox.record_sent_reply(
        conversation["id"], "小李", "请问还有什么需要？", "微信公众号客服",
        sent_at=reply_at.timestamp(),
    )
    inbox.append_customer_message(
        "openid-followup", "还有一个问题", occurred_at=latest_customer_at.timestamp(),
    )

    listed = inbox.list_conversations(status="active")[0]

    assert listed["unanswered_since"] == latest_customer_at.isoformat()
    assert listed["unanswered_seconds"] >= 2 * 3600 - 1


def test_failed_operator_reply_does_not_clear_unanswered_wait(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    customer_at = (now - timedelta(hours=3)).isoformat()
    inbox._store.write({
        "conversations": [_stored_conversation(
            "failed-reply", "active", customer_at, customer_at,
            operator_messages=[{
                "role": "operator",
                "text": "尝试回复",
                "created_at": (now - timedelta(hours=1)).isoformat(),
                "delivery_status": "failed",
            }],
        )],
        "message_ids": {},
    })

    listed = inbox.list_conversations(status="active")[0]

    assert listed["unanswered_since"] == customer_at
    assert listed["unanswered_seconds"] >= 3 * 3600 - 1


def test_unanswered_sort_threshold_and_limit_apply_before_truncation(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    def timestamp_ago(hours):
        return (now - timedelta(hours=hours)).isoformat()

    inbox._store.write({
        "conversations": [
            _stored_conversation("oldest", "pending", timestamp_ago(7), timestamp_ago(8)),
            _stored_conversation("middle", "active", timestamp_ago(5), timestamp_ago(4)),
            _stored_conversation("recent", "pending", timestamp_ago(1), timestamp_ago(1)),
            _stored_conversation("closed", "closed", timestamp_ago(10), now.isoformat()),
            _stored_conversation(
                "replied", "active", timestamp_ago(9), timestamp_ago(8),
                operator_messages=[{
                    "role": "operator",
                    "text": "已回复",
                    "created_at": timestamp_ago(8),
                    "delivery_status": "sent",
                }],
            ),
        ],
        "message_ids": {},
    })

    activity_filtered = inbox.list_conversations(unanswered_over_hours=3, limit=1)
    oldest_waiting = inbox.list_conversations(sort_by="unanswered", limit=1)
    closed = next(item for item in inbox.list_conversations() if item["id"] == "closed")

    assert [item["id"] for item in activity_filtered] == ["middle"]
    assert [item["id"] for item in oldest_waiting] == ["oldest"]
    assert oldest_waiting[0]["unanswered_seconds"] >= 7 * 3600 - 1
    assert closed["unanswered_since"] is None
    assert closed["unanswered_seconds"] is None


def test_invalid_unanswered_timestamps_are_returned_as_no_wait(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    inbox._store.write({
        "conversations": [_stored_conversation(
            "invalid-date", "pending", "not-a-date", "2026-01-01T00:00:00+00:00",
        )],
        "message_ids": {},
    })

    listed = inbox.list_conversations()

    assert listed[0]["unanswered_since"] is None
    assert listed[0]["unanswered_seconds"] is None


def test_follow_up_due_filters_and_hides_scheduled_pending_conversations(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    due_conversation = inbox.request_handoff(
        "openid-due", "已到期", occurred_at=now.timestamp(),
    )
    scheduled_conversation = inbox.request_handoff(
        "openid-scheduled", "未来待办", occurred_at=now.timestamp(),
    )
    without_due_conversation = inbox.request_handoff(
        "openid-no-due", "没有截止时间", occurred_at=now.timestamp(),
    )
    due_at = (now - timedelta(minutes=1)).isoformat()
    scheduled_at = (now + timedelta(days=1)).isoformat()
    inbox.update_follow_up(due_conversation["id"], follow_up_due_at=due_at)
    inbox.update_follow_up(scheduled_conversation["id"], follow_up_due_at=scheduled_at)

    due = inbox.list_conversations(follow_up_due="due")
    scheduled = inbox.list_conversations(follow_up_due="scheduled")
    pending = inbox.list_conversations(status="pending")

    assert [item["id"] for item in due] == [due_conversation["id"]]
    assert [item["id"] for item in scheduled] == [scheduled_conversation["id"]]
    assert {item["id"] for item in pending} == {
        due_conversation["id"], without_due_conversation["id"],
    }


def test_list_all_conversations_includes_more_than_the_ui_limit(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    conversations = [
        {
            "id": f"conversation-{index}",
            "status": "closed",
            "last_message_at": (start + timedelta(seconds=index)).isoformat(timespec="seconds"),
            "updated_at": "",
            "messages": [],
        }
        for index in range(1001)
    ]
    inbox._store.write({"conversations": conversations, "message_ids": {}})

    all_conversations = inbox.list_all_conversations()

    assert len(all_conversations) == 1001
    assert all_conversations[0]["id"] == "conversation-1000"
    assert all_conversations[-1]["id"] == "conversation-0"


def test_export_markdown_filters_one_conversation_and_sorts_messages(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    first = {
        "id": "conversation-1",
        "follower_id": "openid-1",
        "status": "closed",
        "messages": [
            {
                "role": "customer",
                "text": "当天结束",
                "created_at": "2026-04-02T15:59:59+00:00",
            },
            {
                "role": "operator",
                "operator": "小李",
                "text": "处理中",
                "created_at": "2026-04-02 10:00:00 Asia/Shanghai",
            },
            {
                "role": "customer",
                "text": "次日边界外",
                "created_at": "2026-04-02T16:00:00+00:00",
            },
            {
                "role": "customer",
                "text": "当天开始",
                "created_at": "2026-04-01T16:00:00+00:00",
            },
        ],
    }
    second = {
        "id": "conversation-2",
        "follower_id": "openid-2",
        "status": "closed",
        "messages": [{
            "role": "customer",
            "text": "其他会话内容",
            "created_at": "2026-04-02T03:00:00+00:00",
        }],
    }
    inbox._store.write({"conversations": [first, second], "message_ids": {}})

    exported = inbox.export_markdown("conversation-1", "2026-04-02", "2026-04-02")

    assert "客户" in exported
    assert "客服（小李）" in exported
    assert "## 2026-04-02 10:00:00 · 客服（小李）" in exported
    assert "当天开始" in exported
    assert "处理中" in exported
    assert "当天结束" in exported
    assert "次日边界外" not in exported
    assert "其他会话内容" not in exported
    assert exported.index("当天开始") < exported.index("处理中") < exported.index("当天结束")


def test_export_markdown_empty_range_returns_chinese_message(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    inbox._store.write({
        "conversations": [{
            "id": "conversation-1",
            "follower_id": "openid-1",
            "status": "closed",
            "messages": [{
                "role": "customer",
                "text": "较早的消息",
                "created_at": "2026-04-01T15:59:59+00:00",
            }],
        }],
        "message_ids": {},
    })

    exported = inbox.export_markdown("conversation-1", "2026-04-02", "2026-04-02")

    assert exported == "所选会话在指定时间范围内没有消息。"


def test_export_markdown_rejects_reversed_dates(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    inbox._store.write({
        "conversations": [{"id": "conversation-1", "messages": []}],
        "message_ids": {},
    })

    with pytest.raises(ValueError, match="开始时间不能晚于结束时间"):
        inbox.export_markdown("conversation-1", "2026-04-03", "2026-04-02")


def test_export_markdown_accepts_mapping_messages_and_mixed_timestamp_types(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    inbox.get_conversation = lambda _conversation_id: {
        "id": "conversation-1",
        "follower_id": "openid-1",
        "messages": [
            MappingProxyType({
                "role": "customer",
                "text": 123,
                "created_at": datetime(2026, 4, 2, 2, tzinfo=timezone.utc),
            }),
            MappingProxyType({
                "role": "operator",
                "operator": "小李",
                "text": " numeric timestamp ",
                "created_at": "1775095200",
            }),
            MappingProxyType({
                "role": "customer",
                "text": "invalid timestamp",
                "created_at": "not-a-time",
            }),
        ],
    }

    exported = inbox.export_markdown("conversation-1")

    assert "123" in exported
    assert "numeric timestamp" in exported
    assert "invalid timestamp" not in exported
    assert exported.index("123") < exported.index("numeric timestamp")


def test_export_jsonl_filters_message_times_and_emits_stable_records(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    inbox._store.write({
        "conversations": [
            {
                "id": "conversation-1",
                "follower_id": "openid-1",
                "platform": "gh-demo",
                "status": "closed",
                "messages": [
                    {
                        "role": "customer",
                        "text": "范围外前一条",
                        "created_at": "2026-03-31T15:59:59+00:00",
                    },
                    {
                        "role": "customer",
                        "text": "边界消息",
                        "created_at": "2026-04-01T00:00:00+08:00",
                        "message_id": "message-1",
                    },
                    {
                        "role": "operator",
                        "text": "客服回复",
                        "operator": "小李",
                        "created_at": "2026-04-02T10:00:00+08:00",
                        "platform_message_id": "platform-1",
                        "platform": "wechat-work",
                        "delivery_status": "sent",
                    },
                    {
                        "role": "customer",
                        "text": "范围外后一条",
                        "created_at": "2026-04-02T16:00:00+00:00",
                    },
                ],
            },
            {
                "id": "conversation-2",
                "follower_id": "openid-2",
                "status": "closed",
                "messages": [{
                    "role": "customer",
                    "text": "其他会话内容",
                    "created_at": "2026-04-02T03:00:00+00:00",
                }],
            },
        ],
        "message_ids": {},
    })

    exported = inbox.export_jsonl("conversation-1", "2026-04-01", "2026-04-02")
    records = [json.loads(line) for line in exported.splitlines()]

    assert [record["text"] for record in records] == ["边界消息", "客服回复"]
    assert set(records[-1]) == {
        "record_type", "schema_version", "conversation_id", "message_index", "follower_id",
        "platform", "created_at", "role", "sender", "text", "operator", "message_id",
        "platform_message_id", "delivery_status",
    }
    assert records[0]["record_type"] == "service_message"
    assert records[0]["schema_version"] == 1
    assert records[0]["conversation_id"] == "conversation-1"
    assert records[0]["follower_id"] == "openid-1"
    assert records[0]["created_at"] == "2026-03-31T16:00:00Z"
    assert records[0]["role"] == "customer"
    assert records[0]["sender"] == "openid-1"
    assert records[0]["message_id"] == "message-1"
    assert records[1]["operator"] == "小李"
    assert records[1]["sender"] == "小李"
    assert records[1]["platform_message_id"] == "platform-1"
    assert records[1]["platform"] == "wechat-work"
    assert records[1]["delivery_status"] == "sent"


def test_export_jsonl_returns_empty_string_and_rejects_invalid_ranges(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    inbox._store.write({
        "conversations": [{
            "id": "existing",
            "status": "closed",
            "messages": [{
                "role": "customer",
                "text": "较早消息",
                "created_at": "2026-04-01T00:00:00+08:00",
            }],
        }],
        "message_ids": {},
    })

    assert inbox.export_jsonl("existing", "2026-04-02", "2026-04-02") == ""
    with pytest.raises(ValueError, match="开始时间不能晚于结束时间"):
        inbox.export_jsonl("existing", "2026-04-03", "2026-04-02")
    with pytest.raises(ValueError, match="时间范围必须使用"):
        inbox.export_jsonl("existing", "not-a-time")
    with pytest.raises(KeyError, match="未找到咨询"):
        inbox.export_jsonl("missing")
