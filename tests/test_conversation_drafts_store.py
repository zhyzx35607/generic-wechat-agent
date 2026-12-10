from generic_wechat_agent.conversation_drafts import ConversationDraftStore


def test_drafts_persist_by_operator_and_conversation_with_edit_position(tmp_path):
    drafts = ConversationDraftStore(tmp_path)
    drafts.save("客服甲", "会话-甲", "您好，正在查询", 3, 3)
    drafts.save("客服甲", "会话-乙", "我来帮您处理", 5, 8)
    drafts.save("客服乙", "会话-甲", "另一位客服的内容", 2, 2)

    reopened = ConversationDraftStore(tmp_path)
    draft = reopened.get("客服甲", "会话-甲")
    assert draft["text"] == "您好，正在查询"
    assert (draft["selection_start"], draft["selection_end"]) == (3, 3)
    assert draft["status"] == "unsent"
    assert {item["conversation_id"] for item in reopened.list_for_operator("客服甲")} == {
        "会话-甲", "会话-乙",
    }
    assert reopened.get("客服乙", "会话-乙") is None

    assert reopened.clear("客服甲", "会话-甲") is True
    assert reopened.save("客服甲", "会话-乙", "") is None
    assert reopened.list_for_operator("客服甲") == []
    assert reopened.get("客服乙", "会话-甲")["text"] == "另一位客服的内容"
