from datetime import datetime

from G4W.memory.conversation import ConversationStore


def test_context_reset_forgets_old_exchanges_without_deleting_transcript(tmp_path):
    conversation_root = tmp_path / "conversations"
    memory_root = tmp_path / "memory"
    store = ConversationStore(conversation_root, memory_root, recent_pairs=10)
    store.append("sender-a", "User", "old question", "2026-12-01T09:00:00+08:00")
    store.append("sender-a", "Assistant", "old answer", "2026-12-01T09:00:01+08:00")
    store.append("sender-b", "User", "other sender question", "2026-12-01T09:01:00+08:00")
    archive_before_reset = store.read_transcript("sender-a")

    reset_state = store.reset_context("sender-a")

    assert reset_state["version"] == 1
    assert reset_state["boundaryKey"]
    assert store.context_reset_path("sender-a").is_file()

    reopened = ConversationStore(conversation_root, memory_root, recent_pairs=10)
    assert reopened.recent("sender-a") == ""
    assert reopened.sync_clean_history("sender-a")["messages"] == []
    assert "old question" in reopened.read_transcript("sender-a")
    assert reopened.read_transcript("sender-a") == archive_before_reset
    assert "other sender question" in reopened.recent("sender-b")

    reopened.append("sender-a", "User", "new question", "2026-12-02T09:00:00+08:00")
    reopened.append("sender-a", "Assistant", "new answer", "2026-12-02T09:00:01+08:00")

    recent = reopened.recent("sender-a")
    clean_messages = reopened.sync_clean_history("sender-a")["messages"]
    clean_text = "\n".join(
        part["text"]
        for message in clean_messages
        for part in message["content"]
        if part.get("type") == "text"
    )
    assert "new question" in recent
    assert "new answer" in recent
    assert "old question" not in recent
    assert "old answer" not in recent
    assert "new question" in clean_text
    assert "old question" not in clean_text
    assert "old question" in reopened.read_transcript("sender-a")


def test_context_reset_keeps_later_messages_with_the_same_timestamp(tmp_path):
    store = ConversationStore(tmp_path / "conversations", tmp_path / "memory")
    stamp = "2026-12-01T09:00:00+08:00"
    store.append("sender-a", "User", "before reset", stamp)
    store.append("sender-a", "Assistant", "last before reset", stamp)

    store.reset_context("sender-a")
    store.append("sender-a", "User", "after reset", stamp)
    store.append("sender-a", "Assistant", "answer after reset", stamp)

    recent = store.recent("sender-a")
    assert "after reset" in recent
    assert "answer after reset" in recent
    assert "before reset" not in recent
    assert "last before reset" not in recent


def test_context_reset_does_not_hide_an_identical_later_block(tmp_path):
    store = ConversationStore(tmp_path / "conversations", tmp_path / "memory")
    stamp = "2026-12-01T09:00:00+08:00"
    store.append("sender-a", "User", "same message", stamp)

    store.reset_context("sender-a")
    store.append("sender-a", "User", "same message", stamp)

    assert "same message" in store.recent("sender-a")


def test_context_reset_confirmation_stays_archived_but_out_of_model_history(tmp_path):
    store = ConversationStore(tmp_path / "conversations", tmp_path / "memory")
    store.append("sender-a", "User", "重置上下文", "2026-12-01T09:00:00+08:00")

    store.reset_context("sender-a")
    store.append(
        "sender-a",
        "Assistant",
        "已重置当前微信会话的模型上下文",
        "2026-12-01T09:00:01+08:00",
        subtype="context-reset-confirmation",
    )

    assert store.sync_clean_history("sender-a")["messageCount"] == 0
    assert store.recent("sender-a") == ""
    assert "已重置当前微信会话的模型上下文" in store.read_transcript("sender-a")


def test_context_reset_on_empty_transcript_allows_later_messages(tmp_path):
    store = ConversationStore(tmp_path / "conversations", tmp_path / "memory")

    reset_state = store.reset_context("sender-a")
    same_second_stamp = datetime.strptime(
        reset_state["boundaryTimestamp"], "%Y-%m-%d %H:%M:%S"
    ).isoformat() + "+08:00"
    store.append("sender-a", "User", "first message", same_second_stamp)

    assert reset_state["boundaryKey"] == ""
    assert "first message" in store.recent("sender-a")


def test_context_reset_uses_daily_primary_transcript_source(tmp_path):
    store = ConversationStore(
        tmp_path / "conversations",
        tmp_path / "memory",
        f1_read_path="daily_primary",
    )
    store.append("sender-a", "User", "old daily question", "2026-12-01T09:00:00+08:00")
    store.append("sender-a", "Assistant", "old daily answer", "2026-12-01T09:00:01+08:00")

    store.reset_context("sender-a")
    store.append("sender-a", "User", "new daily question", "2026-12-02T09:00:00+08:00")
    store.append("sender-a", "Assistant", "new daily answer", "2026-12-02T09:00:01+08:00")

    assert "new daily question" in store.recent("sender-a")
    assert "old daily question" not in store.recent("sender-a")
    clean_text = "\n".join(
        part["text"]
        for message in store.sync_clean_history("sender-a")["messages"]
        for part in message["content"]
        if part.get("type") == "text"
    )
    assert "new daily question" in clean_text
    assert "old daily question" not in clean_text
