from datetime import date, datetime
from pathlib import Path

import pytest

from G4W.wechat.group_digest import (
    _collect_owner_actions,
    _parse_digest_request,
    create_group_digest,
    parse_digest_arguments,
)


def _message(message_id, text, timestamp="2026-12-17T02:00:00Z"):
    return {
        "accountId": "account-a",
        "groupId": "group-a",
        "messageId": message_id,
        "senderId": "reporter",
        "receivedAt": timestamp,
        "text": text,
    }


def _calendar_path(reply):
    prefix = "📅 日历导出路径："
    line = next(line for line in reply.splitlines() if line.startswith(prefix))
    path = Path(line.removeprefix(prefix))
    assert path.suffix == ".ics"
    return path


def test_calendar_suffix_is_optional_and_keeps_public_parser_unchanged():
    assert parse_digest_arguments("2026-12-17") == (
        date(2026, 12, 17), date(2026, 12, 17), "",
    )
    assert _parse_digest_request("2026-12-17 导出日历") == (
        date(2026, 12, 17), date(2026, 12, 17), "", None, True,
    )
    assert _parse_digest_request("2026-12-17 负责人 ID:member-a 导出日历") == (
        date(2026, 12, 17), date(2026, 12, 17), "ID:member-a", None, True,
    )


@pytest.mark.parametrize(
    "arguments",
    [
        "2026-12-17 回查 1 导出日历",
        "2026-12-17 导出日历 回查 1",
    ],
)
def test_calendar_suffix_cannot_be_combined_with_todo_lookup(arguments):
    with pytest.raises(ValueError):
        _parse_digest_request(arguments)


def test_default_digest_does_not_create_calendar_file(tmp_path):
    reply = create_group_digest(
        [_message("dated", "待办：提交公告；负责人：member-a；期限：2026-12-23。")],
        "account-a", "group-a", "2026-12-17", tmp_path,
        timezone_name="Asia/Shanghai",
    )

    assert "日历导出路径" not in reply
    assert "已导出：" not in reply
    assert not (tmp_path / "group-calendars").exists()


def test_explicit_calendar_export_reports_counts_and_private_path(tmp_path):
    reply = create_group_digest(
        [
            _message("dated", "待办：提交公告；负责人：member-a；期限：2026-12-23。"),
            _message("undated", "待办：检查灰度；负责人：member-a。"),
        ],
        "account-a", "group-a", "2026-12-17 导出日历", tmp_path,
        timezone_name="Asia/Shanghai",
    )
    path = _calendar_path(reply)

    assert "已导出：1 条；跳过：1 条" in reply
    assert path.parent == tmp_path / "group-calendars"
    assert path.read_bytes().count(b"BEGIN:VEVENT") == 1
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    assert "不生成公开链接或自动转发" in reply


def test_calendar_export_without_resolvable_deadlines_does_not_write_ics(tmp_path):
    reply = create_group_digest(
        [_message("undated", "待办：检查灰度；负责人：member-a。")],
        "account-a", "group-a", "2026-12-17 导出日历", tmp_path,
    )

    assert "已导出：0 条；跳过：1 条" in reply
    assert "没有可导出的明确日期，未生成日历文件" in reply
    assert "日历导出路径" not in reply
    assert not (tmp_path / "group-calendars").exists()


def test_empty_calendar_export_reports_zero_counts_without_creating_digest_or_calendar(tmp_path):
    reply = create_group_digest(
        [], "account-a", "group-a", "2026-12-17 导出日历", tmp_path,
    )

    assert "已导出：0 条；跳过：0 条" in reply
    assert "没有可导出的明确日期，未生成日历文件" in reply
    assert not (tmp_path / "group-digests").exists()
    assert not (tmp_path / "group-calendars").exists()


def test_owner_task_indexes_keep_positions_of_filtered_tasks():
    messages = [(
        datetime.fromisoformat("2026-12-17T10:00:00+08:00"),
        "reporter",
        "待办：他人事项；负责人：ID:member-b。"
        "待办：本人第一项；负责人：ID:member-a。"
        "待办：本人第二项；负责人：ID:member-a。",
        "message-a",
    )]

    selection = _collect_owner_actions(
        messages, "ID:member-a", "", {}, {"member-a", "member-b"}, "Asia/Shanghai",
    )

    assert [(todo.task, todo.task_index) for todo in selection[3]] == [
        ("本人第一项", 2),
        ("本人第二项", 3),
    ]
