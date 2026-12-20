"""验证基础安装后的群待办摘要可通过 iLink 正常交付。"""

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
GROUP_ID = "smoke-clean-start-group"
OWNER_SENDER_ID = "smoke-clean-start-owner"
TASK_MARKER = "SMOKE-CLEAN-START-TASK-724C"
TASK_TEXT = f"{TASK_MARKER} 待办：提交灰度检查清单。负责人：林晓。期限：2026-12-23。"
TASK = "提交灰度检查清单"
OWNER = "林晓"
DEADLINE = "2026-12-23"


def clean_python_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE"):
        environment.pop(name, None)
    return environment


def run_install(venv_python: Path, repo_root: Path) -> None:
    result = subprocess.run(
        [str(venv_python), "-m", "pip", "install", "-e", "."],
        cwd=repo_root,
        env=clean_python_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise AssertionError(
            "fresh editable install failed\n"
            f"stdout:\n{result.stdout}\n"
            f"stderr:\n{result.stderr}"
        )


def replay(work_dir: Path, venv_python: Path) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(work_dir)
    base_url = fixture.start()
    log_path = work_dir / "service.log"
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [
                    str(venv_python),
                    "-I",
                    "-u",
                    str(Path(replay_support.__file__).resolve()),
                    "--work-dir",
                    str(work_dir),
                    "--service",
                    base_url,
                ],
                cwd=work_dir,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=clean_python_environment(),
            )
            replay_support.wait_for(lambda: (work_dir / "ready").exists(), process, "service startup")

            task_message = replay_support.raw_message(
                "clean-start-task",
                GROUP_ID,
                TASK_TEXT,
                REPORT_DATE,
                hour=9,
                sender_id=OWNER_SENDER_ID,
            )
            event, delivery, _ = replay_support.send_and_wait(fixture, process, work_dir, task_message)
            assert event["type"] == "wechat.user_message", event
            assert delivery.get("source") == "conductor", delivery

            command = replay_support.raw_message(
                "clean-start-digest-command",
                GROUP_ID,
                f"/群摘要 {REPORT_DATE}",
                REPORT_DATE,
                hour=10,
            )
            event, delivery, reply = replay_support.send_and_wait(fixture, process, work_dir, command)
            assert event["type"] == "wechat.command", event
            assert delivery.get("source") == "command", delivery

            source_evidence = (
                f"{REPORT_DATE} 09:00:00 · {OWNER_SENDER_ID} · 消息 ID：`clean-start-task`"
            )
            for expected in (
                "## 待办事项",
                f"{TASK}；负责人：{OWNER}；期限：{DEADLINE}（来源：{source_evidence}）",
                f"> {TASK_TEXT}",
            ):
                assert expected in reply, f"delivered digest omitted {expected!r}: {reply}"

            assert not fixture.errors, fixture.errors
            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (work_dir / "stopped").exists()
            return {
                "installation": "fresh temporary venv; python -m pip install -e .",
                "python": str(venv_python),
                "date": REPORT_DATE,
                "command": f"/群摘要 {REPORT_DATE}",
                "deliveredTask": TASK,
                "owner": OWNER,
                "deadline": DEADLINE,
                "sourceEvidence": source_evidence,
                "quotedOriginal": TASK_TEXT,
                "deliveryStatus": delivery.get("status"),
                "boundary": "基础依赖全新安装后，通过真实 G4WService 和本地 iLink fixture 回放；未连接真实微信账号或模型。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"Clean-start delivery replay failed: {error}\nService log:\n{detail}") from error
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
    repo_root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="g4w-clean-start-", dir=temp_root) as temp_dir:
        root = Path(temp_dir)
        venv_dir = root / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
        venv_python = venv_dir / "bin" / "python"
        run_install(venv_python, repo_root)
        print(json.dumps(replay(root / "work", venv_python), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
