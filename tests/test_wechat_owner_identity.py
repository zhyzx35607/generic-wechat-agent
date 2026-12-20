from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from G4W.core.storage import JsonStore
from G4W.wechat.commands import CommandRouter
from G4W.wechat.group_digest import GroupMessageStore, create_group_digest


def _message(
    message_id, text, *, sender_id="reporter", account_id="account-a", group_id="group-a",
):
    return {
        "accountId": account_id,
        "groupId": group_id,
        "messageId": message_id,
        "receivedAt": "2026-12-17T02:00:00Z",
        "senderId": sender_id,
        "text": text,
    }


def _exported_markdown(reply):
    prefix = "📄 Markdown 导出路径："
    path_line = next(line for line in reply.splitlines() if line.startswith(prefix))
    return Path(path_line.removeprefix(prefix)).read_text(encoding="utf-8")


def _filtered_digest(tmp_path, messages, selector, *, sender_id="", member_names=None):
    reply = create_group_digest(
        messages, "account-a", "group-a", f"2026-12-17 负责人 {selector}", tmp_path,
        sender_id=sender_id, member_names=member_names,
    )
    return _exported_markdown(reply)


def _todos(markdown):
    return markdown.partition("## 待办事项")[2].partition("## 原始消息")[0]


def _router(tmp_path, messages, stored_names):
    message_store = GroupMessageStore(tmp_path / "group-messages.json")
    for message in messages:
        message_store.record(
            message["accountId"], message["groupId"], message["messageId"],
            message["senderId"], message["receivedAt"], message["text"],
        )
    profiles = JsonStore(tmp_path / "profiles.json", {"senders": stored_names})
    profile_reader = Mock(return_value={"userName": "全局默认姓名"})
    service = SimpleNamespace(
        group_messages=message_store,
        profiles=profiles,
        controller=SimpleNamespace(profiles=profiles, identity_profile=profile_reader),
        config=SimpleNamespace(state_dir=tmp_path, user_name="全局默认姓名"),
        conversations=SimpleNamespace(binding_key=lambda *_arguments: "binding-a"),
    )
    return CommandRouter(service), profile_reader


def test_id_filter_matches_explicit_and_bare_owner_ids_exactly(tmp_path):
    messages = [
        _message("observed-a", "成员报到", sender_id="member-a"),
        _message("explicit", "待办：明确标识任务；负责人：ID:member-a。"),
        _message("bare", "待办：裸标识任务；负责人：member-a。"),
        _message("prefix", "待办：较长标识任务；负责人：member-a-extra。"),
        _message("case", "待办：大小写不同任务；负责人：ID:MEMBER-A。"),
        _message("other", "待办：其他成员任务；负责人：ID:member-b。"),
    ]

    markdown = _filtered_digest(tmp_path, messages, "ID:member-a")
    todos = _todos(markdown)

    assert "明确标识任务" in todos
    assert "裸标识任务" in todos
    assert "较长标识任务" not in todos
    assert "大小写不同任务" not in todos
    assert "其他成员任务" not in todos


@pytest.mark.parametrize(
    ("selector", "included", "excluded"),
    [
        ("ID:member-a", "裸标识优先任务", "显示姓名碰撞成员任务"),
        ("ID:member-b", "显示姓名碰撞成员任务", "裸标识优先任务"),
        ("姓名:member-a", "显示姓名碰撞成员任务", "裸标识优先任务"),
    ],
)
def test_bare_owner_id_takes_priority_over_another_members_display_name(
    tmp_path, selector, included, excluded,
):
    messages = [
        _message("observed-a", "第一位成员报到", sender_id="member-a"),
        _message("observed-b", "第二位成员报到", sender_id="member-b"),
        _message("bare-id", "待办：裸标识优先任务；负责人：member-a。"),
        _message("explicit-b", "待办：显示姓名碰撞成员任务；负责人：ID:member-b。"),
    ]

    markdown = _filtered_digest(
        tmp_path, messages, selector,
        member_names={"member-a": "林晓", "member-b": "member-a"},
    )

    assert included in _todos(markdown)
    assert excluded not in _todos(markdown)


