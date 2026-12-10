from generic_wechat_agent.service_inbox import ServiceInboxStore


def test_pin_and_unread_states_filter_and_persist_with_service_conversations(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    first = inbox.request_handoff("openid-1", "需要跟进", "message-1", 1_700_000_000)
    second = inbox.request_handoff("openid-2", "普通咨询", "message-2", 1_700_000_010)

    inbox.set_pinned(first["id"], True)
    inbox.set_unread(first["id"], False)
    inbox.set_unread(second["id"], True)

    reopened = ServiceInboxStore(tmp_path)
    assert reopened.list_conversations()[0]["id"] == first["id"]
    assert [row["id"] for row in reopened.list_conversations(unread=True)] == [second["id"]]
    assert reopened.unread_count() == 1
    assert reopened.get_conversation(first["id"])["pinned"] is True
    assert reopened.get_conversation(first["id"])["unread"] is False

    reopened.set_pinned(first["id"], False)
    assert reopened.list_conversations(pinned=False)[0]["id"] == second["id"]

