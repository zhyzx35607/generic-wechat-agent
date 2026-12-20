from datetime import date, datetime, timezone
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from G4W.core.config import Config
import G4W.wechat.group_digest as group_digest_module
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


def _deadline_details(markdown):
    return [
        line.partition("（来源：")[0]
        for line in markdown.splitlines()
        if line.startswith("- ") and "期限：" in line
    ]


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


@pytest.mark.parametrize("timezone_name", ["", "Mars/Olympus"])
def test_export_with_no_matching_messages_reports_shanghai_filter_fallback(tmp_path, timezone_name):
    reply = create_group_digest(
        [_message("account-a", "group-a", "outside-range", "2026-12-16T15:59:59Z", "前一天消息")],
        "account-a",
        "group-a",
        "2026-12-17",
        tmp_path,
        timezone_name=timezone_name,
    )

    assert "没有本群已记录的消息" in reply
    assert "未生成摘要文件" in reply
    assert "日期范围筛选仍按 Asia/Shanghai" in reply
    assert not (tmp_path / "group-digests").exists()


def test_config_load_reads_and_strips_group_digest_timezone(tmp_path, monkeypatch):
    monkeypatch.setenv("G4W_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("G4W_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("G4W_GROUP_DIGEST_TIMEZONE", "  Asia/Tokyo  ")

    config = Config.load()

    assert config.workspace_root == tmp_path.resolve()
    assert config.state_dir == (tmp_path / "state").resolve()
    assert config.group_digest_timezone == "Asia/Tokyo"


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


@pytest.mark.parametrize(
    ("timestamp", "digest_date", "timezone_name", "deadline", "expected_date"),
    [
        ("2026-01-31T12:00:00+08:00", "2026-01-31", "Asia/Shanghai", "明天交付", "2026-02-01"),
        ("2026-12-31T12:00:00+08:00", "2026-12-31", "Asia/Shanghai", "明天", "2027-01-01"),
        ("2026-12-17T02:00:00Z", "2026-12-17", "Asia/Shanghai", "今天上午提交", "2026-12-17"),
        ("2026-12-17T02:00:00Z", "2026-12-17", "Asia/Shanghai", "后天完成", "2026-12-19"),
        ("2026-12-17T02:00:00Z", "2026-12-17", "Asia/Shanghai", "大后天交付", "2026-12-20"),
        ("2027-01-01T02:00:00Z", "2027-01-01", "Asia/Shanghai", "昨天", "2026-12-31"),
        ("2026-03-01T02:00:00Z", "2026-03-01", "Asia/Shanghai", "前天", "2026-02-27"),
        ("2026-12-18T02:00:00Z", "2026-12-17", "America/New_York", "明天提交", "2026-12-18"),
    ],
)
def test_export_resolves_relative_deadlines_from_message_time_and_explicit_timezone(
    tmp_path, timestamp, digest_date, timezone_name, deadline, expected_date,
):
    original_text = f"  待办：更新上线公告；负责人：林晓；期限：{deadline}。  "
    reply = create_group_digest(
        [_message("account-a", "group-a", "relative-deadline", timestamp, original_text)],
        "account-a", "group-a", digest_date, tmp_path, timezone_name=timezone_name,
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")
    expected_deadline = f"{deadline}（{expected_date}）"

    assert markdown.count(f"期限：{expected_deadline}（来源：") == 2
    assert f"更新上线公告；负责人：林晓；期限：{expected_deadline}" in markdown
    assert f"  > {original_text}" in markdown
    assert f"> {original_text}" in markdown.partition("## 原始消息")[2]
    assert reply.partition("\n📄 Markdown 导出路径：")[0].rstrip("\n") == markdown.rstrip("\n")


def test_export_historical_deadlines_use_each_messages_local_day_not_processing_time(tmp_path, monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, timezone_info=None):
            timestamp = cls(2031, 6, 1, 12, 0, tzinfo=timezone.utc)
            return timestamp.astimezone(timezone_info) if timezone_info else timestamp.replace(tzinfo=None)

    monkeypatch.setattr(group_digest_module, "datetime", FrozenDateTime)
    messages = [
        _message(
            "account-a", "group-a", "before-midnight", "2026-12-17T15:59:00Z",
            "待办：午夜前任务；期限：明天交付。",
        ),
        _message(
            "account-a", "group-a", "after-midnight", "2026-12-17T16:01:00Z",
            "待办：午夜后任务；期限：明天交付。",
        ),
    ]

    reply = create_group_digest(
        messages, "account-a", "group-a", "2026-12-17 2026-12-18", tmp_path,
        timezone_name="Asia/Shanghai",
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")

    assert "午夜前任务；负责人：未明确标注；期限：明天交付（2026-12-18）" in markdown
    assert "午夜后任务；负责人：未明确标注；期限：明天交付（2026-12-19）" in markdown
    assert markdown.count("期限：明天交付（2026-12-18）") == 2
    assert markdown.count("期限：明天交付（2026-12-19）") == 2
    assert "来源：2026-12-17 23:59:00" in markdown
    assert "来源：2026-12-18 00:01:00" in markdown
    assert "2031-06-02" not in markdown


@pytest.mark.parametrize(
    ("timestamp", "timezone_name", "expected_reason"),
    [
        (None, "Asia/Shanghai", "消息时间"),
        ("", "Asia/Shanghai", "消息时间"),
        ("无效时间", "Asia/Shanghai", "消息时间"),
        ("2026-12-17T10:00:00", "Asia/Shanghai", "时区"),
        ("2026-12-17T02:00:00Z", "", "时区"),
        ("2026-12-17T02:00:00Z", "Mars/Olympus", "无效"),
    ],
)
def test_export_marks_uncertain_deadline_when_source_time_or_timezone_is_not_established(
    tmp_path, timestamp, timezone_name, expected_reason,
):
    original_text = "待办：提交日报；期限：明天交付。"
    message = _message("account-a", "group-a", "uncertain-deadline", timestamp, original_text)
    if timestamp is None:
        message.pop("receivedAt")

    reply = create_group_digest(
        [message], "account-a", "group-a", "2026-12-17", tmp_path, timezone_name=timezone_name,
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")
    deadline_details = _deadline_details(markdown)

    assert len(deadline_details) == 2
    for detail in deadline_details:
        assert "期限：明天交付" in detail
        assert "日期不确定" in detail
        assert expected_reason in detail
        assert re.search(r"\d{4}-\d{2}-\d{2}", detail) is None
    assert f"  > {original_text}" in markdown
    assert f"> {original_text}" in markdown.partition("## 原始消息")[2]
    if timestamp in (None, "", "无效时间"):
        assert "无法确认" in markdown
        assert "日期范围" in markdown


@pytest.mark.parametrize("deadline", ["下周找时间", "明天或后天", "明天有空就提交"])
def test_export_does_not_convert_ambiguous_deadline_phrasing_to_a_date(tmp_path, deadline):
    original_text = f"待办：整理纪要；期限：{deadline}。"
    reply = create_group_digest(
        [_message("account-a", "group-a", "ambiguous-deadline", "2026-12-17T02:00:00Z", original_text)],
        "account-a", "group-a", "2026-12-17", tmp_path, timezone_name="Asia/Shanghai",
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")
    deadline_details = _deadline_details(markdown)

    assert len(deadline_details) == 2
    for detail in deadline_details:
        assert f"期限：{deadline}" in detail
        assert "日期不确定" in detail
        assert re.search(r"\d{4}-\d{2}-\d{2}", detail) is None
    assert f"  > {original_text}" in markdown


@pytest.mark.parametrize(
    ("deadline", "timestamp", "timezone_name"),
    [
        ("2026-12-23", None, ""),
        ("2026-12-23 18:00", "", "Mars/Olympus"),
        ("2026-12-23T18:00:00+08:00", "2026-12-17T02:00:00Z", "Asia/Shanghai"),
    ],
)
def test_export_keeps_explicit_iso_deadline_unchanged_without_requiring_relative_context(
    tmp_path, deadline, timestamp, timezone_name,
):
    original_text = f"待办：发布公告；期限：{deadline}。"
    reply = create_group_digest(
        [_message("account-a", "group-a", "explicit-deadline", timestamp, original_text)],
        "account-a", "group-a", "2026-12-17", tmp_path, timezone_name=timezone_name,
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")

    assert _deadline_details(markdown) == [
        f"- 期限：{deadline}",
        f"- 发布公告；负责人：未明确标注；期限：{deadline}",
    ]
    assert f"  > {original_text}" in markdown


def test_export_preserves_unknown_time_messages_after_dated_messages_without_cross_group_leaks(tmp_path):
    messages = [
        _message("account-a", "group-a", "unknown-time", "", "待办：待确认原消息；期限：明天。"),
        _message("account-a", "group-a", "known-time", "2026-12-17T02:00:00Z", "待办：有时间原消息。"),
        _message("account-b", "group-a", "other-account", "", "其他账号无时间消息"),
        _message("account-a", "group-b", "other-group", "", "其他群无时间消息"),
    ]
    reply = create_group_digest(
        messages, "account-a", "group-a", "2026-12-17", tmp_path, timezone_name="Asia/Shanghai",
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")
    originals = markdown.partition("## 原始消息")[2]

    assert "消息数：2" in markdown
    assert originals.index("有时间原消息") < originals.index("待确认原消息")
    assert "无法确认" in markdown and "日期范围" in markdown
    assert "其他账号无时间消息" not in markdown
    assert "其他群无时间消息" not in markdown


def test_export_sorts_aware_messages_before_naive_and_missing_timestamps(tmp_path):
    messages = [
        _message("account-a", "group-a", "naive-time", "2026-12-16T01:00:00", "无时区消息"),
        _message("account-a", "group-a", "missing-time", "", "缺少时间消息"),
        _message("account-a", "group-a", "later-time", "2026-12-17T04:00:00Z", "较晚可靠时间消息"),
        _message("account-a", "group-a", "earlier-time", "2026-12-17T02:00:00Z", "较早可靠时间消息"),
    ]
    reply = create_group_digest(
        messages, "account-a", "group-a", "2026-12-17", tmp_path, timezone_name="Asia/Shanghai",
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")
    originals = markdown.partition("## 原始消息")[2]

    assert originals.index("较早可靠时间消息") < originals.index("较晚可靠时间消息")
    assert originals.index("较晚可靠时间消息") < originals.index("无时区消息")
    assert originals.index("较晚可靠时间消息") < originals.index("缺少时间消息")
    assert originals.index("### 日期范围待确认") > originals.index("较晚可靠时间消息")
    assert originals.count("### 日期范围待确认") == 1


def test_export_keeps_naive_timestamp_when_its_display_date_is_outside_requested_range(tmp_path):
    original_text = "待办：确认无时区消息；期限：明天交付。"
    reply = create_group_digest(
        [_message("account-a", "group-a", "naive-time", "2026-12-17T10:00:00", original_text)],
        "account-a", "group-a", "2026-12-16", tmp_path, timezone_name="Asia/Shanghai",
    )
    markdown = _exported_path(reply).read_text(encoding="utf-8")

    assert "消息数：1" in markdown
    assert "日期范围待确认：1 条" in markdown
    assert "日期不确定：原消息时间缺少时区" in markdown
    assert "2026-12-18" not in markdown
    assert "2026-12-17 10:00:00（时区缺失）" in markdown
    assert f"  > {original_text}" in markdown
    assert "### 日期范围待确认" in markdown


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
