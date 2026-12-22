#!/usr/bin/env python3
"""通过正式 G4WService 与本机 iLink 回放验证微信群待办改期。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import smoke_wechat_digest as support


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples/todo_reschedule/messages.json"
REPORT_DATE = "2026-12-18"
GROUP_A = "reschedule-synthetic-group-a"
GROUP_B = "reschedule-synthetic-group-b"
GROUP_A_TASKS = (
    "整理迁移检查表",
    "提交灰度验收记录",
    "归档支付验收记录",
)
GROUP_B_TASK = "核对采购验收清单"
RESCHEDULED_A = "2026-12-27"
RESCHEDULED_B = "2026-12-28"
UNDATED_TASK = "补充上线观测说明"
RESCHEDULED_UNDATED = "2026-12-29"
ORIGINAL_A = "2026-12-20"
ORIGINAL_B = "2026-12-24"
OWNER = "合成负责人甲"


def start_service(root: Path, base_url: str, log_path: Path) -> subprocess.Popen:
    (root / "ready").unlink(missing_ok=True)
    (root / "stopped").unlink(missing_ok=True)
    env = {
        "HOME": str(root),
        "PATH": os.defpath,
        "PYTHONIOENCODING": "utf-8",
        "TMPDIR": str(root),
        "G4W_GROUP_DIGEST_TIMEZONE": "Asia/Shanghai",
    }
    with log_path.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-u",
                str(Path(support.__file__).resolve()),
                "--work-dir",
                str(root),
                "--service",
                base_url,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
    support.wait_for(lambda: (root / "ready").exists(), process, "本地 G4WService 启动")
    return process


def stop_service(process: subprocess.Popen, root: Path) -> None:
    process.send_signal(signal.SIGINT)
    assert process.wait(timeout=10) == 0, "G4WService 未正常退出"
    assert (root / "stopped").exists(), "G4WService 未记录正常退出"


def assert_todo_deadline(reply: str, task: str, deadline: str) -> None:
    lines = [line for line in reply.splitlines() if line.startswith("- ") and task in line]
    assert len(lines) == 1, f"摘要中没有唯一待办详情：{task}\n{reply}"
    assert f"期限：{deadline}" in lines[0], lines[0]


def assert_todo_detail(reply: str, task: str, owner: str, deadline: str) -> None:
    expected = f"- {task}；负责人：{owner}；期限：{deadline}"
    assert any(line.startswith(expected) for line in reply.splitlines()), (
        f"待办详情与预期不符：{expected}\n{reply}"
    )


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    source_bytes = FIXTURE.read_bytes()
    messages = json.loads(source_bytes)
    assert len(messages) == 5, "固定样例应包含五条原始群消息"
    assert {item["group_id"] for item in messages} == {GROUP_A, GROUP_B}

    fixture = support.ILinkFixture(root)
    log_path = root / "service.log"
    process = None
    command_evidence = []
    command_ids = []
    store_path = root / "state/group-messages.json"

    def send(message_id: str, group_id: str, text: str, *, hour: int = 23):
        command_ids.append(message_id)
        message = support.raw_message(
            message_id,
            group_id,
            text,
            REPORT_DATE,
            hour=hour,
            sender_id=messages[0]["sender_id"],
        )
        event, delivery, reply, calls = support.send_and_wait(
            fixture, process, root, message, include_calls=True,
        )
        assert event.get("type") == "wechat.command", (text, event)
        assert delivery.get("source") == "command", (text, delivery)
        assert calls and all(call["httpStatus"] == 200 for call in calls), (text, calls)
        command_evidence.append({"command": text, "reply": reply})
        return reply

    try:
        base_url = fixture.start()
        process = start_service(root, base_url, log_path)
        for item in messages:
            source_message = support.raw_message(
                item["message_id"],
                item["group_id"],
                item["text"],
                item["date"],
                hour=item["hour"],
                sender_id=item["sender_id"],
            )
            support.send_and_wait(fixture, process, root, source_message)

        stored_messages = json.loads(store_path.read_text(encoding="utf-8"))["messages"]
        stored_ids = {item["messageId"] for item in stored_messages}
        assert {item["message_id"] for item in messages} <= stored_ids, "正式入口未持久化全部样例消息"

        summary_a = send("todo-reschedule-summary-a-initial", GROUP_A, f"/群摘要 {REPORT_DATE}")
        summary_b = send("todo-reschedule-summary-b-initial", GROUP_B, f"/群摘要 {REPORT_DATE}")
        assert all(task in summary_a for task in GROUP_A_TASKS), summary_a
        assert_todo_detail(summary_a, UNDATED_TASK, OWNER, "未明确标注")
        assert GROUP_B_TASK not in summary_a, "群 A 摘要泄漏群 B 待办"
        assert GROUP_B_TASK in summary_b, summary_b
        assert not any(task in summary_b for task in GROUP_A_TASKS), "群 B 摘要泄漏群 A 待办"

        reply_a = send(
            "todo-reschedule-update-a",
            GROUP_A,
            f"/待办改期 1 {RESCHEDULED_A}",
        )
        assert "整理迁移检查表" in reply_a, reply_a
        assert ORIGINAL_A in reply_a and RESCHEDULED_A in reply_a, reply_a

        summary_b_after_a = send(
            "todo-reschedule-summary-b-after-a",
            GROUP_B,
            f"/群摘要 {REPORT_DATE}",
        )
        assert_todo_deadline(summary_b_after_a, GROUP_B_TASK, "2026-12-24")

        reply_b = send(
            "todo-reschedule-update-b",
            GROUP_B,
            f"/待办改期 1 {RESCHEDULED_B}",
        )
        assert GROUP_B_TASK in reply_b, reply_b
        assert ORIGINAL_B in reply_b and RESCHEDULED_B in reply_b, reply_b

        stored_state = json.loads(store_path.read_text(encoding="utf-8"))
        todo_overrides = stored_state.get("todoOverrides", [])
        account_overrides = [
            item for item in todo_overrides if item.get("accountId") == support.ACCOUNT_ID
        ]
        assert {
            (item.get("groupId"), item.get("deadline")) for item in account_overrides
        } == {(GROUP_A, RESCHEDULED_A), (GROUP_B, RESCHEDULED_B)}, (
            "待办期限覆盖没有按账号和群聊持久化到 group-messages.json",
            account_overrides,
        )
        assert len(account_overrides) == len(todo_overrides), "期限覆盖中出现其他账号状态"

        overrides_after_success = store_path.read_bytes()
        invalid_date = send(
            "todo-reschedule-invalid-date",
            GROUP_A,
            "/待办改期 2 2026-02-30",
        )
        assert "无效" in invalid_date, invalid_date
        assert store_path.read_bytes() == overrides_after_success, "无效日期意外修改待办期限"

        unknown_number = send(
            "todo-reschedule-unknown-number",
            GROUP_A,
            "/待办改期 99 2026-12-31",
        )
        assert "没有待办编号 99" in unknown_number, unknown_number
        assert store_path.read_bytes() == overrides_after_success, "未知编号意外修改待办期限"

        completed_todo = send(
            "todo-reschedule-completed-todo",
            GROUP_A,
            "/待办改期 3 2026-12-31",
        )
        assert "已完成" in completed_todo and "不能改期" in completed_todo, completed_todo
        assert store_path.read_bytes() == overrides_after_success, "已完成事项意外修改待办期限"

        newly_dated_todo = send(
            "todo-reschedule-first-deadline-set",
            GROUP_A,
            f"/待办改期 4 {RESCHEDULED_UNDATED}",
        )
        assert UNDATED_TASK in newly_dated_todo and RESCHEDULED_UNDATED in newly_dated_todo, (
            newly_dated_todo
        )

        updated_summary_a = send(
            "todo-reschedule-summary-a-updated",
            GROUP_A,
            f"/群摘要 {REPORT_DATE}",
        )
        updated_summary_b = send(
            "todo-reschedule-summary-b-updated",
            GROUP_B,
            f"/群摘要 {REPORT_DATE}",
        )
        assert_todo_deadline(updated_summary_a, GROUP_A_TASKS[0], RESCHEDULED_A)
        assert_todo_detail(updated_summary_a, GROUP_A_TASKS[0], OWNER, RESCHEDULED_A)
        assert_todo_detail(updated_summary_a, GROUP_A_TASKS[1], OWNER, "2026-12-21")
        assert_todo_detail(updated_summary_a, UNDATED_TASK, OWNER, RESCHEDULED_UNDATED)
        assert_todo_deadline(updated_summary_b, GROUP_B_TASK, RESCHEDULED_B)
        assert_todo_detail(updated_summary_b, GROUP_B_TASK, OWNER, RESCHEDULED_B)

        stop_service(process, root)
        process = None
        process = start_service(root, base_url, log_path)

        persisted_summary_a = send(
            "todo-reschedule-summary-a-after-restart",
            GROUP_A,
            f"/群摘要 {REPORT_DATE}",
        )
        persisted_summary_b = send(
            "todo-reschedule-summary-b-after-restart",
            GROUP_B,
            f"/群摘要 {REPORT_DATE}",
        )
        assert_todo_deadline(persisted_summary_a, GROUP_A_TASKS[0], RESCHEDULED_A)
        assert_todo_detail(persisted_summary_a, UNDATED_TASK, OWNER, RESCHEDULED_UNDATED)
        assert_todo_deadline(persisted_summary_b, GROUP_B_TASK, RESCHEDULED_B)

        assert not fixture.errors, f"本地 iLink 协议错误：{fixture.errors}"
        expected_ids = [item["message_id"] for item in messages] + command_ids
        assert all(fixture.consumed_count(message_id) == 1 for message_id in expected_ids), "消息被重复消费或未消费"
        protocol_calls = fixture.send_call_records()
        assert all(call["httpStatus"] == 200 and call["response"]["ret"] == 0 for call in protocol_calls)
        stop_service(process, root)
        process = None

        assert FIXTURE.read_bytes() == source_bytes, "脱敏输入样例被修改"
        return {
            "smoke": "wechat_todo_reschedule",
            "sourceFixture": str(FIXTURE.relative_to(ROOT)),
            "receivedMessageCount": len(expected_ids),
            "groupA": GROUP_A,
            "groupB": GROUP_B,
            "rescheduledDeadlines": {GROUP_A: RESCHEDULED_A, GROUP_B: RESCHEDULED_B},
            "failureCases": [
                "invalid_date",
                "unknown_number",
                "completed_todo",
            ],
            "restartVerified": True,
            "commands": command_evidence,
            "protocolSendCount": len(protocol_calls),
            "sourceMessagesUnchanged": True,
        }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"WeChat todo reschedule replay failed: {error}\nService log:\n{detail}") from error
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        fixture.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path)
    args = parser.parse_args()
    if args.work_dir:
        print(json.dumps(replay(args.work_dir), ensure_ascii=False, indent=2))
        return 0
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-todo-reschedule-", dir=temp_root) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
