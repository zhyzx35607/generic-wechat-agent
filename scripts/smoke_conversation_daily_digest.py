#!/usr/bin/env python3
"""通过真实 CLI 和隔离收件箱数据验证每日会话摘要。"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from generic_wechat_agent.service_inbox import ServiceInboxStore  # noqa: E402


REPORT_DATE = "2026-12-10"
QUIET_DATE = "2026-12-12"
CONTACT = "wx-smoke-daily-digest"
PLATFORM = "gh-smoke-daily-digest"
EXCERPT = "SMOKE-DIGEST-EXCERPT-7F3A"
BEFORE_TEXT = "SMOKE-DIGEST-BEFORE-BOUNDARY-1A2B"
AFTER_TEXT = "SMOKE-DIGEST-AFTER-BOUNDARY-3C4D"


def seed_inbox(state_dir: Path) -> str:
    inbox = ServiceInboxStore(state_dir)
    conversation = inbox.request_handoff(
        CONTACT,
        BEFORE_TEXT,
        "smoke-digest-before",
        "2026-12-09T15:59:59+00:00",
        PLATFORM,
    )
    inbox.append_customer_message(
        CONTACT,
        "上海日期起点边界内消息。",
        "smoke-digest-start-boundary",
        "2026-12-09T16:00:00+00:00",
        PLATFORM,
    )
    inbox.append_customer_message(
        CONTACT,
        f"客户咨询内容包含摘要片段：{EXCERPT}。",
        "smoke-digest-excerpt",
        "2026-12-10T03:05:00+00:00",
        PLATFORM,
    )
    inbox.append_customer_message(
        CONTACT,
        AFTER_TEXT,
        "smoke-digest-after",
        "2026-12-10T16:00:00+00:00",
        PLATFORM,
    )
    inbox.claim(conversation["id"], "烟测客服")
    return conversation["id"]


def run_digest(state_dir: Path, date: str, output: Path | None = None) -> str:
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "PYTHONPATH")
        if key in os.environ
    }
    environment.update({"G4W_STATE_DIR": str(state_dir), "TZ": "UTC"})
    command = [sys.executable, "-m", "G4W", "daily-digest", "--date", date]
    if output is not None:
        command.extend(("--output", str(output)))
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, (
        f"每日摘要 CLI 失败（exit={result.returncode}）：\n"
        f"{result.stderr}\n{result.stdout}"
    )
    return f"{result.stdout}\n{result.stderr}"


def assert_report(report: str, conversation_id: str) -> None:
    assert REPORT_DATE in report, f"摘要缺少日期 {REPORT_DATE}：{report}"
    assert CONTACT in report or conversation_id in report, (
        f"摘要未显示活动会话标识：{report}"
    )
    assert EXCERPT in report, f"摘要缺少预期消息摘录：{report}"
    assert re.search(r"(?:2\s*条(?:消息)?|消息(?:数|数量)?[：: ]*2|共\s*2\s*条)", report), (
        f"摘要未显示预期的 2 条消息计数：{report}"
    )
    assert re.search(
        r"(?:1\s*个(?:活跃)?会话|(?:活跃)?会话数[：: ]*1|活跃会话[：: ]*1)",
        report,
    ), f"摘要未显示预期的 1 个活动会话计数：{report}"
    assert BEFORE_TEXT not in report, "摘要包含上海日期开始边界之外的消息。"
    assert AFTER_TEXT not in report, "摘要包含上海日期结束边界之外的消息。"


def assert_empty_day_notice(report: str) -> None:
    assert QUIET_DATE in report, f"空摘要缺少日期 {QUIET_DATE}：{report}"
    assert re.search(r"没有|暂无|无(?:消息|会话|记录)", report), (
        f"空日期摘要应显示清晰的中文无消息提示：{report}"
    )


def assert_empty_day_export(report: str, output: Path) -> None:
    assert "每日摘要已导出到" in report, f"空摘要未确认导出：{report}"
    assert output.exists(), f"空日期未生成 Markdown 输出：{output}"
    markdown = output.read_text(encoding="utf-8")
    assert QUIET_DATE in markdown, f"空 Markdown 摘要缺少日期 {QUIET_DATE}：{markdown}"
    assert "消息总数：0" in markdown, f"空 Markdown 摘要计数错误：{markdown}"
    assert "当天没有会话消息。" in markdown, f"空 Markdown 摘要缺少提示：{markdown}"


def main() -> int:
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(
        prefix="g4w-daily-digest-smoke-",
        dir=temp_root,
    ) as temp_dir:
        scratch = Path(temp_dir)
        state_dir = scratch / "state"
        state_dir.mkdir()
        conversation_id = seed_inbox(state_dir)

        report_output = scratch / "daily-digest.md"
        report = run_digest(state_dir, REPORT_DATE, report_output)
        assert "每日摘要已导出到" in report, f"CLI 未确认 Markdown 导出：{report}"
        assert report_output.exists(), f"CLI 未创建 Markdown 摘要：{report_output}"
        assert_report(report_output.read_text(encoding="utf-8"), conversation_id)

        empty_report = run_digest(state_dir, QUIET_DATE)
        assert_empty_day_notice(empty_report)

        empty_output = scratch / "quiet-day.md"
        empty_export_report = run_digest(state_dir, QUIET_DATE, empty_output)
        assert_empty_day_export(empty_export_report, empty_output)

    print("每日会话摘要冒烟验证通过：上海日期边界、活动会话计数、摘录及空日期均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
