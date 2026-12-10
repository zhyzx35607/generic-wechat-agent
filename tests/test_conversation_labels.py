from generic_wechat_agent.conversation_labels import ConversationLabelStore


def test_labels_can_be_managed_assigned_filtered_and_reloaded(tmp_path):
    labels = ConversationLabelStore(tmp_path)
    follow_up = labels.create_label("待跟进")
    resolved = labels.create_label("已解决", "#16a34a")
    labels.update_label(follow_up["id"], name="待处理", color="#2563eb")
    labels.assign_label("conversation-1", follow_up["id"])
    labels.assign_label("conversation-2", resolved["id"])
    rows = [{"id": "conversation-1"}, {"id": "conversation-2"}]

    reloaded = ConversationLabelStore(tmp_path)
    assert reloaded.labels_for_conversation("conversation-1")[0]["name"] == "待处理"
    assert reloaded.filter_conversations(rows, follow_up["id"]) == [rows[0]]
    assert reloaded.remove_label("conversation-1", follow_up["id"]) == []
    reloaded.delete_label(resolved["id"])
    saved_labels = reloaded.list_labels()
    assert len(saved_labels) == 1
    assert (saved_labels[0]["name"], saved_labels[0]["color"]) == ("待处理", "#2563eb")
