from copy import deepcopy
from datetime import date, datetime
from pathlib import Path

import pytest

from G4W.wechat.group_digest import (
    create_group_digest,
    parse_date_range,
    parse_digest_arguments,
    render_markdown,
)


def _message(message_id, text, sender_id="member-b", timestamp="2026-12-17T02:00:00Z", **scope):
    return {
        "accountId": scope.get("account_id", "account-a"),
        "groupId": scope.get("group_id", "group-a"),
        "messageId": message_id,
        "senderId": sender_id,
        "receivedAt": timestamp,
        "text": text,
    }


def _exported_markdown(reply):
    prefix = "📄 Markdown 导出路径："
    path_line = next(line for line in reply.splitlines() if line.startswith(prefix))
    exported_path = Path(path_line.removeprefix(prefix))
    markdown = exported_path.read_text(encoding="utf-8")
    assert reply.partition(prefix)[0].rstrip("\n") == markdown.rstrip("\n")
    return exported_path, markdown


def _todo_lines(markdown):
    before, separator, section = markdown.partition("## 待办事项\n")
    assert before and separator
    section = section.split("\n## ", 1)[0]
    return [line for line in section.splitlines() if line.startswith("- ") and "（来源：" in line]


@pytest.mark.parametrize(
    ("arguments", "start", "end", "selector"),
    [
        ("2026-12-17", date(2026, 12, 17), date(2026, 12, 17), ""),
        ("2026-12-17 2026-12-18", date(2026, 12, 17), date(2026, 12, 18), ""),
        ("2026-12-17 负责人 自己", date(2026, 12, 17), date(2026, 12, 17), "自己"),
        (
            "2026-12-17 2026-12-18 负责人 ID:member-a",
            date(2026, 12, 17), date(2026, 12, 18), "ID:member-a",
        ),
        ("2026-12-17 负责人 姓名:林晓", date(2026, 12, 17), date(2026, 12, 17), "姓名:林晓"),
        (" 2026-12-17\t负责人  ID:member-a  ", date(2026, 12, 17), date(2026, 12, 17), "ID:member-a"),
    ],
)
def test_parse_digest_arguments_accepts_dates_and_explicit_owner_selectors(arguments, start, end, selector):
    assert parse_digest_arguments(arguments) == (start, end, selector)


@pytest.mark.parametrize(
    "arguments",
    [
        "",
        "2026-2-03",
        "2026-02-30",
        "2026-12-18 2026-12-17",
        "2026-12-17 2026-12-18 2026-12-19",
        "负责人 自己",
        "2026-12-17 自己",
        "2026-12-17 负责人",
        "2026-12-17 负责人 member-a",
        "2026-12-17 负责人 ID:",
        "2026-12-17 负责人 姓名:",
        "2026-12-17 负责人 自己 extra",
        "2026-12-17 负责人 ID:member-a 2026-12-18",
        "2026-12-17 负责人 自己 负责人 ID:member-a",
    ],
)
def test_parse_digest_arguments_rejects_malformed_dates_and_owner_filters(arguments):
    with pytest.raises(ValueError):
        parse_digest_arguments(arguments)


@pytest.mark.parametrize("arguments", ["2026-12-17", "2026-12-17 2026-12-18"])
def test_legacy_date_parser_keeps_its_two_value_result(arguments):
    assert parse_date_range(arguments) == parse_digest_arguments(arguments)[:2]


def test_unfiltered_export_preserves_the_existing_full_digest(tmp_path):
    source = "主题：项目上线。决定：按计划上线。待办：发布公告；负责人：林晓；期限：2026-12-23。"
    records = [
        _message("assigned", source),
        _message("unassigned", "待办：复核监控。", "member-a", "2026-12-17T03:00:00Z"),
        _message("ordinary", "普通讨论仍须保留。", "member-a", "2026-12-17T04:00:00Z"),
    ]
    expected = render_markdown(
        "group-a", date(2026, 12, 17), date(2026, 12, 17),
        [
            (datetime.fromisoformat(record["receivedAt"]), record["senderId"], record["text"], record["messageId"])
            for record in records
        ],
        timezone_name="Asia/Shanghai",
    )

    reply = create_group_digest(
        records, "account-a", "group-a", "2026-12-17", tmp_path,
        timezone_name="Asia/Shanghai", sender_id="member-a", member_names={"member-a": "林晓"},
    )
    exported_path, markdown = _exported_markdown(reply)

    assert exported_path.parent == tmp_path / "group-digests"
    assert markdown == expected
    assert "## 讨论主题" in markdown and "## 已确认决定" in markdown
    assert "发布公告；负责人：林晓；期限：2026-12-23" in markdown
    assert "复核监控；负责人：未明确标注；期限：未明确标注" in markdown
    assert "普通讨论仍须保留。" in markdown
    assert "负责人筛选" not in markdown
    assert "未分配事项：" not in markdown


