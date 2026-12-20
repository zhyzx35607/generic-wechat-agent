from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from G4W.wechat.commands import CommandRouter
from G4W.wechat.group_digest import GroupMessageStore, create_group_digest, parse_date_range, render_markdown


def _message(account_id, group_id, message_id, timestamp, text, sender_id="sender-a"):
    return {
        "accountId": account_id,
        "groupId": group_id,
        "messageId": message_id,
        "receivedAt": timestamp,
        "text": text,
        "senderId": sender_id,
    }


def _exported_path(reply):
    prefix = "📄 Markdown 导出路径："
    path_line = next(line for line in reply.splitlines() if line.startswith(prefix))
    return Path(path_line.removeprefix(prefix))


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ("2026-12-18", (date(2026, 12, 18), date(2026, 12, 18))),
        ("2026-12-17 2026-12-18", (date(2026, 12, 17), date(2026, 12, 18))),
    ],
)
def test_parse_date_range_accepts_single_date_or_inclusive_range(arguments, expected):
    assert parse_date_range(arguments) == expected


@pytest.mark.parametrize(
    "arguments",
    ["", "2026-2-03", "2026-02-30", "2026-12-19 2026-12-18", "2026-12-18 extra", "2026-12-18 2026-12-19 2026-12-20"],
)
def test_parse_date_range_rejects_invalid_arguments(arguments):
    with pytest.raises(ValueError):
        parse_date_range(arguments)


def test_export_filters_to_exact_group_and_inclusive_shanghai_dates(tmp_path):
    messages = [
        _message("account-a", "group-a", "m1", "2026-12-16T15:59:59+00:00", "前一天"),
        _message("account-a", "group-a", "m2", "2026-12-16T16:00:00+00:00", "开始边界消息"),
        _message("account-a", "group-a", "m3", "2026-12-18T15:59:59+00:00", "结束边界消息"),
        _message("account-a", "group-a", "m4", "2026-12-18T16:00:00+00:00", "后一天"),
        _message("account-a", "group-b", "m5", "2026-12-17T02:00:00+00:00", "其他群消息"),
        _message("account-b", "group-a", "m6", "2026-12-17T02:00:00+00:00", "其他账号消息"),
        _message("account-a", "group-a", "m7", "2026-12-17T02:00:00+00:00", ""),
    ]

    reply = create_group_digest(messages, "account-a", "group-a", "2026-12-17 2026-12-18", tmp_path)
    exported_path = _exported_path(reply)
    markdown = exported_path.read_text(encoding="utf-8")

    assert exported_path.parent == tmp_path / "group-digests"
    assert "消息数：2" in markdown
    assert "开始边界消息" in markdown
    assert "结束边界消息" in markdown
    for excluded in ("前一天", "后一天", "其他群消息", "其他账号消息"):
        assert excluded not in markdown


def test_export_with_no_matching_messages_does_not_create_file(tmp_path):
    reply = create_group_digest(
        [_message("account-a", "another-group", "m1", "2026-12-17T02:00:00+00:00", "not this group")],
        "account-a",
        "group-a",
        "2026-12-17",
        tmp_path,
    )

    assert "没有本群已记录的消息" in reply
    assert "未生成摘要文件" in reply
    assert not (tmp_path / "group-digests").exists()


