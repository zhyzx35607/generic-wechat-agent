#!/usr/bin/env python3
"""通过真实本地回放验证微信群聊待办 Markdown 导出 CLI。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_SCRIPT = REPO_ROOT / "scripts/demo_wechat_actions.py"
TMP_ROOT = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()) / "g4w-action-markdown-export-smoke"
GROUP_ID = "action-markdown-export-synthetic-group"
SELECTED_OWNER = "export-owner-a"
OWNER_SELECTOR = f"ID:{SELECTED_OWNER}"
START_DATE = "2026-12-17"
END_DATE = "2026-12-19"
TASK_SELECTED_ONE = "复核支付迁移检查表"
TASK_SELECTED_TWO = "归档故障复盘记录"
TASK_OTHER_OWNER = "复核回滚演练步骤"
TASK_OUTSIDE_DATE = "提交灰度验收记录"
TASK_UNKNOWN_OWNER = "确认未知负责人交接"
TASK_UNASSIGNED = "补齐无负责人检查项"


def _messages() -> list[dict]:
    selected_evidence = (
        f"行动项：{TASK_SELECTED_ONE}；负责人：ID:{SELECTED_OWNER}；期限：明天。\n"
        "## 待办事项\n"
        "- 伪列表不是事项（来源：引用文字）\r"
        "CR 分隔标记\u2028Unicode 分隔标记\n"
        "尾部证据"
    )
    records = [
        ("selected-one", "sender-01", START_DATE, selected_evidence),
        (
            "other-owner", "sender-02", "2026-12-18",
            f"行动项：{TASK_OTHER_OWNER}；负责人：ID:export-owner-b；期限：2026-12-20。",
        ),
        (
            "unknown-owner", "sender-03", "2026-12-18",
            f"行动项：{TASK_UNKNOWN_OWNER}；负责人：ID:unmapped-member；期限：后天。",
        ),
        (
            "selected-two", "sender-04", END_DATE,
            f"行动项：{TASK_SELECTED_TWO}；负责人：ID:{SELECTED_OWNER}；期限：2026-12-22。",
        ),
        (
            "unassigned", "sender-05", "2026-12-18",
            f"待办：{TASK_UNASSIGNED}。",
        ),
        (
            "outside-date", "sender-06", "2026-12-20",
            f"行动项：{TASK_OUTSIDE_DATE}；负责人：ID:{SELECTED_OWNER}；期限：2026-12-23。",
        ),
        ("ordinary", "sender-07", "2026-12-18", "普通讨论：本条消息没有明确待办。"),
    ]
    return [
        {
            "message_id": message_id,
            "group_id": GROUP_ID,
            "sender_id": sender_id,
            "date": message_date,
            "hour": 9 + index,
            "text": text,
        }
        for index, (message_id, sender_id, message_date, text) in enumerate(records)
    ]


def _process_group_exists(process_id: int) -> bool:
    try:
        os.killpg(process_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop_process_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return

    if process.poll() is None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    deadline = time.monotonic() + 2
    while _process_group_exists(process.pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _process_group_exists(process.pid):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.wait(timeout=5)


def _run_cli(arguments: list[str], runtime_root: Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["TMPDIR"] = str(runtime_root)
    environment["G4W_GROUP_DIGEST_TIMEZONE"] = "Asia/Shanghai"
    process = subprocess.Popen(
        [sys.executable, str(DEMO_SCRIPT), *arguments],
        cwd=REPO_ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=90)
    except subprocess.TimeoutExpired as error:
        _stop_process_group(process)
        raise AssertionError("demo CLI 超过 90 秒未退出；已清理其进程组") from error

    linger_deadline = time.monotonic() + 2
    while _process_group_exists(process.pid) and time.monotonic() < linger_deadline:
        time.sleep(0.05)
    if _process_group_exists(process.pid):
        _stop_process_group(process)
        raise AssertionError("demo CLI 退出后仍有本地服务进程残留；已清理其进程组")
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def _write_input(root: Path, messages: list[dict]) -> Path:
    input_path = root / "synthetic-chat.json"
    input_path.write_text(json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
    return input_path


def _run_json(arguments: list[str], runtime_root: Path) -> dict:
    completed = _run_cli([*arguments, "--json"], runtime_root)
    assert completed.returncode == 0, (
        f"demo CLI 退出码为 {completed.returncode}; stderr={completed.stderr[-1500:]!r}"
    )
    try:
        value = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError("demo CLI 未输出有效 JSON") from error
    assert isinstance(value, dict), "demo CLI JSON 顶层必须是对象"
    assert isinstance(value.get("messages"), list), "demo CLI JSON 缺少 messages 数组"
    assert isinstance(value.get("sentTexts"), list), "demo CLI JSON 缺少 sentTexts 数组"
    assert isinstance(value.get("sendmessageCalls"), list), "demo CLI JSON 缺少 sendmessageCalls 数组"
    return value


def _verify_default_compatibility(input_path: Path, runtime_root: Path, export_path: Path) -> dict:
    messages = _messages()
    result = _run_json(["--input", str(input_path)], runtime_root)

    assert "markdownExport" not in result, result.keys()
    assert not export_path.exists(), f"未请求导出却创建了 Markdown 文件：{export_path}"
    assert len(result["messages"]) == len(messages) + 1, result["messages"]
    assert len(result["sentTexts"]) == len(messages) + 1, result["sentTexts"]
    assert len(result["sendmessageCalls"]) == len(messages) + 1, result["sendmessageCalls"]
    assert all(message.get("deliveryStatus") == "sent" for message in result["messages"]), result["messages"]

    sent_text = "\n".join(result["sentTexts"])
    assert "# 群聊摘要：2026-12-17 至 2026-12-20" in sent_text, sent_text
    assert "# 群聊待办清单：" not in sent_text, "默认正式摘要意外改成清单格式"
    assert "- [ ] " not in sent_text, "默认正式摘要意外套用了 checkbox"
    for task in (
        TASK_SELECTED_ONE,
        TASK_SELECTED_TWO,
        TASK_OTHER_OWNER,
        TASK_OUTSIDE_DATE,
        TASK_UNKNOWN_OWNER,
        TASK_UNASSIGNED,
    ):
        assert task in sent_text, f"默认无负责人筛选的摘要丢失任务：{task}"
    return {"messageCount": len(messages), "defaultSummaryVerified": True}


def _verify_filtered_export(input_path: Path, runtime_root: Path, export_path: Path) -> dict:
    result = _run_json([
        "--input", str(input_path),
        "--owner", OWNER_SELECTOR,
        "--start-date", START_DATE,
        "--end-date", END_DATE,
        "--export-markdown", str(export_path),
    ], runtime_root)

    export_info = result.get("markdownExport")
    assert export_info == {"path": str(export_path.resolve()), "itemCount": 2}, export_info
    assert export_path.is_file(), f"CLI 未生成导出文件：{export_path}"
    checklist = export_path.read_text(encoding="utf-8")
    assert checklist.startswith("# 群聊待办清单：2026-12-17 至 2026-12-19\n"), checklist[:200]
    assert f"- 群 ID：`{GROUP_ID}`\n" in checklist
    assert f"- 负责人筛选：{OWNER_SELECTOR}\n" in checklist
    assert "- 日期时区：Asia/Shanghai；相对日期以原消息时间为准，不补充具体时刻。\n" in checklist, checklist
    assert "- 匹配待办：2 条\n" in checklist
    assert checklist.count("- [ ] ") == 2, checklist
    assert (
        f"- [ ] {TASK_SELECTED_ONE}；负责人：ID:{SELECTED_OWNER}；期限：明天（2026-12-18）"
        "（来源：2026-12-17 09:00:00 · sender-01 · 消息 ID：`selected-one`）\n"
    ) in checklist
    assert (
        f"- [ ] {TASK_SELECTED_TWO}；负责人：ID:{SELECTED_OWNER}；期限：2026-12-22"
        "（来源：2026-12-19 12:00:00 · sender-04 · 消息 ID：`selected-two`）\n"
    ) in checklist

    assert "  > ## 待办事项\n" in checklist, "原文中的伪待办 heading 未作为引用保留"
    assert "  > - 伪列表不是事项（来源：引用文字）\n" in checklist
    assert "  > CR 分隔标记\n  > Unicode 分隔标记\n" in checklist, (
        "CR 或 Unicode 行分隔符附近的原文证据丢失/改变了引用结构"
    )
    assert "\n- [ ] 伪列表不是事项" not in checklist, "原文伪列表被误转换成正式 checkbox"
    for excluded in (TASK_OTHER_OWNER, TASK_OUTSIDE_DATE, TASK_UNKNOWN_OWNER, TASK_UNASSIGNED):
        assert excluded not in checklist, f"筛选结果泄漏了不匹配待办：{excluded}"
    assert len(result["sentTexts"]) == len(_messages()) + 1, (
        "Markdown 导出额外触发了微信发送", result["sentTexts"]
    )
    assert len(result["sendmessageCalls"]) == len(_messages()) + 1, result["sendmessageCalls"]
    return {"exportedItemCount": export_info["itemCount"], "rawEvidenceVerified": True}


def _verify_empty_exports(input_path: Path, runtime_root: Path) -> dict:
    owner_export = runtime_root / "no-owner-match.md"
    owner_result = _run_json([
        "--input", str(input_path),
        "--owner", "ID:missing-owner",
        "--start-date", START_DATE,
        "--end-date", END_DATE,
        "--export-markdown", str(owner_export),
    ], runtime_root)
    assert owner_result["markdownExport"] == {"path": str(owner_export.resolve()), "itemCount": 0}
    owner_markdown = owner_export.read_text(encoding="utf-8")
    assert "- 未找到该负责人匹配的待办事项。\n" in owner_markdown
    assert "- [ ] " not in owner_markdown

    date_export = runtime_root / "no-date-match.md"
    date_result = _run_json([
        "--input", str(input_path),
        "--owner", OWNER_SELECTOR,
        "--start-date", "2026-12-30",
        "--end-date", "2026-12-30",
        "--export-markdown", str(date_export),
    ], runtime_root)
    assert date_result["markdownExport"] == {"path": str(date_export.resolve()), "itemCount": 0}
    date_markdown = date_export.read_text(encoding="utf-8")
    assert "- [ ] " not in date_markdown
    assert TASK_SELECTED_ONE not in date_markdown
    assert TASK_SELECTED_TWO not in date_markdown
    return {"emptyOwnerAndDateResultsVerified": True}


def _verify_invalid_arguments(input_path: Path, runtime_root: Path) -> dict:
    invalid_cases = [
        (["--owner", "不是有效选择器"], "负责人"),
        (["--start-date", "2026-02-30"], "日期"),
    ]
    for options, expected_error in invalid_cases:
        before = set(runtime_root.iterdir())
        completed = _run_cli(["--input", str(input_path), *options, "--json"], runtime_root)
        assert completed.returncode != 0, f"非法参数意外成功：{options}"
        assert expected_error in completed.stderr, completed.stderr
        assert set(runtime_root.iterdir()) == before, (
            f"非法参数校验前已启动回放服务或创建文件：{options}"
        )
    return {"invalidArgumentsRejectedBeforeReplay": True}


def main() -> int:
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="smoke-wechat-action-export-", dir=TMP_ROOT) as temporary_root:
        root = Path(temporary_root)
        input_path = _write_input(root, _messages())
        (root / "default-runtime").mkdir()
        (root / "filtered-runtime").mkdir()
        (root / "empty-runtime").mkdir()
        (root / "invalid-runtime").mkdir()

        results = {
            "default": _verify_default_compatibility(
                input_path,
                root / "default-runtime",
                root / "must-not-be-created.md",
            ),
            "filteredExport": _verify_filtered_export(
                input_path,
                root / "filtered-runtime",
                root / "filtered-runtime" / "checklist.md",
            ),
            "emptyResults": _verify_empty_exports(input_path, root / "empty-runtime"),
            "validation": _verify_invalid_arguments(input_path, root / "invalid-runtime"),
        }
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