@pytest.mark.parametrize("selector", ["自己", "ID:member-a"])
def test_self_and_id_filters_match_only_exact_explicit_owners_not_message_authors(tmp_path, selector):
    records = [
        _message("member-a-seen", "大家好", "member-a"),
        _message("member-b-seen", "收到", "member-b"),
        _message("prefixed-id", "待办：前缀ID任务；负责人：ID:member-a；期限：2026-12-23。"),
        _message("bare-id", "待办：裸ID任务；负责人：member-a；期限：2026-12-24。"),
        _message("other-member", "待办：他人任务；负责人：ID:member-b。", "member-a"),
        _message("substring-id", "待办：近似ID任务；负责人：ID:member-ab。"),
        _message("case-id", "待办：大小写不同ID任务；负责人：ID:MEMBER-A。"),
        _message("unassigned", "待办：没有负责人任务。", "member-a"),
        _message("other-account", "待办：其他账号任务；负责人：member-a。", account_id="account-b"),
        _message("other-group", "待办：其他群任务；负责人：member-a。", group_id="group-b"),
        _message("outside-range", "待办：其他日期任务；负责人：member-a。", timestamp="2026-12-18T02:00:00Z"),
    ]
    original_records = deepcopy(records)

    reply = create_group_digest(
        records, "account-a", "group-a", f"2026-12-17 负责人 {selector}", tmp_path,
        sender_id="member-a", timezone_name="Asia/Shanghai",
    )
    exported_path, markdown = _exported_markdown(reply)
    actions = _todo_lines(markdown)

    assert exported_path.is_file()
    assert len(actions) == 2
    assert any("前缀ID任务；负责人：ID:member-a；期限：2026-12-23" in line for line in actions)
    assert any("裸ID任务；负责人：member-a；期限：2026-12-24" in line for line in actions)
    assert "未分配事项：1 条" in markdown
    for excluded in ("他人任务", "近似ID任务", "大小写不同ID任务", "没有负责人任务", "其他账号任务", "其他群任务", "其他日期任务"):
        assert excluded not in markdown
    assert records == original_records


@pytest.mark.parametrize("selector", ["自己", "ID:member-a", "姓名:林晓"])
def test_name_mapping_resolves_observed_member_and_preserves_exact_name_matching(tmp_path, selector):
    records = [
        _message("member-a-seen", "大家好", "member-a"),
        _message("member-b-seen", "收到", "member-b"),
        _message("named", "待办：姓名任务；负责人：林晓；期限：2026-12-23。"),
        _message("identified", "待办：ID任务；负责人：ID:member-a。"),
        _message("bare", "待办：裸标识任务；负责人：member-a。"),
        _message("other-name", "待办：近似姓名任务；负责人：林晓敏。"),
    ]

    reply = create_group_digest(
        records, "account-a", "group-a", f"2026-12-17 负责人 {selector}", tmp_path,
        sender_id="member-a", member_names={"member-a": "林晓", "member-b": "林晓敏"},
    )
    _exported_path, markdown = _exported_markdown(reply)
    actions = _todo_lines(markdown)

    assert len(actions) == 3
    assert any("姓名任务；负责人：林晓" in line for line in actions)
    assert any("ID任务；负责人：ID:member-a" in line for line in actions)
    assert any("裸标识任务；负责人：member-a" in line for line in actions)
    assert "近似姓名任务" not in markdown


def test_multi_task_message_keeps_only_the_selected_task_owner_deadline_and_evidence(tmp_path):
    selected_block = "待办：核对公告；负责人：member-a；期限：明天交付。"
    other_block = "待办：验证回滚；负责人：member-b；期限：2026-12-25。"
    unassigned_block = "待办：检查监控。"
    source = "\n".join([selected_block, other_block, unassigned_block])

    reply = create_group_digest(
        [_message("shared-message", source, "reporter")],
        "account-a", "group-a", "2026-12-17 负责人 自己", tmp_path,
        sender_id="member-a", timezone_name="Asia/Shanghai",
    )
    _exported_path, markdown = _exported_markdown(reply)
    actions = _todo_lines(markdown)

    assert len(actions) == 1
    assert "核对公告；负责人：member-a；期限：明天交付（2026-12-18）" in actions[0]
    assert "来源：2026-12-17 10:00:00 · reporter · 消息 ID：`shared-message`" in actions[0]
    assert selected_block in markdown
    assert "原文证据" in markdown
    assert "未分配事项：1 条" in markdown
    for excluded in ("验证回滚", "member-b", "2026-12-25", "检查监控"):
        assert excluded not in reply


@pytest.mark.parametrize(
    ("selector", "sender_id", "included", "excluded"),
    [
        ("自己", "member-a", "核对公告", "验证回滚"),
        ("ID:member-b", "reporter", "验证回滚", "核对公告"),
    ],
)
def test_preceding_owner_fields_stay_with_their_own_task_block(
    tmp_path, selector, sender_id, included, excluded,
):
    source = (
        "负责人：ID:member-a；待办：核对公告；期限：明天。"
        "负责人：ID:member-b；待办：验证回滚；期限：2026-12-25。"
    )

    reply = create_group_digest(
        [_message("scoped-message", source, "reporter")],
        "account-a", "group-a", f"2026-12-17 负责人 {selector}", tmp_path,
        sender_id=sender_id, timezone_name="Asia/Shanghai",
    )
    _exported_path, markdown = _exported_markdown(reply)
    actions = _todo_lines(markdown)

    assert len(actions) == 1
    assert included in actions[0]
    assert "scoped-message" in actions[0]
    assert excluded not in reply