def test_export_todos_keep_message_evidence_and_do_not_mix_owner_or_deadline(tmp_path):
    assigned_text = "  待办：更新上线公告；负责人：林晓；期限：2026-12-23。  "
    unassigned_text = "待办：检查灰度回滚记录。"
    messages = [
        _message(
            "account-a", "group-a", "message-assigned", "2026-12-17T02:00:00Z",
            assigned_text, "sender-a",
        ),
        _message(
            "account-a", "group-a", "message-unassigned", "2026-12-17T02:05:00Z",
            unassigned_text, "sender-b",
        ),
    ]

    reply = create_group_digest(messages, "account-a", "group-a", "2026-12-17", tmp_path)
    markdown = _exported_path(reply).read_text(encoding="utf-8")

    assert (
        "- 更新上线公告；负责人：林晓；期限：2026-12-23"
        "（来源：2026-12-17 10:00:00 · sender-a · 消息 ID：`message-assigned`）"
    ) in markdown
    assert (
        "- 检查灰度回滚记录；负责人：未明确标注；期限：未明确标注"
        "（来源：2026-12-17 10:05:00 · sender-b · 消息 ID：`message-unassigned`）"
    ) in markdown
    assert f"  > {assigned_text}" in markdown
    assert f"  > {unassigned_text}" in markdown
    assert "## 原始消息" in markdown
    assert assigned_text in markdown and unassigned_text in markdown


def test_render_markdown_accepts_legacy_three_field_messages():
    markdown = render_markdown(
        "group-a",
        date(2026, 12, 17),
        date(2026, 12, 17),
        [(datetime(2026, 12, 17, 10, 0), "sender-a", "待办：检查清单。")],
    )

    assert "消息数：1" in markdown
    assert "检查清单；负责人：未明确标注；期限：未明确标注" in markdown
    assert "消息 ID" not in markdown
    assert "> 待办：检查清单。" in markdown


def test_command_router_returns_export_path_and_handles_scope_and_usage(tmp_path):
    messages = GroupMessageStore(tmp_path / "group-messages.json")
    source = "主题：项目上线。决定：按计划上线。待办：准备公告。负责人：林晓。期限：2026-12-19。"
    messages.record(
        "account-a", "group-a", "message-1", "sender-a",
        "2026-12-17T02:00:00+00:00", source,
    )
    service = SimpleNamespace(
        group_messages=messages,
        config=SimpleNamespace(state_dir=tmp_path),
        conversations=SimpleNamespace(binding_key=lambda *_args: "binding-a"),
    )
    router = CommandRouter(service)
    binding = {"accountId": "account-a", "senderId": "sender-a", "groupId": "group-a"}

    reply = router.execute(binding, "/群摘要 2026-12-17")
    exported_path = _exported_path(reply)
    markdown = exported_path.read_text(encoding="utf-8")
    assert exported_path.is_file()
    assert str(exported_path) in reply
    assert reply.partition("\n📄 Markdown 导出路径：")[0].rstrip("\n") == markdown.rstrip("\n")
    assert "## 讨论主题" in markdown and "项目上线" in markdown
    assert "## 已确认决定" in markdown and "按计划上线" in markdown
    assert "## 待办事项" in markdown
    assert "准备公告；负责人：林晓；期限：2026-12-19" in markdown
    assert source in markdown

    assert "仅群聊可用" in router.execute(binding | {"groupId": ""}, "/群摘要 2026-12-17")
    assert router.execute(binding, "/群摘要 nonsense").startswith("用法：/群摘要")


def test_group_message_store_deduplicates_by_account_group_and_message(tmp_path):
    store = GroupMessageStore(tmp_path / "group-messages.json")
    first = store.record("account-a", "group-a", "message-1", "sender-a", "2026-12-17T02:00:00Z", "原始消息")
    duplicate = store.record("account-a", "group-a", "message-1", "sender-a", "2026-12-17T02:00:00Z", "重复消息")
    store.record("account-b", "group-a", "message-1", "sender-b", "2026-12-17T02:00:00Z", "另一个账号")
    store.record("account-a", "group-b", "message-1", "sender-c", "2026-12-17T02:00:00Z", "另一个群")

    assert first["text"] == duplicate["text"] == "原始消息"
    assert [item["text"] for item in store.list_for_group("account-a", "group-a")] == ["原始消息"]
    assert [item["text"] for item in store.list_for_group("account-b", "group-a")] == ["另一个账号"]
    assert [item["text"] for item in store.list_for_group("account-a", "group-b")] == ["另一个群"]
