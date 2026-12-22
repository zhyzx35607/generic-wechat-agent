from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from G4W.wechat.commands import CommandRouter, parse_command


def _router(tmp_path):
    records = [{"messageId": "message-a", "text": "待办：准备公告。"}]
    group_messages = SimpleNamespace(list_for_group=Mock(return_value=records))
    config = SimpleNamespace(
        state_dir=tmp_path,
        group_digest_timezone="Asia/Shanghai",
    )
    service = SimpleNamespace(
        group_messages=group_messages,
        config=config,
        conversations=SimpleNamespace(binding_key=lambda *_args: "binding-a"),
    )
    binding = {"accountId": "account-a", "groupId": "group-a", "senderId": "member-a"}
    return CommandRouter(service), binding, group_messages, records


@pytest.mark.parametrize(
    "command",
    [
        "/待办改期 2 2026-12-24 09:30",
        "待办改期 2 2026-12-24 09:30",
    ],
)
def test_todo_reschedule_command_routes_scoped_group_and_datetime(tmp_path, command):
    router, binding, group_messages, records = _router(tmp_path)

    with patch("G4W.wechat.commands.reschedule_group_todo", return_value="已改期") as reschedule:
        assert router.execute(binding, command) == "已改期"

    group_messages.list_for_group.assert_called_once_with("account-a", "group-a")
    reschedule.assert_called_once_with(
        records,
        "account-a",
        "group-a",
        2,
        "2026-12-24 09:30",
        tmp_path,
        timezone_name="Asia/Shanghai",
        message_store=group_messages,
    )


def test_bare_reschedule_parser_only_matches_the_command_head():
    assert parse_command("待办改期 2 2026-12-24") == ("待办改期", "2 2026-12-24")
    assert parse_command("请帮我待办改期 2 2026-12-24") is None


def test_todo_reschedule_command_requires_group_context_and_valid_usage(tmp_path):
    router, binding, group_messages, _records = _router(tmp_path)

    reply = router.execute(binding | {"groupId": ""}, "/待办改期 1 2026-12-24")
    assert "仅群聊可用" in reply
    group_messages.list_for_group.assert_not_called()

    reply = router.execute(binding, "待办改期 one tomorrow")
    assert reply.startswith("用法：/待办改期")
    assert "YYYY-MM-DD HH:MM[:SS]" in reply
    group_messages.list_for_group.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        "没有待办编号 9，无法改期。",
        "待办事项「准备公告」已完成，不能改期。",
        "新截止时间无效，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS] 格式。",
    ],
)
def test_todo_reschedule_returns_core_validation_errors(tmp_path, error):
    router, binding, _group_messages, _records = _router(tmp_path)

    with patch("G4W.wechat.commands.reschedule_group_todo", side_effect=ValueError(error)):
        assert router.execute(binding, "/待办改期 9 invalid-date") == error
