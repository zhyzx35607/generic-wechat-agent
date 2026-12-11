from generic_wechat_agent.scheduled_messages import ScheduledMessageStore


def test_scheduled_messages_can_be_edited_cancelled_and_dispatched(tmp_path):
    now = [1_000.0]
    sent = []

    def send(follower_id, text, message):
        sent.append((follower_id, text, message["conversation_id"]))
        if text == "窗口已过期":
            return {"errcode": 45015, "errmsg": "发送时间已超出客服窗口。"}
        return {"errcode": 0}

    store = ScheduledMessageStore(tmp_path, send, clock=lambda: now[0])
    edited = store.create(
        "conversation-1", "旧内容", 1_002.0,
        follower_id="openid-1", recipient_name="客户甲",
    )
    store.update(edited["id"], text="修改后的内容", send_at=1_003.0)
    cancelled = store.create(
        "conversation-2", "取消内容", 1_010.0, follower_id="openid-2",
    )
    store.cancel(cancelled["id"])
    failed = store.create(
        "conversation-3", "窗口已过期", 1_004.0, follower_id="openid-3",
    )

    now[0] = 1_003.0
    assert store.dispatch_due() == 1
    sent_message = store.get(edited["id"])
    assert sent_message["status"] == "sent"
    assert sent_message["result"]["status"] == "sent"
    assert sent == [("openid-1", "修改后的内容", "conversation-1")]

    now[0] = 1_004.0
    assert store.dispatch_due() == 1
    failed_message = store.get(failed["id"])
    assert failed_message["status"] == "failed"
    assert "客服窗口" in failed_message["result"]["error"]
    assert store.get(cancelled["id"])["status"] == "cancelled"
    assert [item["id"] for item in store.list_messages("conversation-1")] == [edited["id"]]

    interrupted = store.create(
        "conversation-4", "中断的发送", 1_020.0, follower_id="openid-4",
    )
    store._store.update(lambda state: state["messages"][-1].update({"status": "sending"}))
    restarted = ScheduledMessageStore(tmp_path, send, clock=lambda: now[0])
    recovered = restarted.get(interrupted["id"])
    assert recovered["status"] == "failed"
    assert "结果无法确认" in recovered["result"]["error"]
