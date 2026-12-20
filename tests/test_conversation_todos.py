from generic_wechat_agent.conversation_todos import extract_conversation_todos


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
            "task": messages[1]["text"], "assignee": "未明确", "time_requirement": "尽快",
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

    assert [item["time_requirement"] for item in result["items"]] == ["明天", "未明确"]
    assert [item["assignee"] for item in result["items"]] == ["小王", "未明确"]
    assert [item["source_message_id"] for item in result["items"]] == ["platform-id", ""]
    assert result["items"][1]["speaker"] == "客服甲"


def test_deadline_keeps_before_or_after_requirement():
    result = extract_conversation_todos([
        {"role": "customer", "text": "请小林在12月20日前提供预算表。"},
    ])

    assert result["items"][0]["time_requirement"] == "12月20日前"


def test_time_phrase_after_please_is_not_mistaken_for_assignee():
    result = extract_conversation_todos([
        {"role": "customer", "text": "麻烦帮我查询订单，请今天回复。"},
    ])

    assert result["items"][0]["assignee"] == "未明确"
    assert result["items"][0]["time_requirement"] == "今天"


def test_extracts_labeled_assignees_and_extended_date_requirements():
    result = extract_conversation_todos([
        {
            "role": "customer",
            "text": "麻烦帮我查询订单，负责人：小林，2026-12-20前回复。",
        },
        {
            "role": "operator",
            "text": "我会联系您，负责人是小周，请在2026年12月20日前处理。",
        },
        {
            "role": "operator",
            "text": "下周一下午3点前我会处理退款，小陈负责跟进。",
        },
    ])

    assert [item["assignee"] for item in result["items"]] == ["小林", "小周", "小陈"]
    assert [item["time_requirement"] for item in result["items"]] == [
        "2026-12-20前", "2026年12月20日前", "下周一下午3点前",
    ]


def test_missing_assignee_and_time_are_marked_without_cross_message_inference():
    result = extract_conversation_todos([
        {"role": "customer", "text": "麻烦帮我查询订单，负责人：小林。"},
        {"role": "operator", "text": "我会帮您查看订单。"},
    ])

    assert [item["assignee"] for item in result["items"]] == ["小林", "未明确"]
    assert [item["time_requirement"] for item in result["items"]] == ["未明确", "未明确"]
    assert result["items"][1]["source_text"] == "我会帮您查看订单。"


def test_empty_messages_return_simplified_chinese_notice():
    assert extract_conversation_todos([]) == {"notice": "未发现明确待办。", "items": []}
