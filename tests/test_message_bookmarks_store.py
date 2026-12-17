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


def test_bookmark_note_and_tags_can_be_updated_and_persisted(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("openid-bookmark-note", "请回电。", "note-message")
    bookmarks = BookmarkStore(tmp_path, inbox)

    created = bookmarks.create(conversation["id"], 0, ["follow-up"], "先核对订单")
    assert created["note"] == "先核对订单"

    updated = bookmarks.update(created["id"], note="  已经联系\n等待回复  ", tags=["done"])
    assert updated["note"] == "已经联系\n等待回复"
    assert updated["tags"] == ["done"]

    reopened = BookmarkStore(tmp_path, ServiceInboxStore(tmp_path))
    assert reopened.get(created["id"])["note"] == "已经联系\n等待回复"
    assert reopened.list(tags=["done"])[0]["id"] == created["id"]

    cleared = reopened.update(created["id"], note="", tags=[])
    assert cleared["note"] == ""
    assert cleared["tags"] == []


def test_bookmarks_can_be_filtered_by_conversation_sender_tags_and_message_time(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    earlier = inbox.request_handoff(
        "openid-bookmark-filter-a", "较早的消息。", "filter-message-a",
        occurred_at="2026-01-01T08:00:00+00:00",
    )
    later = inbox.request_handoff(
        "openid-bookmark-filter-b", "较晚的消息。", "filter-message-b",
        occurred_at="2026-01-02T08:00:00+00:00",
    )
    bookmarks = BookmarkStore(tmp_path, inbox)
    bookmarks.create(earlier["id"], 0, ["invoice"])
    later_bookmark = bookmarks.create(later["id"], 0, ["invoice", "urgent"])

    filtered = bookmarks.list(
        conversation_id=later["id"], sender="filter-b", tags=["invoice", "urgent"],
        start_time="2026-01-02", end_time="2026-01-02",
    )
    assert [item["id"] for item in filtered] == [later_bookmark["id"]]
    assert bookmarks.list(start_time="2026-01-03") == []


def test_bookmark_sender_filter_matches_only_the_message_sender_or_role(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("wx-alice", "客户消息。", "sender-customer")
    inbox._store.update(lambda state: state["conversations"][0].update(contact_name="Alice Chen"))
    inbox.claim(conversation["id"], "Lin")
    inbox.record_sent_reply(conversation["id"], "Lin", "客服回复。", "wechat")
    bookmarks = BookmarkStore(tmp_path, inbox)
    customer = bookmarks.create(conversation["id"], 0)
    operator = bookmarks.create(conversation["id"], 1)

    for sender in ("WX-ALICE", "alice chen", "客户", "customer"):
        assert [item["id"] for item in bookmarks.list(sender=sender)] == [customer["id"]]
    for sender in ("lin", "客服", "operator"):
        assert [item["id"] for item in bookmarks.list(sender=sender)] == [operator["id"]]


def test_bookmark_time_filter_uses_shanghai_dates_and_inclusive_exact_times(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    timestamps = [
        "2026-01-01T15:59:59Z", "2026-01-01T16:00:00Z",
        "2026-01-02T15:59:59Z", "2026-01-02T16:00:00Z",
    ]
    conversation = inbox.request_handoff(
        "wx-date-boundary", "消息 0", "boundary-0", occurred_at=timestamps[0],
    )
    for index, timestamp in enumerate(timestamps[1:], start=1):
        inbox.append_customer_message(
            "wx-date-boundary", f"消息 {index}", f"boundary-{index}", occurred_at=timestamp,
        )
    bookmarks = BookmarkStore(tmp_path, inbox)
    created = [bookmarks.create(conversation["id"], index) for index in range(len(timestamps))]

    calendar_day = bookmarks.list(start_time="2026-01-02", end_time="2026-01-02")
    assert {item["id"] for item in calendar_day} == {created[1]["id"], created[2]["id"]}
    exact_range = bookmarks.list(
        start_time="2026-01-02T00:00:00+08:00", end_time="2026-01-02T23:59:59+08:00",
    )
    assert {item["id"] for item in exact_range} == {created[1]["id"], created[2]["id"]}
    exact_point = bookmarks.list(start_time=timestamps[2], end_time=timestamps[2])
    assert [item["id"] for item in exact_point] == [created[2]["id"]]


@pytest.mark.parametrize(
    ("start_time", "end_time"),
    [
        ("not-a-date", None),
        (None, "2026-02-30"),
        ("2026-01-03", "2026-01-02"),
        ("2026-01-02T08:00:01Z", "2026-01-02T08:00:00Z"),
    ],
)
def test_bookmark_time_filter_rejects_invalid_ranges(tmp_path, start_time, end_time):
    with pytest.raises(ValueError):
        BookmarkStore(tmp_path).list(start_time=start_time, end_time=end_time)


def test_bookmark_time_filter_reads_legacy_shanghai_timestamp(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff("wx-legacy-time", "旧格式消息。")
    bookmarks = BookmarkStore(tmp_path, inbox)
    bookmark = bookmarks.create(conversation["id"], 0)
    bookmarks._store.update(lambda state: state["bookmarks"][0].update(
        message_created_at="2026-01-02 08:00:00 Asia/Shanghai",
    ))

    filtered = bookmarks.list(start_time="2026-01-02", end_time="2026-01-02")

    assert [item["id"] for item in filtered] == [bookmark["id"]]


def test_bookmark_context_returns_adjacent_source_messages_with_indices(tmp_path):
    inbox = ServiceInboxStore(tmp_path)
    conversation = inbox.request_handoff(
        "openid-bookmark-context", "第一条。", "context-message-0",
        occurred_at="2026-03-01T08:00:00+00:00",
    )
    inbox.append_customer_message(
        "openid-bookmark-context", "第二条。", "context-message-1",
        occurred_at="2026-03-01T08:01:00+00:00",
    )
    inbox.append_customer_message(
        "openid-bookmark-context", "第三条。", "context-message-2",
        occurred_at="2026-03-01T08:02:00+00:00",
    )
    bookmarks = BookmarkStore(tmp_path, inbox)
    bookmark = bookmarks.create(conversation["id"], 1, note="目标消息")

    context = bookmarks.context(bookmark["id"], window=1)

    assert context["bookmark"]["id"] == bookmark["id"]
    assert [item["index"] for item in context["messages"]] == [0, 1, 2]
    assert [item["text"] for item in context["messages"]] == ["第一条。", "第二条。", "第三条。"]
    assert [item["is_source"] for item in context["messages"]] == [False, True, False]
    assert context["has_more_before"] is False
    assert context["has_more_after"] is False

    bounded = bookmarks.context(bookmark["id"], window=0)
    assert [item["index"] for item in bounded["messages"]] == [1]
    assert bounded["messages"][0]["is_source"] is True
    with pytest.raises(ValueError):
        bookmarks.context(bookmark["id"], window=True)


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
