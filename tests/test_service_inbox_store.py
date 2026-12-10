from datetime import datetime, timedelta, timezone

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
