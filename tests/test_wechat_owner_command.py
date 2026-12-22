from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from G4W.core.storage import JsonStore
from G4W.wechat.commands import CommandRouter
from G4W.wechat.group_digest import GroupMessageStore, create_group_digest


def _binding():
    return {"accountId": "account-a", "groupId": "group-a", "senderId": "requester"}


def _service(tmp_path, messages):
    return SimpleNamespace(
        group_messages=messages,
        config=SimpleNamespace(state_dir=tmp_path, group_digest_timezone="Asia/Shanghai"),
        conversations=SimpleNamespace(binding_key=lambda *_arguments: "binding-a"),
    )


def _exported_markdown(reply):
    prefix = "📄 Markdown 导出路径："
    path_line = next(line for line in reply.splitlines() if line.startswith(prefix))
    exported_path = Path(path_line.removeprefix(prefix))
    markdown = exported_path.read_text(encoding="utf-8")
    assert reply.partition(f"\n{prefix}")[0].rstrip("\n") == markdown.rstrip("\n")
    return exported_path, markdown


def test_router_passes_only_explicit_profiles_from_the_current_account_and_group(tmp_path):
    records = [
        {"accountId": "account-a", "groupId": "group-a", "senderId": member_id}
        for member_id in ("member-a", "blank-member", "invalid-member", "malformed-member")
    ] + [
        {"accountId": "account-b", "groupId": "group-a", "senderId": "other-account"},
        {"accountId": "account-a", "groupId": "group-b", "senderId": "other-group"},
    ]
    messages = SimpleNamespace(list_for_group=Mock(return_value=records))
    service = _service(tmp_path, messages)
    profiles = Mock()
    profiles.read.return_value = {
        "senders": {
            "requester": {"userName": "  请求成员  "},
            "member-a": {"userName": "群内成员"},
            "blank-member": {"userName": "  "},
            "invalid-member": {"userName": 123},
            "malformed-member": "not-a-profile",
            "other-account": {"userName": "其他账号成员"},
            "other-group": {"userName": "其他群成员"},
            "unseen-member": {"userName": "未出现成员"},
        },
    }
    identity_profile = Mock(side_effect=AssertionError("must not use global profile defaults"))
    service.controller = SimpleNamespace(profiles=profiles, identity_profile=identity_profile)
    binding = _binding() | {"senderId": " requester "}
    arguments = "2026-12-17 2026-12-18 负责人 姓名:群内成员"

    with patch("G4W.wechat.commands.create_group_digest", return_value="ok") as create_digest:
        assert CommandRouter(service).execute(binding, f"/群摘要 {arguments}") == "ok"

    create_digest.assert_called_once_with(
        records, "account-a", "group-a", arguments, tmp_path,
        timezone_name="Asia/Shanghai", sender_id="requester",
        member_names={"requester": "请求成员", "member-a": "群内成员"},
        message_store=messages,
    )
    messages.list_for_group.assert_called_once_with("account-a", "group-a")
    profiles.read.assert_called_once_with()
    identity_profile.assert_not_called()


@pytest.mark.parametrize("controller_kind", ["missing", "without-profiles", "null-profiles"])
@pytest.mark.parametrize("arguments", ["2026-12-17", "2026-12-17 2026-12-18"])
def test_router_keeps_legacy_arguments_compatible_without_a_profile_store(
    tmp_path, controller_kind, arguments,
):
    records = []
    service = _service(tmp_path, SimpleNamespace(list_for_group=Mock(return_value=records)))
    if controller_kind == "without-profiles":
        service.controller = SimpleNamespace()
    elif controller_kind == "null-profiles":
        service.controller = SimpleNamespace(profiles=None)

    with patch("G4W.wechat.commands.create_group_digest", return_value="legacy") as create_digest:
        assert CommandRouter(service).execute(_binding(), f"/群摘要 {arguments}") == "legacy"

    create_digest.assert_called_once_with(
        records, "account-a", "group-a", arguments, tmp_path,
        timezone_name="Asia/Shanghai", sender_id="requester", member_names={},
        message_store=service.group_messages,
    )


def test_router_returns_digest_validation_errors_as_user_facing_text(tmp_path):
    service = _service(tmp_path, SimpleNamespace(list_for_group=Mock(return_value=[])))

    with patch("G4W.wechat.commands.create_group_digest", side_effect=ValueError("用法错误")):
        reply = CommandRouter(service).execute(_binding(), "/群摘要 2026-12-17 负责人")

    assert reply == "用法错误"
    assert not (tmp_path / "group-digests").exists()


