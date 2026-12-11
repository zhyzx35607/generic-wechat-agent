from generic_wechat_agent.quick_replies import QuickReplyStore


def test_named_variables_preview_and_library_persist_after_reopen(tmp_path):
    store = QuickReplyStore(tmp_path)
    category = store.create_category("售后")
    snippet = store.create_snippet(
        "进度告知", category["id"], "您好，{{称呼}}，订单 {{订单号}} 将于 {{日期}} 更新。{{称呼}}，请留意消息。",
    )

    assert QuickReplyStore.extract_placeholders(snippet["content"]) == ["称呼", "订单号", "日期"]
    partial = QuickReplyStore.fill_placeholders(
        snippet["content"], {"称呼": "林女士", "订单号": "A102"},
    )
    assert partial["content"] == "您好，林女士，订单 A102 将于 {{日期}} 更新。林女士，请留意消息。"
    assert partial["missing"] == ["日期"]
    assert partial["ready"] is False

    preview = QuickReplyStore.fill_placeholders(
        snippet["content"], {"称呼": "林女士", "订单号": "A102", "日期": "周五"},
    )
    assert preview["content"] == "您好，林女士，订单 A102 将于 周五 更新。林女士，请留意消息。"
    assert preview["ready"] is True

    reopened = QuickReplyStore(tmp_path)
    items = reopened.list_items("进度", category["id"])
    assert [item["id"] for item in items["snippets"]] == [snippet["id"]]
    assert items["categories"] == [category]
