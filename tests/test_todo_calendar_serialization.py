from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import re

import pytest

from G4W.wechat.todo_calendar import CalendarTodo, render_todo_calendar, resolve_calendar_deadline


STAMP = datetime(2026, 12, 21, 12, 30, tzinfo=timezone.utc)


def _todo(**values):
    defaults = {
        "task": "发布验收报告",
        "owner": "林晓",
        "deadline": date(2026, 12, 23),
        "source": "2026-12-17 10:00:00 · member-a · 消息 ID：`message-a`",
        "evidence": "待办：发布验收报告；负责人：林晓；期限：2026-12-23。",
        "message_id": "message-a",
        "received_at": datetime(2026, 12, 17, 2, tzinfo=timezone.utc),
    }
    return CalendarTodo(**(defaults | values))


def _render(todos, **options):
    return render_todo_calendar(
        todos, account_id="account-a", group_id="group-a", generated_at=STAMP, **options,
    )


def _unfold(content):
    return re.sub(r"\r\n[ \t]", "", content.decode("utf-8"))


def _property(content, name):
    return next(line for line in _unfold(content).split("\r\n") if line.startswith(f"{name}:"))


def test_calendar_renders_chinese_all_day_event_with_source_and_evidence():
    todo = _todo()

    result = _render([todo])
    calendar = _unfold(result.content)

    assert result.exported_count == 1
    assert result.skipped_count == 0
    assert calendar.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:")
    assert calendar.endswith("END:VEVENT\r\nEND:VCALENDAR\r\n")
    assert "DTSTART;VALUE=DATE:20261223\r\nDTEND;VALUE=DATE:20261224\r\n" in calendar
    assert "SUMMARY:发布验收报告\r\n" in calendar
    assert "DESCRIPTION:负责人：林晓\\n来源：" + todo.source in calendar
    assert "\\n消息 ID：message-a\\n原文证据：\\n" + todo.evidence in calendar
    assert "DTSTAMP:20261221T123000Z\r\n" in calendar
    assert "BEGIN:VALARM" not in calendar
    assert "URL:" not in calendar


@pytest.mark.parametrize("deadline", ["2026-12-31", date(2026, 12, 31)])
def test_all_day_end_is_exclusive_and_can_cross_a_year(deadline):
    result = _render([_todo(deadline=deadline)])

    assert "DTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101" in _unfold(result.content)


@pytest.mark.parametrize(
    ("deadline", "expected"),
    [
        ("2026-12-23T09:30:00+08:00", "20261223T013000Z"),
        ("2026-12-23T09:30Z", "20261223T093000Z"),
        (datetime(2026, 12, 23, 9, 30, tzinfo=timezone(timedelta(hours=-5))), "20261223T143000Z"),
    ],
)
def test_explicit_times_are_converted_to_utc_without_inventing_duration(deadline, expected):
    result = _render([_todo(deadline=deadline)])
    calendar = _unfold(result.content)

    assert f"DTSTART:{expected}\r\n" in calendar
    assert "DTEND" not in calendar
    assert "DURATION" not in calendar


def test_explicit_local_time_uses_only_configured_timezone():
    todo = _todo(deadline="2026-12-23 09:30")

    missing = _render([todo])
    configured = _render([todo], timezone_name="Asia/Shanghai")

    assert missing.exported_count == 0
    assert missing.skipped_count == 1
    assert "DTSTART:20261223T013000Z\r\n" in _unfold(configured.content)


@pytest.mark.parametrize("deadline", ["2026-03-08T02:30", "2026-11-01T01:30"])
def test_nonexistent_or_ambiguous_local_times_are_not_guessed(deadline):
    result = _render([_todo(deadline=deadline)], timezone_name="America/New_York")

    assert result.exported_count == 0
    assert result.skipped_count == 1


@pytest.mark.parametrize(
    ("received_at", "timezone_name", "deadline", "expected"),
    [
        ("2026-12-31T12:00:00+08:00", "Asia/Shanghai", "明天交付", date(2027, 1, 1)),
        ("2026-12-18T02:00:00Z", "America/New_York", "明天", date(2026, 12, 18)),
        ("2026-12-17T15:59:00Z", "Asia/Shanghai", "明天", date(2026, 12, 18)),
        ("2026-12-17T16:01:00Z", "Asia/Shanghai", "明天", date(2026, 12, 19)),
        ("2026-12-17T02:00:00Z", "Asia/Shanghai", "今天上午提交", date(2026, 12, 17)),
    ],
)
def test_raw_relative_deadlines_use_message_local_day(received_at, timezone_name, deadline, expected):
    result = resolve_calendar_deadline(
        deadline, received_at=datetime.fromisoformat(received_at), timezone_name=timezone_name,
    )

    assert result == expected
    assert not isinstance(result, datetime)


