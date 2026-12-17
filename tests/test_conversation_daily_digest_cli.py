import sys

import pytest

from G4W.cli.main import main
from generic_wechat_agent.service_inbox import ServiceInboxStore


def _run_cli(monkeypatch, capsys, *arguments):
    monkeypatch.setattr(sys, "argv", ["python -m G4W", *arguments])
    main()
    return capsys.readouterr()


def test_daily_digest_cli_prints_markdown_for_date(
    tmp_path, monkeypatch, capsys,
):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("G4W_STATE_DIR", str(state_dir))
    ServiceInboxStore(state_dir).request_handoff(
        "openid-digest-cli",
        "请问明天还营业吗？",
        "digest-cli-message",
        "2026-12-09T08:00:00+08:00",
    )

    result = _run_cli(monkeypatch, capsys, "daily-digest", "--date", "2026-12-09")

    assert "微信每日会话摘要（2026-12-09）" in result.out
    assert "消息总数：1" in result.out
    assert "请问明天还营业吗？" in result.out
    assert result.err == ""


def test_daily_digest_cli_exports_markdown(tmp_path, monkeypatch, capsys):
    state_dir = tmp_path / "state"
    monkeypatch.setenv("G4W_STATE_DIR", str(state_dir))
    ServiceInboxStore(state_dir).request_handoff(
        "openid-digest-export",
        "希望预订周末时段。",
        "digest-export-message",
        "2026-12-09T08:00:00+08:00",
    )
    output = tmp_path / "digest.md"

    result = _run_cli(
        monkeypatch,
        capsys,
        "daily-digest",
        "--date",
        "2026-12-09",
        "--output",
        str(output),
    )

    assert "每日摘要已导出到" in result.out
    assert "消息总数：1" in output.read_text(encoding="utf-8")
    assert "希望预订周末时段。" in output.read_text(encoding="utf-8")


def test_daily_digest_cli_reports_no_messages_without_output_file(
    tmp_path, monkeypatch, capsys,
):
    monkeypatch.setenv("G4W_STATE_DIR", str(tmp_path / "state"))
    output = tmp_path / "digest.md"

    result = _run_cli(monkeypatch, capsys, "daily-digest", "--date", "2026-12-09")

    assert result.out.strip() == "2026-12-09 没有会话消息。"
    assert not output.exists()


def test_daily_digest_cli_exports_empty_digest_when_output_is_requested(
    tmp_path, monkeypatch, capsys,
):
    monkeypatch.setenv("G4W_STATE_DIR", str(tmp_path / "state"))
    output = tmp_path / "digest.md"

    result = _run_cli(
        monkeypatch,
        capsys,
        "daily-digest",
        "--date",
        "2026-12-09",
        "--output",
        str(output),
    )

    exported = output.read_text(encoding="utf-8")
    assert "每日摘要已导出到" in result.out
    assert "消息总数：0" in exported
    assert "当天没有会话消息。" in exported


def test_daily_digest_cli_requires_date(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("G4W_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(sys, "argv", ["python -m G4W", "daily-digest"])

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 2
    assert "需要提供 --date" in capsys.readouterr().err


@pytest.mark.parametrize("digest_date", ["2026-2-09", "2026-02-30", "not-a-date"])
def test_daily_digest_cli_rejects_invalid_date(
    tmp_path, monkeypatch, capsys, digest_date,
):
    monkeypatch.setenv("G4W_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(
        sys,
        "argv",
        ["python -m G4W", "daily-digest", "--date", digest_date],
    )

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 2
    assert "--date 必须使用 YYYY-MM-DD 格式" in capsys.readouterr().err
