import pytest

from generic_wechat_agent.message_bookmarks.store import BookmarkStore
from generic_wechat_agent.service_inbox import ServiceInboxStore


def test_bookmark_is_a_persistent_message_snapshot_and_duplicate_create_is_idempotent(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff(
        "openid-bookmark-store", "请帮我查订单。", "message-bookmark-store",
        occurred_at="2026-01-02T03:04:00+00:00", platform="wechat",
    )
    bookmarks = BookmarkStore(tmp_path, inbox)

    created = bookmarks.create(conversation["id"], 0, [" urgent ", "Urgent", "order"])
    duplicate = bookmarks.create(conversation["id"], 0, ["different"])

    assert duplicate["id"] == created["id"]
    assert duplicate["tags"] == ["urgent", "order"]
    assert created["conversation_id"] == conversation["id"]
    assert created["follower_id"] == "openid-bookmark-store"
    assert created["contact"] == "openid-bookmark-store"
    assert created["platform"] == "wechat"
    assert created["message_index"] == 0
    assert created["message_id"] == "message-bookmark-store"
    assert created["sender"] == "openid-bookmark-store"
    assert created["role"] == "customer"
    assert created["text"] == "请帮我查订单。"
    assert created["message_created_at"] == "2026-01-02T03:04:00+00:00"

    reopened = BookmarkStore(tmp_path, ServiceInboxStore(tmp_path))
    assert reopened.list() == [created]


def test_bookmark_tags_can_be_filtered_updated_and_deleted(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("openid-bookmark-tags", "第一条消息。", "tag-message-1")
    inbox.append_customer_message("openid-bookmark-tags", "第二条消息。", "tag-message-2")
    bookmarks = BookmarkStore(tmp_path, inbox)
    first = bookmarks.create(conversation["id"], 0, ["urgent", "invoice"])
    second = bookmarks.create(conversation["id"], 1, ["urgent"])

    assert {item["id"] for item in bookmarks.list(tag="URGENT")} == {first["id"], second["id"]}

    updated = bookmarks.update_tags(second["id"], [" archived ", "ARCHIVED"])
    assert updated["tags"] == ["archived"]
    assert [item["id"] for item in bookmarks.list(tag="invoice")] == [first["id"]]
    assert [item["id"] for item in bookmarks.list(tag="archived")] == [second["id"]]

    deleted = bookmarks.delete(first["id"])
    assert deleted["id"] == first["id"]
    assert [item["id"] for item in bookmarks.list()] == [second["id"]]
    with pytest.raises(KeyError):
        bookmarks.delete(first["id"])


def test_bookmark_without_source_message_id_omits_message_id(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("openid-bookmark-no-id", "没有平台消息标识。")
    bookmarks = BookmarkStore(tmp_path, inbox)

    created = bookmarks.create(conversation["id"], 0)

    assert "message_id" not in created
    assert created["text"] == "没有平台消息标识。"


@pytest.mark.parametrize(
    ("conversation_id", "message_index"),
    [("missing-conversation", 0), ("", 0), ("valid-conversation", 1)],
)
def test_bookmark_requires_an_existing_conversation_message(tmp_path, conversation_id, message_index):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("openid-bookmark-missing", "唯一消息。", "known-message")
    if conversation_id == "valid-conversation":
        conversation_id = conversation["id"]
    bookmarks = BookmarkStore(tmp_path, inbox)

    with pytest.raises((KeyError, ValueError)):
        bookmarks.create(conversation_id, message_index)


@pytest.mark.parametrize("message_index", [-1, True, 1.5])
def test_bookmark_rejects_invalid_message_indexes(tmp_path, message_index):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("openid-bookmark-index", "消息。", "index-message")
    bookmarks = BookmarkStore(tmp_path, inbox)

    with pytest.raises(ValueError):
        bookmarks.create(conversation["id"], message_index)
