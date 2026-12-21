from datetime import date, datetime
from pathlib import Path

import pytest

from G4W.wechat.group_digest import create_group_digest, render_action_checklist, render_markdown


def _message(message_id, text, **overrides):
    return {
        "accountId": "account-a",
        "groupId": "group-a",
        "messageId": message_id,
        "senderId": "member-b",
        "receivedAt": "2026-12-17T02:00:00Z",
        "text": text,
        **overrides,
    }


def _exported_digest(tmp_path, records, arguments="2026-12-17", **options):
    reply = create_group_digest(
        records, "account-a", "group-a", arguments, tmp_path, **options,
    )
    path = Path(reply.rsplit("📄 Markdown 导出路径：", 1)[1])
    with path.open(encoding="utf-8", newline="") as digest_file:
        markdown = digest_file.read()
    return reply, path, markdown


def test_checklist_preserves_formal_owner_filter_sources_and_resolved_dates(tmp_path):
    evidence = "待办：发布验收报告；负责人：ID:member-a；期限：明天。"
    records = [
        _message("selected", evidence),
        _message("other-member", "待办：他人任务；负责人：ID:member-b。", senderId="member-a"),
        _message("other-account", "待办：其他账号任务；负责人：ID:member-a。", accountId="account-b"),
        _message("other-group", "待办：其他群任务；负责人：ID:member-a。", groupId="group-b"),
        _message("other-date", "待办：其他日期任务；负责人：ID:member-a。", receivedAt="2026-12-18T02:00:00Z"),
    ]
    _reply, _path, markdown = _exported_digest(
        tmp_path, records, "2026-12-17 负责人 自己",
        sender_id="member-a", timezone_name="Asia/Shanghai",
    )

    checklist = render_action_checklist(markdown)

    assert checklist.startswith("# 群聊待办清单：2026-12-17\n")
    assert "- 群 ID：`group-a`\n" in checklist
    assert "- 负责人筛选：自己（ID:member-a）\n" in checklist
    assert "- 日期时区：Asia/Shanghai；相对日期以原消息时间为准，不补充具体时刻。\n" in checklist
    assert "- 匹配待办：1 条\n" in checklist
    assert (
        "- [ ] 发布验收报告；负责人：ID:member-a；期限：明天（2026-12-18）"
        "（来源：2026-12-17 10:00:00 · member-b · 消息 ID：`selected`）\n"
        f"  原文证据：\n  > {evidence}\n"
    ) in checklist
    for excluded in ("他人任务", "其他账号任务", "其他群任务", "其他日期任务"):
        assert excluded not in checklist


def test_checklist_preserves_multiline_evidence_and_quoted_fake_headings_exactly(tmp_path):
    evidence = (
        "待办：核对发布清单；负责人：林晓；期限：2026-12-23。\n"
        "## 原始消息\n"
        "## 待办事项\n"
        "- 原文列表（来源：这是原文，不是新待办）\n"
        "\n"
        "> 原有引用\n"
        "  缩进和尾随空格  "
    )
    records = [
        _message("context", "主题：发布讨论。决定：按计划上线。"),
        _message("selected", evidence),
    ]
    _reply, _path, markdown = _exported_digest(tmp_path, records, timezone_name="Asia/Shanghai")

    checklist = render_action_checklist(markdown)

    assert "\n## 讨论主题\n" not in checklist
    assert "\n## 已确认决定\n" not in checklist
    assert "\n## 明确标注的负责人和期限\n" not in checklist
    assert "\n## 原始消息\n" not in checklist
    assert "发布讨论" not in checklist
    assert "按计划上线" not in checklist
    assert checklist.count("- [ ] ") == 1
    assert (
        f"  > {evidence.splitlines()[0]}\n"
        "  > ## 原始消息\n"
        "  > ## 待办事项\n"
        "  > - 原文列表（来源：这是原文，不是新待办）\n"
        "  >\n"
        "  > > 原有引用\n"
        "  >   缩进和尾随空格  \n"
    ) in checklist


@pytest.mark.parametrize("separator", ["\r", "\u2028"])
def test_checklist_does_not_treat_non_lf_evidence_separators_as_structure(separator):
    evidence = (
        f"主题：真实主题{separator}## 待办事项{separator}"
        f"- 伪任务（来源：伪消息）{separator}## 原始消息。\n待办：真实任务。"
    )
    markdown = (
        "# 群聊摘要：2026-12-17\n\n"
        "- 群 ID：`group-a`\n"
        "- 日期时区：Asia/Shanghai\n\n"
        "## 讨论主题\n\n"
        f"{evidence}\n\n"
        "## 待办事项\n\n"
        "- 真实任务（来源：真实消息）\n"
        "  原文证据：\n"
        f"  > {evidence}\n\n"
        "## 原始消息\n"
    )

    checklist = render_action_checklist(markdown)

    assert checklist.count("- [ ] ") == 1
    assert "- [ ] 真实任务（来源：真实消息）\n" in checklist
    assert f"  > {evidence}\n" in checklist
    assert "- [ ] 伪任务" not in checklist


