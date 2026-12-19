from types import SimpleNamespace

import pytest

from G4W.memory.conversation import ConversationStore
from G4W.wechat.commands import CommandRouter, SessionMarkdownExport, help_text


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


def test_session_markdown_export_defaults_to_latest_fifty_messages(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    for index in range(55):
        append_message(
            conversations,
            f"导出消息 {index}。",
            f"2026-12-17T00:{index // 60:02}:{index % 60:02}+08:00",
        )

    result = router.execute(binding, "/导出会话")

    assert isinstance(result, SessionMarkdownExport)
    assert "导出消息 4。" not in result.content
    assert "导出消息 5。" in result.content
    assert "导出消息 54。" in result.content
    assert result.content.startswith("# 当前会话记录\n")


def test_session_markdown_export_accepts_recent_count_and_isolates_scope(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    group_binding = {**binding, "groupId": "group-a"}
    append_message(conversations, "群内较早记录。", "2026-12-17T10:00:00+08:00", group_id="group-a")
    append_message(
        conversations,
        "群内最近用户消息。",
        "2026-12-17T10:01:00+08:00",
        group_id="group-a",
    )
    append_message(
        conversations,
        "群内最近助手消息。",
        "2026-12-17T10:02:00+08:00",
        group_id="group-a",
        role="Assistant",
    )
    append_message(conversations, "其他群记录。", group_id="group-b")
    append_message(conversations, "私聊记录。")
    append_message(conversations, "其他账号记录。", account_id="account-b", group_id="group-a")
    append_message(conversations, "其他发送者记录。", sender_id="sender-b", group_id="group-a")

    result = router.execute(group_binding, "/导出会话 最近2条")

    assert isinstance(result, SessionMarkdownExport)
    assert "群内较早记录" not in result.content
    assert "群内最近用户消息" in result.content
    assert "群内最近助手消息" in result.content
    for excluded in ("其他群记录", "私聊记录", "其他账号记录", "其他发送者记录"):
        assert excluded not in result.content


@pytest.mark.parametrize("arguments", ["最近0条", "最近201条", "最近-1条", "最近abc条"])
def test_session_markdown_export_rejects_out_of_bounds_or_malformed_count(tmp_path, arguments):
    router, _, binding = make_router(tmp_path)

    reply = router.execute(binding, f"/导出会话 {arguments}")

    assert reply == "用法：/导出会话 [最近N条]（N 为 1～200，默认 50）"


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


def test_search_command_filters_single_date_and_inclusive_date_range(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "昨天的目标词。", "2026-12-16T23:59:59+08:00")
    append_message(conversations, "起始日目标词。", "2026-12-17T00:00:00+08:00")
    append_message(conversations, "结束日目标词。", "2026-12-18T23:59:59+08:00")
    append_message(conversations, "次日的目标词。", "2026-12-19T00:00:00+08:00")

    single_day_reply = router.execute(binding, "/查找 目标词 2026-12-17")
    range_reply = router.execute(binding, "/查找 目标词 2026-12-17 2026-12-18")

    assert "匹配消息：1 条" in single_day_reply
    assert "日期范围：2026-12-17（北京时间）" in single_day_reply
    assert "起始日目标词" in single_day_reply
    assert "结束日目标词" not in single_day_reply
    assert "匹配消息：2 条" in range_reply
    assert "日期范围：2026-12-17 至 2026-12-18（北京时间）" in range_reply
    assert "起始日目标词" in range_reply
    assert "结束日目标词" in range_reply
    assert "昨天的目标词" not in range_reply
    assert "次日的目标词" not in range_reply


def test_search_command_limits_visible_results_and_context_numbers(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "最早的目标词。", "2026-12-17T10:00:00+08:00")
    append_message(conversations, "中间的目标词。", "2026-12-17T11:00:00+08:00")
    append_message(conversations, "最新的目标词。", "2026-12-17T12:00:00+08:00")

    reply = router.execute(binding, "/查找 目标词 最多2条")

    assert "匹配消息：3 条" in reply
    assert "最新 2 条" in reply
    assert "最新的目标词" in reply
    assert "中间的目标词" in reply
    assert "最早的目标词" not in reply
    assert "编号无效或已失效" in router.execute(binding, "/上下文 3")


def test_search_command_allows_keywords_starting_with_maximum_word(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "本周促销 最多优惠两件商品。", "2026-12-17T10:00:00+08:00")

    reply = router.execute(binding, "/查找 促销 最多优惠")

    assert "匹配消息：1 条" in reply
    assert "本周促销 最多优惠两件商品" in reply


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ("", "用法：/查找 <关键词> [YYYY-MM-DD [YYYY-MM-DD]] [最多N条]（N 为 1～10，默认 10）"),
        ("2026-12-17", "用法：/查找 <关键词> [YYYY-MM-DD [YYYY-MM-DD]] [最多N条]（N 为 1～10，默认 10）"),
        ("目标词 2026-02-30", "日期无效，请使用 YYYY-MM-DD 格式。"),
        ("目标词 2026-12-18 2026-12-17", "结束日期不能早于开始日期。"),
        ("目标词 最多0条", "结果数量需为 1～10 条。"),
        ("目标词 最多11条", "结果数量需为 1～10 条。"),
        (
            "目标词 最多两条",
            "用法：/查找 <关键词> [YYYY-MM-DD [YYYY-MM-DD]] [最多N条]（N 为 1～10，默认 10）",
        ),
    ],
)
def test_search_command_validates_date_arguments(tmp_path, arguments, expected):
    router, _, binding = make_router(tmp_path)

    assert router.execute(binding, f"/查找 {arguments}") == expected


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
    assert router.execute(binding, "/查找   ") == (
        "用法：/查找 <关键词> [YYYY-MM-DD [YYYY-MM-DD]] [最多N条]（N 为 1～10，默认 10）"
    )


