import copy
import hashlib

from generic_wechat_agent.handoff_export import build_handoff


def test_build_handoff_includes_conversation_state_and_todo_evidence():
    conversation = {
        "id": "conversation-1",
        "follower_id": "openid-customer-1",
        "customer_name": "张三",
        "platform": "公众号",
        "status": "active",
        "assigned_to": "客服甲",
        "follow_up_status": "in_progress",
        "follow_up_assignee": "客服乙",
        "follow_up_note": "等待物流核实",
        "created_at": "2026-12-01T08:00:00Z",
        "messages": [
            {
                "role": "customer",
                "text": "麻烦明天帮我查一下订单状态，由小林负责跟进。",
                "message_id": "customer-message-1",
                "created_at": "2026-12-01T08:01:00Z",
            },
            {
                "role": "operator",
                "operator": "客服甲",
                "text": "我会尽快核实并回复您。",
                "platform_message_id": "operator-message-1",
                "created_at": "2026-12-01T08:02:00Z",
            },
        ],
    }

    result = build_handoff(conversation, redact=False)

    assert result["conversation_id"] == "conversation-1"
    assert result["redacted"] is False
    assert "openid-customer-1" in result["markdown"]
    assert "张三" in result["markdown"]
    assert "会话状态：active" in result["markdown"]
    assert "待办 1" in result["markdown"]
    assert "来源消息 ID：customer-message-1" in result["markdown"]
    assert "发言人：客户" in result["markdown"]
    assert "时间：2026-12-01T08:01:00Z" in result["markdown"]
    assert "我会尽快核实并回复您。" in result["markdown"]
    assert result["digest"] == hashlib.sha256(result["markdown"].encode("utf-8")).hexdigest()


def test_build_handoff_redacts_identity_names_and_sensitive_values_without_mutation():
    conversation = {
        "id": "a" * 32,
        "follower_id": "openid-private-customer",
        "customer_name": "张三",
        "platform": "公众号",
        "status": "active",
        "assigned_to": "王五",
        "follow_up_status": "todo",
        "follow_up_assignee": "王五",
        "follow_up_note": "张三电话 13800138000，邮箱 zhangsan@example.com",
        "messages": [
            {
                "role": "customer",
                "text": (
                    "我叫张三，麻烦明天帮我查订单。电话13800138000，邮箱 "
                    "zhangsan@example.com，身份证11010519491231002X，微信号 wxaccount88。"
                ),
                "message_id": "customer-evidence-1",
                "created_at": "2026-12-02T09:00:00Z",
            },
            {
                "role": "operator",
                "operator": "王五",
                "text": "我会尽快联系张三并回复您。",
                "platform_message_id": "operator-evidence-1",
                "created_at": "2026-12-02T09:05:00Z",
            },
        ],
    }
    original = copy.deepcopy(conversation)

    result = build_handoff(conversation)
    markdown = result["markdown"]

    assert conversation == original
    assert result["conversation_id"] == conversation["id"]
    assert result["redacted"] is True
    assert f"会话标识：{conversation['id']}" in markdown
    assert "客户标识：已脱敏" in markdown
    assert "客户姓名：已脱敏" in markdown
    assert "张三" not in markdown
    assert "王五" not in markdown
    assert "openid-private-customer" not in markdown
    assert "13800138000" not in markdown
    assert "zhangsan@example.com" not in markdown
    assert "11010519491231002X" not in markdown
    assert "wxaccount88" not in markdown
    assert "来源消息 ID：customer-evidence-1" in markdown
    assert "发言人：客户" in markdown
    assert "发言人：客服" in markdown
    assert "时间：2026-12-02T09:00:00Z" in markdown
    assert result["digest"] == hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def test_build_handoff_is_deterministic_and_reports_empty_todos():
    conversation = {
        "id": "conversation-empty",
        "status": "pending",
        "messages": [{"role": "customer", "text": "您好，请问现在营业吗？"}],
    }

    first = build_handoff(conversation)
    second = build_handoff(conversation)

    assert first == second
    assert "未发现明确待办。" in first["markdown"]


def test_build_handoff_preserves_missing_todo_values_when_redacting():
    result = build_handoff({
        "id": "conversation-missing-todo-values",
        "messages": [{
            "role": "operator",
            "text": "我会处理订单。",
            "platform_message_id": "operator-missing-values",
        }],
    })

    assert "负责人：未明确" in result["markdown"]
    assert "时间要求：未明确" in result["markdown"]