@pytest.mark.parametrize("selector", ["ID:member-a", "姓名:林晓", "自己"])
def test_unique_configured_name_resolves_to_the_same_member_as_their_id(tmp_path, selector):
    messages = [
        _message("observed-a", "成员报到", sender_id="member-a"),
        _message("observed-b", "成员报到", sender_id="member-b"),
        _message("named", "待办：唯一姓名任务；负责人：林晓。"),
        _message("identified", "待办：明确ID任务；负责人：ID:member-a。"),
        _message("other", "待办：其他姓名任务；负责人：周宇。"),
    ]

    markdown = _filtered_digest(
        tmp_path, messages, selector, sender_id="member-a",
        member_names={"member-a": "林晓", "member-b": "周宇"},
    )

    assert "唯一姓名任务" in _todos(markdown)
    assert "明确ID任务" in _todos(markdown)
    assert "其他姓名任务" not in _todos(markdown)
    assert "无法确认成员身份" not in markdown


def test_duplicate_configured_names_require_an_explicit_member_id(tmp_path):
    messages = [
        _message("observed-a", "成员报到", sender_id="member-a"),
        _message("observed-b", "成员报到", sender_id="member-b"),
        _message("ambiguous", "待办：同名姓名任务；负责人：林晓。"),
    ]

    with pytest.raises(ValueError) as error:
        _filtered_digest(
            tmp_path, messages, "姓名:林晓",
            member_names={"member-a": "林晓", "member-b": "林晓"},
        )

    assert "ID:" in str(error.value)
    assert not (tmp_path / "group-digests").exists()


@pytest.mark.parametrize("selector", ["ID:member-a", "自己"])
def test_duplicate_names_do_not_hide_explicit_id_tasks_or_merge_ambiguous_tasks(tmp_path, selector):
    messages = [
        _message("observed-a", "成员报到", sender_id="member-a"),
        _message("observed-b", "成员报到", sender_id="member-b"),
        _message("explicit", "待办：明确自己的任务；负责人：ID:member-a。"),
        _message("bare", "待办：裸ID自己的任务；负责人：member-a。"),
        _message("ambiguous", "待办：无法归属姓名任务；负责人：林晓。"),
        _message("other", "待办：另一同名成员任务；负责人：ID:member-b。"),
    ]

    markdown = _filtered_digest(
        tmp_path, messages, selector, sender_id="member-a",
        member_names={"member-a": "林晓", "member-b": "林晓"},
    )
    todos = _todos(markdown)

    assert "明确自己的任务" in todos
    assert "裸ID自己的任务" in todos
    assert "无法归属姓名任务" not in todos
    assert "另一同名成员任务" not in todos
    assert "身份待确认：1 条" in markdown


def test_unknown_name_filter_is_exact_and_warns_that_identity_is_unverified(tmp_path):
    messages = [
        _message("exact", "待办：完整姓名任务；负责人：林晓。"),
        _message("suffix", "待办：姓名后缀任务；负责人：林晓明。"),
        _message("prefix", "待办：姓名前缀任务；负责人：小林晓。"),
        _message("unassigned", "待办：未分配任务。"),
    ]

    markdown = _filtered_digest(tmp_path, messages, "姓名:林晓")
    todos = _todos(markdown)

    assert "完整姓名任务" in todos
    assert "姓名后缀任务" not in todos
    assert "姓名前缀任务" not in todos
    assert "未分配任务" not in todos
    assert "无法确认成员身份" in markdown
    assert "未分配事项：1 条" in markdown


def test_self_filter_uses_the_command_sender_not_the_task_message_sender(tmp_path):
    messages = [
        _message("assigned-to-self", "待办：他人指派给我；负责人：ID:member-a。", sender_id="member-b"),
        _message("assigned-to-other", "待办：我指派给他人；负责人：ID:member-b。", sender_id="member-a"),
        _message("unassigned", "待办：我发出的未分配任务。", sender_id="member-a"),
    ]

    markdown = _filtered_digest(tmp_path, messages, "自己", sender_id="member-a")
    todos = _todos(markdown)

    assert "他人指派给我" in todos
    assert "我指派给他人" not in todos
    assert "我发出的未分配任务" not in todos
    assert "未分配事项：1 条" in markdown


