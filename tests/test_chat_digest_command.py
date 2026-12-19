from types import SimpleNamespace

import pytest

from G4W.memory.conversation import ConversationStore
from G4W.wechat.commands import CommandRouter, help_text


def make_router(tmp_path):
    conversations = ConversationStore(tmp_path / "conversations", tmp_path / "memory")
    binding = conversations.bind("account-a", "sender-a", "context-a")
    router = CommandRouter(SimpleNamespace(conversations=conversations))
    return router, conversations, {
        **binding,
        "accountId": "account-a",
        "senderId": "sender-a",
        "groupId": "",
    }


def append_message(
    conversations,
    text,
    timestamp="2026-12-17T03:00:00+08:00",
    account_id="account-a",
    sender_id="sender-a",
    group_id="",
    role="User",
):
    return conversations.append(
        sender_id,
        role,
        text,
        timestamp,
        message_id=f"{account_id}-{sender_id}-{group_id}-{timestamp}-{text}",
        account_id=account_id,
        group_id=group_id,
    )


def test_command_summarizes_only_messages_in_the_current_binding_scope(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(
        conversations,
        "主题：当前客户门户。决定：周五上线。待办：整理上线清单。负责人：林晓。期限：2026-12-20。",
    )
    append_message(conversations, "主题：其他账号私聊。", account_id="account-b")
    append_message(conversations, "主题：其他发送者私聊。", sender_id="sender-b")
    append_message(conversations, "主题：群聊记录。", group_id="group-a")
    append_message(conversations, "主题：没有归属的历史。", account_id="", sender_id="sender-a")

    reply = router.execute(binding, "/对话整理")

    assert "当前客户门户" in reply
    assert "周五上线" in reply
    assert "整理上线清单" in reply
    assert "林晓" in reply
    assert "2026-12-20" in reply
    for excluded in ("其他账号私聊", "其他发送者私聊", "群聊记录", "没有归属的历史"):
        assert excluded not in reply


def test_command_defaults_to_the_latest_fifty_messages(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "主题：最早的边界消息。", "2026-12-01T00:00:00+08:00")
    for index in range(1, 51):
        append_message(
            conversations,
            f"主题：保留的对话 {index}。",
            f"2026-12-01T00:{index:02}:00+08:00",
        )

    reply = router.execute(binding, "/对话整理")

    assert "最早的边界消息" not in reply
    assert "保留的对话 50" in reply


def test_command_accepts_recent_count_arguments(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "主题：前一条讨论。", "2026-12-17T03:00:00+08:00")
    append_message(conversations, "主题：最近一条讨论。", "2026-12-17T03:01:00+08:00")

    reply = router.execute(binding, "/对话整理 最近1条")

    assert "最近一条讨论" in reply
    assert "前一条讨论" not in reply


def test_command_filters_single_day_inclusive_of_shanghai_day_boundaries(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "主题：上海日期前。", "2026-12-16T15:59:59+00:00")
    append_message(conversations, "主题：上海日期开始。", "2026-12-16T16:00:00+00:00")
    append_message(conversations, "主题：上海日期结束。", "2026-12-17T15:59:59+00:00")
    append_message(conversations, "主题：上海日期后。", "2026-12-17T16:00:00+00:00")

    reply = router.execute(binding, "/对话整理 2026-12-17")

    assert "上海日期开始" in reply
    assert "上海日期结束" in reply
    assert "上海日期前" not in reply
    assert "上海日期后" not in reply


def test_command_filters_inclusive_date_ranges(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "主题：范围前一天。", "2026-12-16T15:59:59+00:00")
    append_message(conversations, "主题：范围第一天。", "2026-12-16T16:00:00+00:00")
    append_message(conversations, "主题：范围最后一天。", "2026-12-18T15:59:59+00:00")
    append_message(conversations, "主题：范围后一天。", "2026-12-18T16:00:00+00:00")

    reply = router.execute(binding, "/对话整理 2026-12-17 2026-12-18")

    assert "范围第一天" in reply
    assert "范围最后一天" in reply
    assert "范围前一天" not in reply
    assert "范围后一天" not in reply


@pytest.mark.parametrize(
    "arguments",
    [
        "最近0条",
        "最近201条",
        "最近-1条",
        "最近abc条",
        "2026-2-03",
        "2026-02-30",
        "2026-12-18 2026-12-17",
        "2026-12-17 extra",
        "2026-12-17 2026-12-18 2026-12-19",
    ],
)
def test_command_explains_invalid_arguments(tmp_path, arguments):
    router, _, binding = make_router(tmp_path)

    reply = router.execute(binding, f"/对话整理 {arguments}")

    assert "无法整理当前对话" in reply
    assert len(reply) > len("无法整理当前对话：")


def test_command_explains_when_no_messages_match(tmp_path):
    router, _, binding = make_router(tmp_path)

    reply = router.execute(binding, "/对话整理 2026-12-17")

    assert "没有可整理" in reply or "没有已记录" in reply


def test_search_command_limits_results_to_current_session_user_messages(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    router.service.controller = SimpleNamespace(identity_profile=lambda _sender: {"userName": "小林"})
    append_message(conversations, "较早的关键词消息。", "2026-12-17T10:00:00+08:00")
    append_message(
        conversations,
        ("前置内容" * 30) + "\n关键词\n" + ("后续内容" * 30),
        "2026-12-17T12:00:00+08:00",
    )
    append_message(
        conversations,
        "助手说过关键词，但不应纳入查找。",
        "2026-12-17T13:00:00+08:00",
        role="Assistant",
    )
    append_message(conversations, "其他账号的关键词消息。", account_id="account-b")
    append_message(conversations, "其他发送者的关键词消息。", sender_id="sender-b")
    append_message(conversations, "其他群聊的关键词消息。", group_id="group-a")

    reply = router.execute(binding, "/查找 关键词")

    assert "匹配消息：2 条" in reply
    assert "[2026-12-17 12:00:00]" in reply
    assert "[2026-12-17 10:00:00] 小林：较早的关键词消息。" in reply
    assert "仅检索机器人已接收并仍保留的当前会话用户消息" in reply
    assert reply.index("[2026-12-17 12:00:00]") < reply.index("[2026-12-17 10:00:00]")
    snippets = [line.split("：", maxsplit=1)[1] for line in reply.splitlines() if line.startswith("[")]
    assert len(snippets[0]) == 140
    assert "关键词" in snippets[0]
    assert all("\n" not in snippet for snippet in snippets)
    for excluded in ("助手说过", "其他账号", "其他发送者", "其他群聊"):
        assert excluded not in reply

    repeated_reply = router.execute(binding, "/查找 关键词")
    assert "匹配消息：2 条" in repeated_reply
    assert "/查找 关键词" not in repeated_reply


def test_search_command_limits_results_to_current_group_scope(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    group_binding = {**binding, "groupId": "group-a"}
    append_message(
        conversations,
        "当前群里的关键词消息。",
        "2026-12-17T10:00:00+08:00",
        group_id="group-a",
    )
    append_message(
        conversations,
        "另一个群里的关键词消息。",
        "2026-12-17T11:00:00+08:00",
        group_id="group-b",
    )
    append_message(
        conversations,
        "私聊里的关键词消息。",
        "2026-12-17T12:00:00+08:00",
    )
    append_message(
        conversations,
        "其他账号在当前群的关键词消息。",
        "2026-12-17T13:00:00+08:00",
        account_id="account-b",
        group_id="group-a",
    )
    append_message(
        conversations,
        "助手在当前群说过关键词，但不应纳入查找。",
        "2026-12-17T14:00:00+08:00",
        group_id="group-a",
        role="Assistant",
    )

    reply = router.execute(group_binding, "/查找 关键词")

    assert "匹配消息：1 条" in reply
    assert "当前群里的关键词消息" in reply
    for excluded in ("另一个群", "私聊里", "其他账号", "助手在当前群"):
        assert excluded not in reply


def test_search_command_explains_no_matches_and_invalid_usage(tmp_path):
    router, _, binding = make_router(tmp_path)

    reply = router.execute(binding, "/查找 不存在")
    assert "没有找到包含关键词「不存在」的用户消息" in reply
    assert "不会读取其他会话或补取微信历史" not in reply
    assert "仅检索机器人已接收并仍保留的当前会话用户消息" in reply
    assert router.execute(binding, "/查找   ") == "用法：/查找 <关键词>"


def test_search_command_warns_when_current_history_is_unavailable():
    router = CommandRouter(SimpleNamespace())
    binding = {"accountId": "account-a", "senderId": "sender-a", "groupId": ""}

    reply = router.execute(binding, "/查找 关键词")

    assert "当前会话历史记录暂不可用" in reply
    assert "不会读取其他会话或补取微信历史" in reply


def test_command_is_listed_in_help_without_removing_translation_help():
    help_message = help_text()

    assert "/对话整理" in help_message
    assert "/查找 <关键词>" in help_message
    assert "/翻译 <目标语言> [原文]" in help_message
