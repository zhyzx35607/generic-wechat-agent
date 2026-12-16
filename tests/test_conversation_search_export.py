import json

import pytest

from generic_wechat_agent.conversation_search.export import serialize_search_results


def _result():
    return {
        "conversation_id": "conversation-1",
        "follower_id": "wx-alice",
        "contact_name": "Alice",
        "platform": "公众号",
        "status": "active",
        "message_index": 2,
        "sender": "Alice",
        "role": "customer",
        "text": "请问营业时间？",
        "created_at": "2026-12-09T10:02:00+08:00",
        "snippet": "请问营业时间？",
        "before": [
            {
                "message_index": 1,
                "role": "operator",
                "operator": "小林",
                "text": "您好",
                "created_at": "2026-12-09T10:01:00+08:00",
            }
        ],
        "after": [
            {
                "message_index": 3,
                "role": "operator",
                "operator": "小林",
                "text": "营业时间是九点到六点",
                "created_at": "2026-12-09T10:03:00+08:00",
            }
        ],
    }


def test_json_export_preserves_results_and_before_after_context():
    result = _result()

    exported = serialize_search_results([result], "json")

    assert json.loads(exported) == [result]
    assert '\n    "before"' in exported
    assert '\n    "after"' in exported


def test_markdown_export_includes_chinese_metadata_hit_and_context():
    exported = serialize_search_results([_result()], "markdown")

    assert "# 微信会话搜索结果" in exported
    assert "时间：2026-12-09T10:02:00+08:00" in exported
    assert "发送者：Alice" in exported
    assert "会话 ID：conversation-1" in exported
    assert "联系人姓名：Alice" in exported
    assert "请问营业时间？" in exported
    assert "前文消息 1" in exported and "您好" in exported
    assert "后文消息 1" in exported and "营业时间是九点到六点" in exported
    assert "发送者：小林" in exported


def test_markdown_export_handles_empty_results_and_rejects_unknown_format():
    assert "没有找到匹配消息" in serialize_search_results([], "markdown")

    with pytest.raises(ValueError, match="markdown 或 json"):
        serialize_search_results([], "csv")


def test_markdown_context_uses_customer_and_operator_fallback_senders():
    result = {
        "text": "匹配消息",
        "follower_id": "wx-alice",
        "before": [{"role": "customer", "text": "客户前文"}],
        "after": [{"role": "operator", "text": "客服后文"}],
    }

    exported = serialize_search_results([result], "markdown")

    assert "发送者：wx-alice" in exported
    assert "发送者：客服" in exported