def test_filtered_single_task_preserves_original_evidence_whitespace_and_message_id(tmp_path):
    source = "  待办：提交上线说明；负责人：ID:member-a；期限：2026-12-23。  \n补充说明：保留原文与标点！"

    reply = create_group_digest(
        [_message("evidence-message", source, "reporter")],
        "account-a", "group-a", "2026-12-17 负责人 ID:member-a", tmp_path,
    )
    _exported_path, markdown = _exported_markdown(reply)
    actions = _todo_lines(markdown)

    assert len(actions) == 1
    assert "消息 ID：`evidence-message`" in actions[0]
    assert "reporter" in actions[0]
    for original_line in source.splitlines():
        assert f"  > {original_line}" in markdown


@pytest.mark.parametrize(
    ("timestamp", "digest_date", "timezone_name", "expected_deadline"),
    [
        ("2026-01-31T12:00:00+08:00", "2026-01-31", "Asia/Shanghai", "明天交付（2026-02-01）"),
        ("2026-12-31T12:00:00+08:00", "2026-12-31", "Asia/Shanghai", "明天交付（2027-01-01）"),
        ("2026-12-18T02:00:00Z", "2026-12-17", "America/New_York", "明天交付（2026-12-18）"),
        ("2026-12-17T02:00:00Z", "2026-12-17", "", "明天交付（日期不确定：未配置时区）"),
        ("2026-12-17T02:00:00Z", "2026-12-17", "Mars/Olympus", "明天交付（日期不确定：配置的时区无效）"),
        ("2026-12-17T10:00:00", "2026-12-17", "Asia/Shanghai", "明天交付（日期不确定：原消息时间缺少时区）"),
        ("", "2026-12-17", "Asia/Shanghai", "明天交付（日期不确定：缺少有效的原消息时间）"),
    ],
)
def test_filtered_tasks_keep_existing_relative_deadline_rules(
    tmp_path, timestamp, digest_date, timezone_name, expected_deadline,
):
    source = "待办：按时提交；负责人：member-a；期限：明天交付。"
    reply = create_group_digest(
        [_message("relative-deadline", source, timestamp=timestamp)],
        "account-a", "group-a", f"{digest_date} 负责人 ID:member-a", tmp_path,
        timezone_name=timezone_name,
    )
    _exported_path, markdown = _exported_markdown(reply)

    assert f"按时提交；负责人：member-a；期限：{expected_deadline}" in _todo_lines(markdown)[0]
    assert source in markdown
    assert "消息 ID：`relative-deadline`" in markdown


def test_unassigned_and_ambiguous_names_are_counted_without_becoming_the_senders_tasks(tmp_path):
    records = [
        _message("member-a-seen", "你好", "member-a"),
        _message("member-b-seen", "你好", "member-b"),
        _message("ambiguous", "待办：同名任务；负责人：林晓。", "member-a"),
        _message("unassigned", "待办：未指定任务。", "member-a"),
        _message("assigned", "待办：明确ID任务；负责人：member-a。", "member-b"),
    ]

    reply = create_group_digest(
        records, "account-a", "group-a", "2026-12-17 负责人 自己", tmp_path,
        sender_id="member-a", member_names={"member-a": "林晓", "member-b": "林晓"},
    )
    _exported_path, markdown = _exported_markdown(reply)

    assert len(_todo_lines(markdown)) == 1
    assert "明确ID任务；负责人：member-a" in _todo_lines(markdown)[0]
    assert "未分配事项：1 条" in markdown
    assert "身份待确认：1 条" in markdown
    assert "同名任务" not in markdown
    assert "未指定任务" not in markdown


def test_no_matching_owner_returns_an_explicit_notice_without_other_members_task_text(tmp_path):
    reply = create_group_digest(
        [
            _message("other-owner", "待办：其他成员敏感任务；负责人：member-b。"),
            _message("unassigned", "待办：未分配敏感任务。", "member-a"),
        ],
        "account-a", "group-a", "2026-12-17 负责人 ID:member-a", tmp_path,
        sender_id="member-a",
    )

    assert "未找到该负责人匹配的待办事项。" in reply
    assert "未分配事项：1 条" in reply
    assert "其他成员敏感任务" not in reply
    assert "未分配敏感任务" not in reply


def test_filtered_empty_date_range_keeps_no_message_notice_and_creates_no_export(tmp_path):
    reply = create_group_digest(
        [_message("outside-range", "待办：其他日期任务；负责人：member-a。", timestamp="2026-12-18T02:00:00Z")],
        "account-a", "group-a", "2026-12-17 负责人 自己", tmp_path,
        sender_id="member-a",
    )

    assert "没有本群已记录的消息" in reply
    assert "未生成摘要文件" in reply
    assert not (tmp_path / "group-digests").exists()
