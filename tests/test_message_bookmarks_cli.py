import json
import sys

import pytest

from G4W.cli.main import main
from generic_wechat_agent.service_inbox import ServiceInboxStore


def _run_cli(monkeypatch, capsys, *arguments):
    monkeypatch.setattr(sys, "argv", ["python -m G4W", *arguments])
    main()
    return capsys.readouterr().out


def test_message_bookmark_cli_create_filter_context_update_delete_and_empty(
    tmp_path, monkeypatch, capsys,
):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("G4W_STATE_DIR", str(state_dir))
    inbox = ServiceInboxStore(state_dir)
    conversation = inbox.request_handoff(
        "openid-bookmark-cli",
        "客户问题。",
        "bookmark-cli-customer",
        "2026-12-09T08:00:00+00:00",
    )
    inbox.claim(conversation["id"], "客服甲")
    inbox.record_sent_reply(
        conversation["id"],
        "客服甲",
        "客服回复。",
        "微信公众号客服",
        "bookmark-cli-operator",
        sent_at="2026-12-09T09:00:00+00:00",
    )

    customer = json.loads(_run_cli(
        monkeypatch,
        capsys,
        "bookmark",
        "--conversation",
        conversation["id"],
        "--message-index",
        "0",
        "--note",
        "等待跟进。",
        "--tag",
        "order",
    ))
    operator = json.loads(_run_cli(
        monkeypatch,
        capsys,
        "bookmark",
        "--conversation",
        conversation["id"],
        "--message-index",
        "1",
        "--note",
        "待复核。",
    ))

    assert customer["text"] == "客户问题。"
    assert customer["note"] == "等待跟进。"
    assert operator["text"] == "客服回复。"

    filtered = _run_cli(
        monkeypatch,
        capsys,
        "bookmarks",
        "--conversation",
        conversation["id"],
        "--sender",
        "客服甲",
        "--start-time",
        "2026-12-09",
        "--end-time",
        "2026-12-09",
        "--context-window",
        "1",
    )
    assert filtered.count("消息第") == 1
    assert f"收藏ID：{operator['id']}" in filtered
    assert "客服回复。" in filtered
    assert "收藏消息 · 客服（客服甲）" in filtered
    assert "第 1 条 · 客户" in filtered

    updated = _run_cli(
        monkeypatch,
        capsys,
        "bookmark-note",
        "--bookmark-id",
        operator["id"],
        "--note",
        "已经复核。",
    )
    assert "收藏备注已更新" in updated
    listed = _run_cli(monkeypatch, capsys, "bookmarks")
    assert f"收藏ID：{customer['id']}" in listed
    assert f"收藏ID：{operator['id']}" in listed
    assert "已经复核。" in listed

    deleted = _run_cli(
        monkeypatch,
        capsys,
        "unbookmark",
        "--bookmark-id",
        operator["id"],
    )
    assert "已取消收藏" in deleted
    empty = _run_cli(
        monkeypatch,
        capsys,
        "bookmarks",
        "--sender",
        "客服甲",
    )
    assert empty.strip() == "没有找到匹配收藏。请检查会话、发送者和时间范围。"


@pytest.mark.parametrize("missing_source", ["conversation", "messages"])
def test_message_bookmark_cli_lists_snapshots_when_source_is_missing(
    tmp_path, monkeypatch, capsys, missing_source,
):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("G4W_STATE_DIR", str(state_dir))
    inbox = ServiceInboxStore(state_dir)
    conversation = inbox.request_handoff(
        "openid-bookmark-missing-source", "首条快照。", "missing-source-0",
    )
    inbox.append_customer_message(
        "openid-bookmark-missing-source", "第二条快照。", "missing-source-1",
    )
    bookmarks = []
    for message_index in range(2):
        bookmarks.append(json.loads(_run_cli(
            monkeypatch, capsys,
            "bookmark", "--conversation", conversation["id"],
            "--message-index", str(message_index), "--note", "保留备注。",
        )))

    if missing_source == "conversation":
        inbox._store.write({"conversations": []})
    else:
        inbox._store.update(lambda state: state["conversations"][0].update(messages=[]))

    listed = _run_cli(monkeypatch, capsys, "bookmarks")

    for bookmark in bookmarks:
        assert f"收藏ID：{bookmark['id']}" in listed
        assert bookmark["text"] in listed
    assert listed.count("保留备注。") == 2
    assert listed.count("上下文不可用。") == 2