def test_context_command_shows_two_messages_before_and_after_in_chronological_order(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    router.service.controller = SimpleNamespace(identity_profile=lambda _sender: {"userName": "小林"})
    append_message(conversations, "更早的用户前文。", "2026-12-17T10:00:00+08:00")
    append_message(
        conversations,
        "助手前文。",
        "2026-12-17T10:01:00+08:00",
        role="Assistant",
    )
    append_message(conversations, "命中词所在消息。", "2026-12-17T10:02:00+08:00")
    append_message(
        conversations,
        "助手后文。",
        "2026-12-17T10:03:00+08:00",
        role="Assistant",
    )
    append_message(conversations, "较晚的用户后文。", "2026-12-17T10:04:00+08:00")

    router.execute(binding, "/查找 命中词")
    reply = router.execute(binding, "/上下文 1")

    assert "当前会话查找结果 [1] 的上下文" in reply
    assert "[前文] [2026-12-17 10:00:00] 小林：更早的用户前文。" in reply
    assert "[前文] [2026-12-17 10:01:00] 助手：助手前文。" in reply
    assert "[命中] [2026-12-17 10:02:00] 小林：命中词所在消息。" in reply
    assert "[后文] [2026-12-17 10:03:00] 助手：助手后文。" in reply
    assert "[后文] [2026-12-17 10:04:00] 小林：较晚的用户后文。" in reply
    lines = [line for line in reply.splitlines() if line.startswith("[")]
    assert [line.split("]", maxsplit=1)[0] + "]" for line in lines] == [
        "[前文]",
        "[前文]",
        "[命中]",
        "[后文]",
        "[后文]",
    ]
    assert reply.index("更早的用户前文") < reply.index("助手前文")
    assert reply.index("助手前文") < reply.index("命中词所在消息")
    assert reply.index("命中词所在消息") < reply.index("助手后文")
    assert reply.index("助手后文") < reply.index("较晚的用户后文")
    assert "记录边缘" not in reply


@pytest.mark.parametrize(
    ("messages", "expected_labels"),
    [
        (
            ["边缘词在开头。", "开头之后第一条。", "开头之后第二条。"],
            ["[命中]", "[后文]", "[后文]"],
        ),
        (
            ["结尾之前第一条。", "结尾之前第二条。", "边缘词在结尾。"],
            ["[前文]", "[前文]", "[命中]"],
        ),
    ],
)
def test_context_command_handles_insufficient_history_at_boundaries(tmp_path, messages, expected_labels):
    router, conversations, binding = make_router(tmp_path)
    for index, text in enumerate(messages):
        append_message(conversations, text, f"2026-12-17T10:0{index}:00+08:00")

    router.execute(binding, "/查找 边缘词")
    reply = router.execute(binding, "/上下文 1")

    lines = [line for line in reply.splitlines() if line.startswith("[")]
    assert [line.split("]", maxsplit=1)[0] + "]" for line in lines] == expected_labels
    assert [line.split("：", maxsplit=1)[1] for line in lines] == messages
    if expected_labels[0] == "[命中]":
        assert "前文不足 2 条（仅有 0 条）" in reply
    else:
        assert "后文不足 2 条（仅有 0 条）" in reply


@pytest.mark.parametrize("arguments", ["", "0", "-1", "abc", "1 2"])
def test_context_command_explains_invalid_arguments(tmp_path, arguments):
    router, _, binding = make_router(tmp_path)

    reply = router.execute(binding, f"/上下文 {arguments}")

    assert reply == "用法：/上下文 <编号>"


def test_context_command_explains_missing_or_unknown_search_results(tmp_path):
    router, conversations, binding = make_router(tmp_path)

    assert "没有最近查找结果" in router.execute(binding, "/上下文 1")
    append_message(conversations, "旧关键词之一。", "2026-12-17T10:00:00+08:00")
    append_message(conversations, "旧关键词之二。", "2026-12-17T10:01:00+08:00")
    router.execute(binding, "/查找 旧关键词")
    router.execute(binding, "/查找 旧关键词之一")

    assert router.execute(binding, "/上下文 2") == "编号无效或已失效，请重新发送 /查找 <关键词>。"
    current_context = router.execute(binding, "/上下文 1")
    assert "[命中] [2026-12-17 10:00:00] 你：旧关键词之一。" in current_context
    assert "[后文] [2026-12-17 10:01:00] 你：旧关键词之二。" in current_context


def test_context_command_keeps_search_results_isolated_by_session_scope(tmp_path):
    router, conversations, binding = make_router(tmp_path)
    account_binding = {**binding, "accountId": "account-b"}
    sender_binding = {**binding, "senderId": "sender-b"}
    group_binding = {**binding, "groupId": "group-a"}
    append_message(conversations, "主会话唯一词。")
    append_message(conversations, "其他账号唯一词。", account_id="account-b")
    append_message(conversations, "其他发送者唯一词。", sender_id="sender-b")
    append_message(conversations, "当前群聊唯一词。", group_id="group-a")

    router.execute(binding, "/查找 唯一词")
    for isolated_binding in (account_binding, sender_binding, group_binding):
        assert "没有最近查找结果" in router.execute(isolated_binding, "/上下文 1")

    expected_messages = (
        (account_binding, "其他账号唯一词。"),
        (sender_binding, "其他发送者唯一词。"),
        (group_binding, "当前群聊唯一词。"),
    )
    for isolated_binding, expected_message in expected_messages:
        router.execute(isolated_binding, "/查找 唯一词")
        reply = router.execute(isolated_binding, "/上下文 1")
        assert expected_message in reply
        assert "主会话唯一词。" not in reply


def test_context_command_invalidates_results_when_history_order_changes(tmp_path, monkeypatch):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "较早的邻近消息。", "2026-12-17T10:00:00+08:00")
    append_message(conversations, "待查找的目标词。", "2026-12-17T10:01:00+08:00")
    append_message(conversations, "较晚的邻近消息。", "2026-12-17T10:02:00+08:00")
    router.execute(binding, "/查找 目标词")
    reordered_history = [
        {"role": "User", "text": "较晚的邻近消息。", "timestamp": "2026-12-17T10:02:00+08:00"},
        {"role": "User", "text": "待查找的目标词。", "timestamp": "2026-12-17T10:01:00+08:00"},
        {"role": "User", "text": "较早的邻近消息。", "timestamp": "2026-12-17T10:00:00+08:00"},
    ]
    monkeypatch.setattr(conversations, "chat_digest_messages", lambda *_args: reordered_history)

    reply = router.execute(binding, "/上下文 1")

    assert "会话消息已有变化，编号已失效" in reply
    assert "请重新发送 /查找" in reply
    assert "较早的邻近消息" not in reply


def test_context_command_handles_malformed_history_without_crashing(tmp_path, monkeypatch):
    router, conversations, binding = make_router(tmp_path)
    append_message(conversations, "可查找的目标词。", "2026-12-17T10:00:00+08:00")
    router.execute(binding, "/查找 目标词")
    monkeypatch.setattr(conversations, "chat_digest_messages", lambda *_args: [{"role": "User"}, None])

    reply = router.execute(binding, "/上下文 1")

    assert "当前会话历史记录暂不可用" in reply


def test_search_command_warns_when_current_history_is_unavailable():
    router = CommandRouter(SimpleNamespace())
    binding = {"accountId": "account-a", "senderId": "sender-a", "groupId": ""}

    reply = router.execute(binding, "/查找 关键词")

    assert "当前会话历史记录暂不可用" in reply
    assert "不会读取其他会话或补取微信历史" in reply


def test_command_is_listed_in_help_without_removing_translation_help():
    help_message = help_text()

    assert "/对话整理" in help_message
    assert "/查找 <关键词> [YYYY-MM-DD [YYYY-MM-DD]] [最多N条]" in help_message
    assert "/翻译 <目标语言> [原文]" in help_message
