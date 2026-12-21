from pathlib import Path

from G4W.wechat.group_digest import create_group_digest


def _message(message_id, text, timestamp, *, account_id="account-a", group_id="group-a", sender_id="member-b"):
    return {
        "accountId": account_id,
        "groupId": group_id,
        "messageId": message_id,
        "senderId": sender_id,
        "receivedAt": timestamp,
        "text": text,
    }


def test_owner_lookup_uses_filtered_todo_number_and_keeps_only_scoped_neighbors(tmp_path):
    records = [
        _message("next", "下一条消息：核对最终报告。", "2026-12-17T02:03:00Z"),
        _message(
            "target", "待办：发布正式公告；负责人：ID:member-a；期限：明天。",
            "2026-12-17T02:02:00Z",
        ),
        _message("previous", "上一条消息：版本已经冻结。", "2026-12-17T02:01:00Z"),
        _message(
            "other-owner", "待办：另一个负责人的任务；负责人：ID:member-b。",
            "2026-12-17T02:00:00Z",
        ),
        _message(
            "other-account", "其他账号敏感消息。", "2026-12-17T02:01:30Z", account_id="account-b",
        ),
        _message(
            "other-group", "其他群敏感消息。", "2026-12-17T02:01:30Z", group_id="group-b",
        ),
        _message("outside-date", "范围外敏感消息。", "2026-12-18T02:01:30Z"),
    ]

    reply = create_group_digest(
        records,
        "account-a",
        "group-a",
        "2026-12-17 负责人 ID:member-a 回查 1",
        tmp_path,
        timezone_name="Asia/Shanghai",
        sender_id="requester",
    )

    assert "待办编号：1" in reply
    assert "发布正式公告" in reply
    assert "> 待办：发布正式公告；负责人：ID:member-a；期限：明天。" in reply
    assert "上一条 · 2026-12-17 10:01:00" in reply
    assert "> 上一条消息：版本已经冻结。" in reply
    assert "下一条 · 2026-12-17 10:03:00" in reply
    assert "> 下一条消息：核对最终报告。" in reply
    for excluded in ("另一个负责人的任务", "其他账号敏感消息", "其他群敏感消息", "范围外敏感消息"):
        assert excluded not in reply
    assert "Markdown 导出路径" not in reply
    assert not (Path(tmp_path) / "group-digests").exists()


def test_owner_lookup_rejects_ambiguous_message_ids(tmp_path):
    records = [
        _message("duplicate", "待办：第一个来源；负责人：ID:member-a。", "2026-12-17T02:00:00Z"),
        _message("duplicate", "待办：重复来源；负责人：ID:member-a。", "2026-12-17T02:01:00Z"),
    ]

    reply = create_group_digest(
        records,
        "account-a",
        "group-a",
        "2026-12-17 负责人 ID:member-a 回查 1",
        tmp_path,
        sender_id="requester",
    )

    assert "来源消息无法唯一定位，无法回查原文" in reply
    assert "第一个来源" not in reply
    assert "重复来源" not in reply


def test_owner_lookup_rejects_missing_message_ids_and_unknown_numbers(tmp_path):
    records = [
        _message(" ", "待办：没有来源 ID；负责人：ID:member-a。", "2026-12-17T02:00:00Z"),
    ]

    missing_id_reply = create_group_digest(
        records,
        "account-a",
        "group-a",
        "2026-12-17 负责人 ID:member-a 回查 1",
        tmp_path,
        sender_id="requester",
    )
    unknown_number_reply = create_group_digest(
        records,
        "account-a",
        "group-a",
        "2026-12-17 负责人 ID:member-a 回查 2",
        tmp_path,
        sender_id="requester",
    )

    assert "未关联可唯一定位的原始消息，无法回查原文" in missing_id_reply
    assert "没有待办编号 2" in unknown_number_reply
    assert "Markdown 导出路径" not in missing_id_reply
    assert "Markdown 导出路径" not in unknown_number_reply


def test_unfiltered_lookup_numbers_all_todos_by_selected_date_order(tmp_path):
    records = [
        _message("later", "待办：第二项。", "2026-12-17T03:00:00Z"),
        _message("earlier", "待办：第一项。", "2026-12-17T02:00:00Z"),
    ]

    reply = create_group_digest(
        records, "account-a", "group-a", "2026-12-17 回查 2", tmp_path,
    )

    assert "待办事项：第二项；负责人：未明确标注；期限：未明确标注" in reply
    assert "> 待办：第二项。" in reply
    assert "消息 ID：`later`" in reply
    assert "### 上一条 ·" in reply
    assert "> 待办：第一项。" in reply


def test_owner_lookup_matches_chronological_numbering_after_input_reordering(tmp_path):
    records = [
        _message(
            "later", "待办：后续核对；负责人：ID:member-a。", "2026-12-17T03:00:00Z",
        ),
        _message(
            "other-owner", "待办：其他人负责；负责人：ID:member-b。", "2026-12-17T02:30:00Z",
        ),
        _message(
            "earlier", "待办：先行核对；负责人：ID:member-a。", "2026-12-17T02:00:00Z",
        ),
    ]

    listing = create_group_digest(
        records, "account-a", "group-a", "2026-12-17 负责人 ID:member-a", tmp_path,
        sender_id="requester",
    )
    lookup = create_group_digest(
        records, "account-a", "group-a", "2026-12-17 负责人 ID:member-a 回查 2", tmp_path,
        sender_id="requester",
    )

    assert "- 先行核对；负责人：ID:member-a；期限：未明确标注" in listing
    assert "  回查编号：1" in listing
    assert "- 后续核对；负责人：ID:member-a；期限：未明确标注" in listing
    assert "  回查编号：2" in listing
    assert "- 其他人负责；负责人：ID:member-b；期限：未明确标注" not in listing
    assert "- 待办编号：2" in lookup
    assert "- 待办事项：后续核对；负责人：ID:member-a；期限：未明确标注" in lookup
    assert "### 待办事项：后续核对" in lookup
    assert "消息 ID：`later`" in lookup
    assert "消息 ID：`earlier`" not in lookup


def test_default_digest_keeps_unfiltered_reply_without_lookup_number_annotations(tmp_path):
    reply = create_group_digest(
        [
            _message(
                "task", "待办：沿用原清单格式；负责人：ID:member-a。", "2026-12-17T02:00:00Z",
            ),
        ],
        "account-a", "group-a", "2026-12-17", tmp_path,
    )

    assert "- 沿用原清单格式；负责人：ID:member-a；期限：未明确标注" in reply
    assert "回查编号：" not in reply
