from datetime import datetime, timedelta, timezone

import pytest

from generic_wechat_agent.service_inbox import ServiceInboxStore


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
