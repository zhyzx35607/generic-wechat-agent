import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def demo_modules(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    actions = importlib.import_module("demo_wechat_actions")
    wrapper = importlib.import_module("demo_group_todos")
    return actions, wrapper


def _messages(*, deadline=True):
    task = "行动项：整理本地演示检查表。负责人：合成负责人甲。"
    if deadline:
        task += "期限：明天。"
    return [{
        "message_id": "demo-calendar-task",
        "group_id": "demo-calendar-group",
        "sender_id": "demo-calendar-sender",
        "text": task,
        "date": "2026-12-18",
        "hour": 9,
    }]


def test_replay_exports_only_after_explicit_calendar_request(tmp_path, demo_modules):
    actions, _wrapper = demo_modules
    ordinary_root = tmp_path / "ordinary"
    ordinary = actions.replay(ordinary_root, _messages())

    assert "calendarCommand" not in ordinary
    assert "calendarReply" not in ordinary
    assert "calendarExport" not in ordinary
    assert not list((ordinary_root / "state").rglob("*.ics"))

    calendar_root = tmp_path / "calendar"
    destination = tmp_path / "artifacts" / "todos.ics"
    exported = actions.replay(
        calendar_root,
        _messages(),
        owner="姓名:合成负责人甲",
        export_calendar=destination,
    )

    assert exported["calendarCommand"] == (
        "/群摘要 2026-12-18 2026-12-18 负责人 姓名:合成负责人甲 导出日历"
    )
    assert "已导出：1 条" in exported["calendarReply"]
    assert exported["calendarExport"] == {"path": str(destination.resolve()), "eventCount": 1}
    service_exports = list((calendar_root / "state").rglob("*.ics"))
    assert len(service_exports) == 1
    assert destination.read_bytes() == service_exports[0].read_bytes()


def test_replay_with_no_clear_deadline_leaves_calendar_destination_untouched(
    tmp_path, demo_modules,
):
    actions, _wrapper = demo_modules
    root = tmp_path / "calendar"
    destination = tmp_path / "existing.ics"
    destination.write_bytes(b"keep existing calendar")

    exported = actions.replay(root, _messages(deadline=False), export_calendar=destination)

    assert exported["calendarExport"] == {"path": None, "eventCount": 0}
    assert "已导出：0 条；跳过：1 条" in exported["calendarReply"]
    assert "未生成日历文件" in exported["calendarReply"]
    assert destination.read_bytes() == b"keep existing calendar"
    assert not list((root / "state").rglob("*.ics"))


def test_action_demo_rejects_calendar_output_aliasing_input(
    tmp_path, monkeypatch, capsys, demo_modules,
):
    actions, _wrapper = demo_modules
    input_path = tmp_path / "messages.json"
    input_path.write_text('[{"text":"合成输入"}]', encoding="utf-8")
    link_path = tmp_path / "messages-link.json"
    os.link(input_path, link_path)

    for destination in (input_path, link_path):
        monkeypatch.setattr(
            sys,
            "argv",
            ["demo_wechat_actions.py", "--input", str(input_path), "--export-calendar", str(destination)],
        )
        with pytest.raises(SystemExit) as error:
            actions.main()
        assert error.value.code == 2
        assert "不能覆盖 --input" in capsys.readouterr().err


def test_action_demo_rejects_calendar_and_markdown_output_aliases(
    tmp_path, monkeypatch, capsys, demo_modules,
):
    actions, _wrapper = demo_modules
    input_path = tmp_path / "messages.json"
    input_path.write_text('[{"text":"合成输入"}]', encoding="utf-8")
    markdown_path = tmp_path / "todos.md"
    markdown_path.write_text("existing", encoding="utf-8")
    calendar_link = tmp_path / "todos.ics"
    os.link(markdown_path, calendar_link)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "demo_wechat_actions.py",
            "--input", str(input_path),
            "--export-markdown", str(markdown_path),
            "--export-calendar", str(calendar_link),
        ],
    )

    with pytest.raises(SystemExit) as error:
        actions.main()

    assert error.value.code == 2
    assert "不能使用同一个输出文件" in capsys.readouterr().err


def test_group_todos_wrapper_forwards_calendar_without_changing_existing_filters(
    tmp_path, monkeypatch, capsys, demo_modules,
):
    _actions, wrapper = demo_modules
    commands = []

    def capture_run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(wrapper.subprocess, "run", capture_run)
    workspace = tmp_path / "workspace"
    destination = tmp_path / "calendar.ics"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "demo_group_todos.py",
            "--workspace", str(workspace),
            "--start-date", "2026-12-17",
            "--end-date", "2026-12-19",
            "--owner", "姓名:合成负责人乙",
            "--lookup-number", "4",
            "--no-export",
            "--export-calendar", str(destination),
        ],
    )

    assert wrapper.main() == 0
    command = commands[0]
    assert command[command.index("--start-date") + 1] == "2026-12-17"
    assert command[command.index("--end-date") + 1] == "2026-12-19"
    assert command[command.index("--owner") + 1] == "姓名:合成负责人乙"
    assert command[command.index("--lookup-number") + 1] == "4"
    assert command[command.index("--export-calendar") + 1] == str(destination.resolve())
    assert "--export-markdown" not in command
    assert str(destination.resolve()) in capsys.readouterr().out


def test_demo_help_describes_calendar_as_explicit_local_export(
    monkeypatch, capsys, demo_modules,
):
    actions, wrapper = demo_modules
    for module in (actions, wrapper):
        monkeypatch.setattr(sys, "argv", [module.__name__ + ".py", "--help"])
        with pytest.raises(SystemExit) as error:
            module.main()
        assert error.value.code == 0
        help_text = capsys.readouterr().out
        assert "--export-calendar" in help_text
        assert "省略该参数不导出日历" in help_text or "省略时不导出日历" in help_text