@pytest.mark.parametrize(
    "deadline",
    [None, "", "未明确标注", "待确认", "2026-02-30", "2026-12-23T25:30Z", "下周五", "12月23日", "2026-12-23、2026-12-24", "明天（2026-12-23）", "9999-12-31"],
)
def test_uncertain_invalid_or_unrepresentable_deadlines_are_counted_and_skipped(deadline):
    result = _render([_todo(), _todo(task="不能安排的任务", deadline=deadline)])

    assert result.exported_count == 1
    assert result.skipped_count == 1
    assert _unfold(result.content).count("BEGIN:VEVENT\r\n") == 1
    assert "不能安排的任务" not in _unfold(result.content)


@pytest.mark.parametrize(
    ("received_at", "timezone_name"),
    [
        (None, "Asia/Shanghai"),
        (datetime(2026, 12, 17, 10), "Asia/Shanghai"),
        (STAMP, ""),
        (STAMP, "Mars/Olympus"),
    ],
)
def test_relative_deadlines_need_valid_source_time_and_timezone(received_at, timezone_name):
    result = _render([_todo(deadline="明天", received_at=received_at)], timezone_name=timezone_name)

    assert result.exported_count == 0
    assert result.skipped_count == 1


def test_text_escaping_prevents_property_injection_and_preserves_original_evidence():
    task = "核对,版本;路径\\清单\r\nBEGIN:VEVENT"
    evidence = "第一行\r\n第二行\r第三行\nEND:VCALENDAR,;\\"
    result = _render([_todo(task=task, owner="林,晓;\\", evidence=evidence)])
    calendar = _unfold(result.content)

    assert "SUMMARY:核对\\,版本\\;路径\\\\清单\\nBEGIN:VEVENT\r\n" in calendar
    assert "负责人：林\\,晓\\;\\\\\\n" in calendar
    assert "原文证据：\\n第一行\\n第二行\\n第三行\\nEND:VCALENDAR\\,\\;\\\\\r\n" in calendar
    assert calendar.split("\r\n").count("BEGIN:VEVENT") == 1
    assert calendar.count("\r\nEND:VCALENDAR\r\n") == 1


def test_utf8_lines_fold_by_octets_without_splitting_chinese_or_emoji():
    task = "中文发布清单🙂" * 40
    result = _render([_todo(task=task, evidence="证据📌" * 100)])

    assert result.content.endswith(b"\r\n")
    assert b"\n" not in result.content.replace(b"\r\n", b"")
    assert b"\r" not in result.content.replace(b"\r\n", b"")
    assert b"\r\n " in result.content
    for line in result.content.split(b"\r\n"):
        assert len(line) <= 75
        line.decode("utf-8")
    assert f"SUMMARY:{task}\r\n" in _unfold(result.content)


def test_uid_is_stable_across_exports_and_dtstamp_uses_export_time():
    todo = _todo()
    first = _render([todo])
    second = render_todo_calendar(
        [_todo(task="另一事项"), todo], account_id="account-a", group_id="group-a",
        generated_at=STAMP + timedelta(days=2),
    )

    assert _property(first.content, "UID") in _unfold(second.content)
    assert _property(first.content, "DTSTAMP") == "DTSTAMP:20261221T123000Z"
    assert "DTSTAMP:20261223T123000Z\r\n" in _unfold(second.content)


@pytest.mark.parametrize(
    "change",
    [{"account_id": "account-b"}, {"group_id": "group-b"}],
)
def test_uid_separates_accounts_and_groups(change):
    options = {"account_id": "account-a", "group_id": "group-a", "generated_at": STAMP}
    first = _render([_todo()])
    second = render_todo_calendar([_todo()], **(options | change))

    assert _property(first.content, "UID") != _property(second.content, "UID")


@pytest.mark.parametrize("changes", [{"task": "其他待办"}, {"message_id": "message-b"}])
def test_uid_distinguishes_tasks_and_original_messages(changes):
    first = _render([_todo()])
    second = _render([replace(_todo(), **changes)])

    assert _property(first.content, "UID") != _property(second.content, "UID")


def test_uid_distinguishes_identical_tasks_in_one_message():
    first = _todo(task_index=1)
    second = _todo(task_index=2)

    result = _render([first, second])
    uids = [line for line in _unfold(result.content).split("\r\n") if line.startswith("UID:")]

    assert len(uids) == 2
    assert len(set(uids)) == 2


def test_missing_source_timestamp_uses_explicit_export_stamp_not_deadline_time():
    result = _render([_todo(received_at=None)])

    assert "DTSTAMP:20261221T123000Z\r\n" in _unfold(result.content)


def test_serializer_rejects_timezone_free_export_stamp():
    with pytest.raises(ValueError, match="必须包含时区"):
        render_todo_calendar([], account_id="account-a", group_id="group-a", generated_at=datetime(2026, 12, 21))