def test_help_command_advertises_the_actual_owner_filter_syntax(tmp_path):
    service = _service(tmp_path, SimpleNamespace(list_for_group=Mock()))

    reply = CommandRouter(service).execute(_binding(), "/help")

    assert "/群摘要 YYYY-MM-DD [YYYY-MM-DD] [负责人 自己|ID:<成员标识>|姓名:<姓名>]" in reply
    service.group_messages.list_for_group.assert_not_called()


def _record_integration_messages(message_store):
    records = [
        ("named", "member-b", "待办：发送公告；负责人：林晓；期限：2026-12-23。"),
        ("identified", "member-b", "待办：复核发布；负责人：ID:requester；期限：2026-12-24。"),
        ("other", "requester", "待办：其他成员任务；负责人：ID:member-b。"),
        ("unassigned", "requester", "待办：未分配任务。"),
        ("global", "member-b", "待办：全局默认姓名任务；负责人：全局默认姓名。"),
        ("discussion", "member-b", "主题：项目上线。决定：按计划上线。"),
    ]
    for message_id, sender_id, text in records:
        message_store.record(
            "account-a", "group-a", message_id, sender_id, "2026-12-17T02:00:00Z", text,
        )
    message_store.record(
        "account-b", "group-a", "other-account", "member-c", "2026-12-17T02:00:00Z",
        "待办：其他账号任务；负责人：林晓。",
    )
    message_store.record(
        "account-a", "group-b", "other-group", "member-d", "2026-12-17T02:00:00Z",
        "待办：其他群任务；负责人：林晓。",
    )


def _integration_service(tmp_path):
    messages = GroupMessageStore(tmp_path / "group-messages.json")
    _record_integration_messages(messages)
    service = _service(tmp_path, messages)
    profiles = JsonStore(tmp_path / "profiles.json", {"senders": {}})
    profiles.write({
        "senders": {
            "requester": {"userName": "林晓"},
            "member-b": {"userName": "周宇"},
            "member-c": {"userName": "林晓"},
            "member-d": {"userName": "林晓"},
        },
    })
    service.controller = SimpleNamespace(
        profiles=profiles,
        identity_profile=Mock(side_effect=AssertionError("must not use global profile defaults")),
    )
    return service


@pytest.mark.parametrize("selector", ["自己", "ID:requester", "姓名:林晓"])
@pytest.mark.parametrize("dates", ["2026-12-17", "2026-12-17 2026-12-18"])
def test_owner_command_exports_only_tasks_explicitly_assigned_to_the_requested_member(
    tmp_path, selector, dates,
):
    service = _integration_service(tmp_path)

    reply = CommandRouter(service).execute(_binding(), f"/群摘要 {dates} 负责人 {selector}")
    exported_path, markdown = _exported_markdown(reply)

    assert exported_path.parent == tmp_path / "group-digests"
    assert "发送公告；负责人：林晓；期限：2026-12-23" in markdown
    assert "复核发布；负责人：ID:requester；期限：2026-12-24" in markdown
    assert "待办：发送公告；负责人：林晓；期限：2026-12-23。" in markdown
    assert "待办：复核发布；负责人：ID:requester；期限：2026-12-24。" in markdown
    assert "未分配事项：1 条" in markdown
    for excluded in ("其他成员任务", "未分配任务", "全局默认姓名任务", "其他账号任务", "其他群任务"):
        assert excluded not in markdown
    service.controller.identity_profile.assert_not_called()


@pytest.mark.parametrize("dates", ["2026-12-17", "2026-12-17 2026-12-18"])
def test_command_without_an_owner_filter_keeps_the_complete_legacy_export(tmp_path, dates):
    service = _integration_service(tmp_path)
    records = service.group_messages.list_for_group("account-a", "group-a")
    expected_reply = create_group_digest(
        records, "account-a", "group-a", dates, tmp_path / "legacy",
        timezone_name="Asia/Shanghai",
    )
    _expected_path, expected_markdown = _exported_markdown(expected_reply)

    reply = CommandRouter(service).execute(_binding(), f"/群摘要 {dates}")
    exported_path, markdown = _exported_markdown(reply)

    assert exported_path.parent == tmp_path / "group-digests"
    assert markdown == expected_markdown
    assert "## 讨论主题" in markdown and "项目上线" in markdown
    assert "## 已确认决定" in markdown and "按计划上线" in markdown
    for included in ("发送公告", "复核发布", "其他成员任务", "未分配任务", "全局默认姓名任务"):
        assert included in markdown
    assert "其他账号任务" not in markdown and "其他群任务" not in markdown
    assert "负责人筛选" not in markdown
    assert "未分配事项：" not in markdown
    service.controller.identity_profile.assert_not_called()
