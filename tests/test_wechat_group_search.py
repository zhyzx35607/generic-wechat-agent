from datetime import date
from types import SimpleNamespace

import pytest

from G4W.wechat.commands import CommandRouter, help_text
from G4W.wechat.group_digest import GroupMessageStore
from G4W.wechat.group_search import create_group_search, parse_search_arguments


def _message(account_id, group_id, message_id, timestamp, text, sender_id="sender-a"):
    return {
        "accountId": account_id,
        "groupId": group_id,
        "messageId": message_id,
        "receivedAt": timestamp,
        "text": text,
        "senderId": sender_id,
    }


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ("迁移 2026-12-17", ("迁移", date(2026, 12, 17), date(2026, 12, 17))),
        (
            "项目 上线 2026-12-17 2026-12-18",
            ("项目 上线", date(2026, 12, 17), date(2026, 12, 18)),
        ),
    ],
)
def test_parse_search_arguments_accepts_keyword_and_date_ranges(arguments, expected):
    assert parse_search_arguments(arguments) == expected


@pytest.mark.parametrize(
    "arguments",
    [
        "",
        "2026-12-17",
        "迁移 2026-2-17",
        "迁移 2026-02-30",
        "迁移 2026-12-18 2026-12-17",
        "迁移 2026-12-17 2026-12-18 extra",
    ],
)
def test_parse_search_arguments_rejects_invalid_arguments(arguments):
    with pytest.raises(ValueError):
        parse_search_arguments(arguments)


def test_search_filters_account_group_keyword_and_inclusive_shanghai_dates():
    records = [
        _message("account-a", "group-a", "before", "2026-12-16T15:59:59+00:00", "迁移 前一日"),
        _message("account-a", "group-a", "start", "2026-12-16T16:00:00+00:00", "迁移 起始边界", "sender-start"),
        _message("account-a", "group-a", "end", "2026-12-18T15:59:59+00:00", "迁移 结束边界", "sender-end"),
        _message("account-a", "group-a", "after", "2026-12-18T16:00:00+00:00", "迁移 后一日"),
        _message("account-a", "group-b", "other-group", "2026-12-17T02:00:00+00:00", "迁移 其他群"),
        _message("account-b", "group-a", "other-account", "2026-12-17T02:00:00+00:00", "迁移 其他账号"),
        _message("account-a", "group-a", "other-keyword", "2026-12-17T02:00:00+00:00", "发布公告"),
    ]

    reply = create_group_search(records, "account-a", "group-a", "迁移 2026-12-17 2026-12-18")

    assert "匹配消息：2 条" in reply
    assert "[2026-12-17 00:00:00] sender-start\n迁移 起始边界" in reply
    assert "[2026-12-18 23:59:59] sender-end\n迁移 结束边界" in reply
    for excluded in ("前一日", "后一日", "其他群", "其他账号", "发布公告"):
        assert excluded not in reply


def test_search_returns_clear_no_match_message():
    reply = create_group_search([], "account-a", "group-a", "迁移 2026-12-17")

    assert "没有包含关键词「迁移」的本群已记录消息" in reply


def test_group_search_command_router_returns_copyable_results_and_checks_group(tmp_path):
    messages = GroupMessageStore(tmp_path / "group-messages.json")
    messages.record(
        "account-a", "group-a", "message-a", "sender-a",
        "2026-12-17T02:00:00+00:00", "决定：采用分阶段迁移。",
    )
    messages.record(
        "account-a", "group-b", "message-b", "sender-b",
        "2026-12-17T02:00:00+00:00", "决定：迁移延期。",
    )
    service = SimpleNamespace(
        group_messages=messages,
        conversations=SimpleNamespace(binding_key=lambda *_args: "binding-a"),
    )
    router = CommandRouter(service)
    binding = {"accountId": "account-a", "senderId": "sender-a", "groupId": "group-a"}

    reply = router.execute(binding, "/群搜 迁移 2026-12-17")

    assert "匹配消息：1 条" in reply
    assert "sender-a" in reply
    assert "2026-12-17 10:00:00" in reply
    assert "决定：采用分阶段迁移。" in reply
    assert "迁移延期" not in reply
    assert "仅群聊可用" in router.execute(binding | {"groupId": ""}, "/群搜 迁移 2026-12-17")
    assert router.execute(binding, "/群搜 nonsense").startswith("用法：/群搜")
    assert "/群搜 <关键词> YYYY-MM-DD [YYYY-MM-DD]" in help_text()
