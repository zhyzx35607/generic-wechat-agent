from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from icalendar import Calendar

from G4W.wechat.commands import CommandRouter
from G4W.wechat.group_digest import GroupMessageStore


def _message(
    message_id,
    text,
    *,
    sender_id="member-a",
    received_at="2026-12-17T02:00:00Z",
    account_id="account-a",
    group_id="group-a",
):
    return {
        "accountId": account_id,
        "groupId": group_id,
        "messageId": message_id,
        "senderId": sender_id,
        "receivedAt": received_at,
        "text": text,
    }


def _router(tmp_path, messages, *, sender_id="member-a", member_names=None):
    store = GroupMessageStore(tmp_path / "group-messages.json")
    for message in messages:
        store.record(
            message["accountId"],
            message["groupId"],
            message["messageId"],
            message["senderId"],
            message["receivedAt"],
            message["text"],
        )

    profiles = SimpleNamespace(
        read=lambda: {
            "senders": {
                member_id: {"userName": name}
                for member_id, name in (member_names or {}).items()
            }
        }
    )
    service = SimpleNamespace(
        group_messages=store,
        config=SimpleNamespace(state_dir=tmp_path, group_digest_timezone="Asia/Shanghai"),
        controller=SimpleNamespace(profiles=profiles),
        conversations=SimpleNamespace(binding_key=lambda *_args: "binding-a"),
    )
    router = CommandRouter(service)
    binding = {"accountId": "account-a", "senderId": sender_id, "groupId": "group-a"}
    return router, binding, store


def _path_from_reply(reply, prefix):
    line = next(line for line in reply.splitlines() if line.startswith(prefix))
    return Path(line.removeprefix(prefix))


def _events(calendar_path):
    calendar = Calendar.from_ical(calendar_path.read_bytes())
    return calendar, calendar.walk("VEVENT")


def test_calendar_export_is_opt_in_and_router_exports_date_and_time_events(tmp_path):
    messages = [
        _message(
            "date-task",
            "待办：发布验收报告；负责人：ID:member-a；期限：2026-12-23。",
        ),
        _message(
            "timed-task",
            "待办：参加发布复盘；负责人：ID:member-a；期限：2026-12-24T09:30:00+08:00。",
        ),
        _message(
            "other-group-task",
            "待办：其他群任务；负责人：ID:member-a；期限：2026-12-25。",
            group_id="group-b",
        ),
        _message(
            "other-account-task",
            "待办：其他账号任务；负责人：ID:member-a；期限：2026-12-26。",
            account_id="account-b",
        ),
    ]
    router, binding, store = _router(tmp_path, messages)
    original_store = (tmp_path / "group-messages.json").read_bytes()

    default_reply = router.execute(binding, "/群摘要 2026-12-17")
    default_markdown_path = _path_from_reply(default_reply, "📄 Markdown 导出路径：")

    assert default_markdown_path.is_file()
    assert not (tmp_path / "group-calendars").exists()
    assert "导出日历" not in default_reply

    export_reply = router.execute(binding, "/群摘要 2026-12-17 导出日历")
    markdown_path = _path_from_reply(export_reply, "📄 Markdown 导出路径：")
    calendar_path = _path_from_reply(export_reply, "📅 日历导出路径：")
    calendar, events = _events(calendar_path)
    event_by_summary = {str(event["SUMMARY"]): event for event in events}

    assert markdown_path.read_text(encoding="utf-8") == default_markdown_path.read_text(encoding="utf-8")
    assert calendar_path.parent == tmp_path / "group-calendars"
    assert "已导出：2 条；跳过：0 条" in export_reply
    assert set(event_by_summary) == {"发布验收报告", "参加发布复盘"}
    assert event_by_summary["发布验收报告"]["DTSTART"].dt.isoformat() == "2026-12-23"
    assert event_by_summary["发布验收报告"]["DTEND"].dt.isoformat() == "2026-12-24"
    assert event_by_summary["参加发布复盘"]["DTSTART"].dt == datetime(2026, 12, 24, 1, 30, tzinfo=timezone.utc)
    assert "原文证据" in str(event_by_summary["发布验收报告"]["DESCRIPTION"])
    assert "其他群任务" not in calendar.to_ical().decode("utf-8")
    assert "其他账号任务" not in calendar.to_ical().decode("utf-8")
    assert (tmp_path / "group-messages.json").read_bytes() == original_store
    assert store.list_for_group("account-a", "group-a") == messages[:2]


def test_calendar_export_respects_owner_selectors_from_the_formal_router(tmp_path):
    messages = [
        _message(
            "owner-a-task",
            "待办：准备负责人甲的发布材料；负责人：ID:member-a；期限：2026-12-23。",
        ),
        _message(
            "owner-b-task",
            "待办：准备负责人乙的发布材料；负责人：ID:member-b；期限：2026-12-24。",
            sender_id="member-b",
        ),
    ]
    router, binding, _store = _router(
        tmp_path, messages, member_names={"member-a": "林晓", "member-b": "陈平"},
    )

    for selector in ("自己", "ID:member-a", "姓名:林晓"):
        reply = router.execute(
            binding,
            f"/群摘要 2026-12-17 负责人 {selector} 导出日历",
        )
        calendar_path = _path_from_reply(reply, "📅 日历导出路径：")
        _calendar, events = _events(calendar_path)

        assert [str(event["SUMMARY"]) for event in events] == ["准备负责人甲的发布材料"]
        assert "已导出：1 条；跳过：0 条" in reply


def test_calendar_export_rejects_combining_lookup_and_export_before_writing_files(tmp_path):
    router, binding, _store = _router(
        tmp_path,
        [_message("lookup-task", "待办：回查冲突；负责人：ID:member-a；期限：2026-12-23。")],
    )

    reply = router.execute(binding, "/群摘要 2026-12-17 回查 1 导出日历")

    assert "导出日历与回查 <编号> 不能同时使用" in reply
    assert not (tmp_path / "group-digests").exists()
    assert not (tmp_path / "group-calendars").exists()


def test_calendar_export_with_no_eligible_deadlines_does_not_create_calendar_file(tmp_path):
    router, binding, _store = _router(
        tmp_path,
        [_message("undated-task", "待办：没有明确期限的工作；负责人：ID:member-a。")],
    )

    reply = router.execute(binding, "/群摘要 2026-12-17 导出日历")

    assert "已导出：0 条；跳过：1 条" in reply
    assert "没有可导出的明确日期，未生成日历文件" in reply
    assert "📅 日历导出路径：" not in reply
    assert not (tmp_path / "group-calendars").exists()
    assert _path_from_reply(reply, "📄 Markdown 导出路径：").is_file()
