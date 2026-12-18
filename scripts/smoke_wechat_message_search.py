"""通过真实 G4WService 与本地 iLink 协议端验证微信群消息搜索。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import smoke_wechat_digest as replay_support


START_DATE = "2026-12-17"
END_DATE = "2026-12-18"
SEARCH_TERM = "迁移"
START_MARKER = "SMOKE-SEARCH-START-BOUNDARY-4C21"
END_MARKER = "SMOKE-SEARCH-END-BOUNDARY-7A63"
BEFORE_MARKER = "SMOKE-SEARCH-BEFORE-RANGE-9D02"
AFTER_MARKER = "SMOKE-SEARCH-AFTER-RANGE-18B5"
OTHER_GROUP_MARKER = "SMOKE-SEARCH-OTHER-GROUP-31E8"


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
                    "search-before-range", replay_support.GROUP_A,
                    f"{BEFORE_MARKER} {SEARCH_TERM} 在日期范围之前。", "2026-12-16", hour=23,
                ),
                replay_support.raw_message(
                    "search-start-boundary", replay_support.GROUP_A,
                    f"{START_MARKER} {SEARCH_TERM} 起始日期边界原文。", START_DATE, hour=0,
                ),
                replay_support.raw_message(
                    "search-end-boundary", replay_support.GROUP_A,
                    f"{END_MARKER} {SEARCH_TERM} 结束日期边界原文。", END_DATE, hour=23,
                ),
                replay_support.raw_message(
                    "search-after-range", replay_support.GROUP_A,
                    f"{AFTER_MARKER} {SEARCH_TERM} 在日期范围之后。", "2026-12-19", hour=0,
                ),
                replay_support.raw_message(
                    "search-other-group", replay_support.GROUP_B,
                    f"{OTHER_GROUP_MARKER} {SEARCH_TERM} 群B中的独立原文。", START_DATE,
                ),
            ]
            for message in messages:
                replay_support.send_and_wait(fixture, process, root, message)

            start_command = replay_support.raw_message(
                "search-group-a-command",
                replay_support.GROUP_A,
                f"/群搜 {SEARCH_TERM} {START_DATE} {END_DATE}",
                END_DATE,
                hour=12,
            )
            event, delivery, result = replay_support.send_and_wait(fixture, process, root, start_command)
            assert event["type"] == "wechat.command"
            assert delivery.get("source") == "command"
            assert "匹配消息：2 条" in result
            assert f"[2026-12-17 00:00:00] {replay_support.SENDER_ID}" in result
            assert f"[2026-12-18 23:00:00] {replay_support.SENDER_ID}" in result
            assert START_MARKER in result and END_MARKER in result
            assert BEFORE_MARKER not in result and AFTER_MARKER not in result
            assert OTHER_GROUP_MARKER not in result

            group_b_command = replay_support.raw_message(
                "search-group-b-command",
                replay_support.GROUP_B,
                f"/群搜 {SEARCH_TERM} {START_DATE}",
                END_DATE,
                hour=12,
            )
            event_b, delivery_b, result_b = replay_support.send_and_wait(fixture, process, root, group_b_command)
            assert event_b["type"] == "wechat.command"
            assert delivery_b.get("source") == "command"
            assert OTHER_GROUP_MARKER in result_b
            assert START_MARKER not in result_b and END_MARKER not in result_b

            empty_command = replay_support.raw_message(
                "search-no-match-command",
                replay_support.GROUP_A,
                f"/群搜 不存在的词 {START_DATE} {END_DATE}",
                END_DATE,
                hour=13,
            )
            event_empty, delivery_empty, result_empty = replay_support.send_and_wait(
                fixture, process, root, empty_command,
            )
            assert event_empty["type"] == "wechat.command"
            assert delivery_empty.get("source") == "command"
            assert "没有包含关键词「不存在的词」的本群已记录消息" in result_empty
            assert not fixture.errors, fixture.errors

            process.send_signal(signal.SIGINT)
            assert process.wait(timeout=10) == 0
            assert (root / "stopped").exists()
            return {
                "command": f"/群搜 {SEARCH_TERM} {START_DATE} {END_DATE}",
                "groupAResult": result,
                "groupBResult": result_b,
                "noMatchResult": result_empty,
                "replayedMessages": len(messages),
                "boundary": "真实 G4WService/iLink 入站、命令分发和发件箱链路；仅使用离线合成消息，不调用在线模型或真实微信账号。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"WeChat message search replay failed: {error}\nService log:\n{detail}") from error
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
    with tempfile.TemporaryDirectory(prefix="g4w-wechat-message-search-") as temporary_directory:
        result = replay(Path(temporary_directory))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