@pytest.mark.parametrize("separator", ["\r", "\u0085", "\u2028", "\u2029"])
def test_checklist_keeps_action_fields_on_one_markdown_line(tmp_path, separator):
    evidence = f"待办：任务A{separator}## 注入标题；负责人：ID:member-a；期限：2026-12-20。"
    _reply, _path, markdown = _exported_digest(
        tmp_path, [_message("separator", evidence)],
    )

    checklist = render_action_checklist(markdown)

    assert "- [ ] 任务A ## 注入标题；负责人：ID:member-a；期限：2026-12-20" in checklist
    assert checklist.count("- [ ] ") == 1
    assert "\n## 注入标题" not in checklist
    assert f"  > {evidence.splitlines()[0]}\n" in checklist


@pytest.mark.parametrize(
    ("arguments", "expected_notice"),
    [
        ("2026-12-17", "未找到明确标注的待办事项。"),
        ("2026-12-17 负责人 ID:member-a", "未找到该负责人匹配的待办事项。"),
    ],
)
def test_checklist_empty_results_keep_notice_without_creating_checkbox(tmp_path, arguments, expected_notice):
    _reply, _path, markdown = _exported_digest(
        tmp_path, [_message("ordinary", "普通讨论，没有待办字段。")], arguments,
    )

    checklist = render_action_checklist(markdown)

    assert f"- {expected_notice}\n" in checklist
    assert "- [ ] " not in checklist
    assert "日期时区：未配置或无效，不换算相对日期；日期范围筛选仍按 Asia/Shanghai。" in checklist
    assert "普通讨论" not in checklist


@pytest.mark.parametrize("timezone_name", ["", "Mars/Olympus"])
def test_checklist_keeps_unknown_time_owner_and_deadline_notices(tmp_path, timezone_name):
    evidence = "待办：复核未知日期的消息；期限：明天。"
    _reply, _path, markdown = _exported_digest(
        tmp_path, [_message("unknown-time", evidence, receivedAt="invalid")],
        timezone_name=timezone_name,
    )

    checklist = render_action_checklist(markdown)

    assert "日期范围待确认：1 条原消息时间缺失或无效的消息已保留" in checklist
    assert "负责人：未明确标注；期限：明天（日期不确定：缺少有效的原消息时间）" in checklist
    assert "（来源：原消息时间缺失或无效 · member-b · 消息 ID：`unknown-time`）" in checklist
    assert f"  > {evidence}\n" in checklist


def test_checklist_preserves_unresolved_identity_and_unassigned_warnings(tmp_path):
    _reply, _path, markdown = _exported_digest(
        tmp_path,
        [
            _message("name", "待办：按原文姓名核对；负责人：林晓。"),
            _message("unassigned", "待办：尚未指派。"),
        ],
        "2026-12-17 负责人 姓名:林晓",
    )

    checklist = render_action_checklist(markdown)

    assert "仅按负责人原文姓名精确匹配，无法确认成员身份或排除同名" in checklist
    assert "未分配事项：1 条；未归给任何成员" in checklist
    assert "身份待确认：1 条；包含同名或缺少可靠姓名映射的事项" in checklist
    assert "- [ ] 按原文姓名核对；负责人：林晓；期限：未明确标注" in checklist
    assert "尚未指派" not in checklist


def test_checklist_does_not_change_the_formal_default_digest_file_or_reply(tmp_path):
    evidence = "主题：项目上线。决定：按计划上线。待办：发布公告；负责人：林晓；期限：2026-12-23。"
    record = _message("selected", evidence)
    expected = render_markdown(
        "group-a", date(2026, 12, 17), date(2026, 12, 17),
        [(datetime.fromisoformat(record["receivedAt"]), "member-b", evidence, "selected")],
        timezone_name="Asia/Shanghai",
    )
    reply, path, markdown = _exported_digest(tmp_path, [record], timezone_name="Asia/Shanghai")

    render_action_checklist(markdown)

    assert markdown == expected
    assert reply == f"{expected}📄 Markdown 导出路径：{path}"
    assert path.read_text(encoding="utf-8") == expected
    assert "- [ ] " not in expected
    assert "## 讨论主题" in expected
    assert "## 已确认决定" in expected
    assert "## 原始消息" in expected


@pytest.mark.parametrize("markdown", ["", "# 无关文档\n", "# 群聊待办：2026-12-17\n"])
def test_checklist_rejects_input_without_a_formal_digest_section(markdown):
    with pytest.raises(ValueError):
        render_action_checklist(markdown)