def test_self_filter_without_sender_id_does_not_guess_from_message_authors(tmp_path):
    messages = [
        _message("only-sender", "待办：唯一发言者任务；负责人：ID:member-a。", sender_id="member-a"),
    ]

    with pytest.raises(ValueError):
        _filtered_digest(tmp_path, messages, "自己", member_names={"member-a": "林晓"})

    assert not (tmp_path / "group-digests").exists()


@pytest.mark.parametrize("selector", ["自己", "姓名:林晓"])
def test_names_from_other_accounts_or_groups_do_not_make_local_identity_ambiguous(tmp_path, selector):
    messages = [
        _message("local", "待办：当前群姓名任务；负责人：林晓。", sender_id="member-a"),
        _message(
            "other-group", "待办：其他群同名任务；负责人：林晓。",
            sender_id="member-b", group_id="group-b",
        ),
        _message(
            "other-account", "待办：其他账号同名任务；负责人：林晓。",
            sender_id="member-c", account_id="account-b",
        ),
    ]

    markdown = _filtered_digest(
        tmp_path, messages, selector, sender_id="member-a",
        member_names={"member-a": "林晓", "member-b": "林晓", "member-c": "林晓"},
    )

    assert "当前群姓名任务" in _todos(markdown)
    assert "其他群同名任务" not in markdown
    assert "其他账号同名任务" not in markdown
    assert "无法确认成员身份" not in markdown


@pytest.mark.parametrize("configured_name", [None, "林晓"])
def test_router_uses_only_explicit_name_profiles_and_never_global_name_fallback(tmp_path, configured_name):
    messages = [
        _message("identified", "待办：自己的ID任务；负责人：ID:member-a。"),
        _message("configured", "待办：自己的姓名任务；负责人：林晓。"),
        _message("global", "待办：全局默认姓名任务；负责人：全局默认姓名。"),
    ]
    stored_names = {"member-a": {"userIdentity": "林晓"}}
    if configured_name is not None:
        stored_names["member-a"]["userName"] = configured_name
    router, profile_reader = _router(tmp_path, messages, stored_names)
    binding = {"accountId": "account-a", "groupId": "group-a", "senderId": "member-a"}

    reply = router.execute(binding, "/群摘要 2026-12-17 负责人 自己")
    todos = _todos(_exported_markdown(reply))

    assert "自己的ID任务" in todos
    assert ("自己的姓名任务" in todos) is (configured_name is not None)
    assert "全局默认姓名任务" not in todos
    profile_reader.assert_not_called()


def test_router_preserves_ambiguity_between_explicit_names_of_observed_members(tmp_path):
    messages = [
        _message("observed-a", "成员报到", sender_id="member-a"),
        _message("observed-b", "成员报到", sender_id="member-b"),
        _message("ambiguous", "待办：姓名无法区分任务；负责人：林晓。"),
    ]
    router, profile_reader = _router(
        tmp_path, messages, {"member-a": {"userName": "林晓"}, "member-b": {"userName": "林晓"}},
    )
    binding = {"accountId": "account-a", "groupId": "group-a", "senderId": "member-a"}

    reply = router.execute(binding, "/群摘要 2026-12-17 负责人 姓名:林晓")

    assert "ID:" in reply
    assert "📄 Markdown 导出路径：" not in reply
    assert not (tmp_path / "group-digests").exists()
    profile_reader.assert_not_called()


def test_router_does_not_use_profiles_of_members_only_seen_outside_the_current_scope(tmp_path):
    messages = [
        _message("local", "待办：本群自己的姓名任务；负责人：林晓。", sender_id="member-a"),
        _message("other-group", "其他群成员报到", sender_id="member-b", group_id="group-b"),
        _message("other-account", "其他账号成员报到", sender_id="member-c", account_id="account-b"),
    ]
    router, profile_reader = _router(
        tmp_path, messages,
        {
            "member-a": {"userName": "林晓"},
            "member-b": {"userName": "林晓"},
            "member-c": {"userName": "林晓"},
        },
    )
    binding = {"accountId": "account-a", "groupId": "group-a", "senderId": "member-a"}

    reply = router.execute(binding, "/群摘要 2026-12-17 负责人 自己")
    markdown = _exported_markdown(reply)

    assert "本群自己的姓名任务" in _todos(markdown)
    assert "其他群成员报到" not in markdown
    assert "其他账号成员报到" not in markdown
    profile_reader.assert_not_called()
