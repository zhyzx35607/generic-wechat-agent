"""通过真实 G4WService 与本地 iLink 协议端验证群待办摘要来源。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import smoke_wechat_digest as replay_support


SHANGHAI = timezone(timedelta(hours=8), name="Asia/Shanghai")
REPORT_DATE = datetime.now(SHANGHAI).date().isoformat()
GROUP_ID = "smoke-conversation-actions-group"
OWNER_SENDER_ID = "smoke-conversation-actions-owner"
UNASSIGNED_SENDER_ID = "smoke-conversation-actions-unassigned"
TASK_MARKER = "SMOKE-CONVERSATION-ACTIONS-TASK-47A1"
UNASSIGNED_MARKER = "SMOKE-CONVERSATION-ACTIONS-UNASSIGNED-82CD"
TASK_TEXT = f"{TASK_MARKER} 待办：提交灰度检查清单。负责人：林晓。期限：2026-12-23。"
UNASSIGNED_TEXT = f"{UNASSIGNED_MARKER} 待办：检查灰度回滚记录。"
TASK = "提交灰度检查清单"
UNASSIGNED_TASK = "检查灰度回滚记录"
OWNER = "林晓"
DEADLINE = "2026-12-23"


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = os.environ.copy()
            repo_root = str(Path(__file__).resolve().parents[1])
            pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = repo_root if not pythonpath else f"{repo_root}{os.pathsep}{pythonpath}"
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    str(Path(replay_support.__file__).resolve()),
                    "--work-dir",
                    str(root),
                    "--service",
                    base_url,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "service startup")

            messages = [
                replay_support.raw_message(
                    "conversation-actions-owned-task",
                    GROUP_ID,
                    TASK_TEXT,
                    REPORT_DATE,
                    hour=9,
                    sender_id=OWNER_SENDER_ID,
                ),
                replay_support.raw_message(
                    "conversation-actions-unassigned-task",
                    GROUP_ID,
                    UNASSIGNED_TEXT,
                    REPORT_DATE,
                    hour=10,
                    sender_id=UNASSIGNED_SENDER_ID,
                ),
            ]
            for message in messages:
                event, delivery, _ = replay_support.send_and_wait(fixture, process, root, message)
                assert event["type"] == "wechat.user_message", event
                assert delivery.get("source") == "conductor", delivery

            command = replay_support.raw_message(
                "conversation-actions-digest-command",
                GROUP_ID,
                f"/群摘要 {REPORT_DATE}",
                REPORT_DATE,
                hour=11,
            )
            event, delivery, reply = replay_support.send_and_wait(fixture, process, root, command)
            assert event["type"] == "wechat.command", event
            assert delivery.get("source") == "command", delivery

            expected_items = (
                f"{TASK}；负责人：{OWNER}；期限：{DEADLINE}（来源：{REPORT_DATE} 09:00:00 · {OWNER_SENDER_ID} · 消息 ID：`conversation-actions-owned-task`）",
                f"{UNASSIGNED_TASK}；负责人：未明确标注；期限：未明确标注（来源：{REPORT_DATE} 10:00:00 · {UNASSIGNED_SENDER_ID} · 消息 ID：`conversation-actions-unassigned-task`）",
            )
            for expected in (
                "## 待办事项",
                *expected_items,
                f"> {TASK_TEXT}",
                f"> {UNASSIGNED_TEXT}",
            ):
                assert expected in reply, f"group digest omitted {expected!r}: {reply}"

            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "date": REPORT_DATE,
                "groupId": GROUP_ID,
                "command": f"/群摘要 {REPORT_DATE}",
                "tasks": [TASK, UNASSIGNED_TASK],
                "owner": OWNER,
                "deadline": DEADLINE,
                "unassignedFields": "负责人和期限均显示为未明确标注",
                "sourceAssertions": [
                    f"{REPORT_DATE} 09:00:00 · {OWNER_SENDER_ID} · 消息 ID：`conversation-actions-owned-task`",
                    f"{REPORT_DATE} 10:00:00 · {UNASSIGNED_SENDER_ID} · 消息 ID：`conversation-actions-unassigned-task`",
                ],
                "rawMessagesPreserved": True,
                "boundary": "合成群消息经真实 G4WService/iLink 入站、群摘要命令和协议发件箱返回，未连接真实微信账号。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"Conversation actions replay failed: {error}\nService log:\n{detail}") from error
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
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix="g4w-conversation-actions-", dir=temp_root) as work_dir:
        print(json.dumps(replay(Path(work_dir)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
