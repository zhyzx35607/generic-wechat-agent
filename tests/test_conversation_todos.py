import pytest

from generic_wechat_agent.conversation_todos import (
    draft_conversation_followup,
    extract_conversation_todos,
)


def test_extracts_explicit_customer_request_and_operator_commitment_with_evidence():
    messages = [
        {
            "role": "customer", "text": "麻烦明天帮我查一下订单状态，由小林负责跟进。",
            "message_id": "customer-1", "created_at": "2026-01-01T10:00:00Z",
        },
        {
            "role": "operator", "operator": "小周", "text": "我会尽快核实并回复您。",
            "platform_message_id": "operator-1", "created_at": "2026-01-01T10:01:00Z",
        },
    ]

    result = extract_conversation_todos(messages)

    assert result["notice"] == "已整理出明确待办，请核对对应消息证据。"
    assert result["items"] == [
        {
            "task": messages[0]["text"], "assignee": "小林", "time_requirement": "明天",
            "source_message_id": "customer-1", "source_text": messages[0]["text"],
            "speaker": "客户", "created_at": messages[0]["created_at"],
        },
        {
            "task": messages[1]["text"], "assignee": "", "time_requirement": "尽快",
            "source_message_id": "operator-1", "source_text": messages[1]["text"],
            "speaker": "小周", "created_at": messages[1]["created_at"],
        },
    ]


def test_ignores_non_actionable_messages_and_malformed_inputs():
    result = extract_conversation_todos([
        {"role": "customer", "text": "请问现在营业吗？"},
        {"role": "operator", "operator": "小李", "text": "好的，收到。"},
        {"role": "other", "text": "请帮我查一下订单"},
        {"role": "customer", "text": None},
        None,
        "不是消息对象",
    ])

    assert result == {"notice": "未发现明确待办。", "items": []}


def test_explicit_deadline_and_assignee_are_extracted_without_context_inference():
    result = extract_conversation_todos([
        {
            "role": "operator", "text": "我明天会联系您，安排小王负责处理退款。",
            "message_id": "legacy-id", "platform_message_id": "platform-id",
        },
        {"role": "operator", "operator": "客服甲", "text": "我会帮您查看。"},
    ])

    assert [item["time_requirement"] for item in result["items"]] == ["明天", ""]
    assert [item["assignee"] for item in result["items"]] == ["小王", ""]
    assert [item["source_message_id"] for item in result["items"]] == ["platform-id", ""]
    assert result["items"][1]["speaker"] == "客服甲"


def test_deadline_keeps_before_or_after_requirement():
    result = extract_conversation_todos([
        {"role": "customer", "text": "请小林在12月20日前提供预算表。"},
    ])

    assert result["items"][0]["time_requirement"] == "12月20日前"


def test_empty_messages_return_simplified_chinese_notice():
    assert extract_conversation_todos([]) == {"notice": "未发现明确待办。", "items": []}


def test_followup_draft_preserves_source_text_and_only_includes_explicit_fields():
    items = [
        {
            "source_text": "麻烦明天帮我查一下订单状态，由小林负责跟进。",
            "assignee": "小林",
            "time_requirement": "明天",
        },
        {
            "source_text": "请帮我查询物流信息。",
            "assignee": "",
            "time_requirement": "",
        },
    ]

    draft = draft_conversation_followup(items)

    assert items[0]["source_text"] in draft
    assert items[1]["source_text"] in draft
    assert draft.count("负责人：") == 1
    assert "负责人：小林" in draft
    assert draft.count("时间要求：") == 1
    assert "时间要求：明天" in draft
    assert "进展如何" in draft
    assert "已完成" not in draft


def test_followup_draft_rejects_empty_or_invalid_items():
    with pytest.raises(ValueError, match="至少选择"):
        draft_conversation_followup([])
    with pytest.raises(ValueError, match="原始消息"):
        draft_conversation_followup([{"source_text": "  "}])
