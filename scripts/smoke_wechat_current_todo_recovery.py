"""通过真实本地服务验证微信群待办生成、原文回查和跨群隔离。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import smoke_wechat_digest as replay_support


START_DATE = "2026-12-18"
END_DATE = "2026-12-20"
OWNER = "合成负责人甲"
COMMAND = f"/群摘要 {START_DATE} {END_DATE} 负责人 姓名:{OWNER}"
GROUP_CASES = (
    {
        "label": "群甲",
        "group_id": replay_support.GROUP_A,
        "prefix": "current-todo-group-a",
        "date": START_DATE,
        "deadline": "2026-12-20",
        "task": "核对群甲发布清单",
    },
    {
        "label": "群乙",
        "group_id": replay_support.GROUP_B,
        "prefix": "current-todo-group-b",
        "date": END_DATE,
        "deadline": "2026-12-22",
        "task": "核对群乙交付清单",
    },
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def replay(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    fixture = replay_support.ILinkFixture(root)
    base_url = fixture.start()
    log_path = root / "service.log"
    process = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            environment = {
                "HOME": str(root),
                "PATH": os.defpath,
                "PYTHONIOENCODING": "utf-8",
                "TMPDIR": str(root),
                "G4W_GROUP_DIGEST_TIMEZONE": "Asia/Shanghai",
            }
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
            replay_support.wait_for(lambda: (root / "ready").exists(), process, "服务启动")

            excluded = (
                ("current-todo-before-date", "日期范围之前的群甲事项", "2026-12-17", OWNER),
                ("current-todo-after-date", "日期范围之后的群甲事项", "2026-12-21", OWNER),
                ("current-todo-other-owner", "其他负责人的群甲事项", "2026-12-19", "合成负责人乙"),
            )
            messages = [
                replay_support.raw_message(
                    message_id,
                    replay_support.GROUP_A,
                    f"行动项：{task}。负责人：{owner}。期限：明天。",
                    date,
                )
                for message_id, task, date, owner in excluded
            ]
            for case in GROUP_CASES:
                messages.extend([
                    replay_support.raw_message(
                        f"{case['prefix']}-previous", case["group_id"],
                        f"讨论：{case['label']}清单需要逐条核对。", case["date"], hour=9,
                    ),
                    replay_support.raw_message(
                        f"{case['prefix']}-source", case["group_id"],
                        f"行动项：{case['task']}。负责人：{OWNER}。期限：后天。", case["date"], hour=10,
                    ),
                    replay_support.raw_message(
                        f"{case['prefix']}-next", case["group_id"],
                        f"补充：{case['label']}清单核对后保留本群记录。", case["date"], hour=11,
                    ),
                ])
            for message in messages:
                event, delivery, _reply = replay_support.send_and_wait(fixture, process, root, message)
                require(event["type"] == "wechat.user_message", "普通消息未通过真实入站事件")
                require(delivery.get("source") == "conductor", "普通消息未通过离线会话边界")

            stored = replay_support.read_json(root / "state/group-messages.json", {}).get("messages", [])
            require(len(stored) == len(messages), "持久化群消息数量不符")
            for message in messages:
                record = next(
                    (item for item in stored if item.get("messageId") == message["message_id"]),
                    None,
                )
                require(record is not None, f"缺少持久化群消息：{message['message_id']}")
                require(record.get("accountId") == replay_support.ACCOUNT_ID, "持久化账号不符")
                require(record.get("groupId") == message["group_id"], "持久化群标识不符")
                require(record.get("senderId") == message["from_user_id"], "持久化发送者不符")
                require(
                    record.get("text") == message["item_list"][0]["text_item"]["text"],
                    "持久化原文不符",
                )

            results = []
            for case in GROUP_CASES:
                replies = []
                for suffix, command in (("list", COMMAND), ("lookup", f"{COMMAND} 回查 1")):
                    event, delivery, reply = replay_support.send_and_wait(
                        fixture, process, root,
                        replay_support.raw_message(
                            f"{case['prefix']}-{suffix}", case["group_id"], command, END_DATE, hour=12,
                        ),
                    )
                    require(event["type"] == "wechat.command", "待办命令未通过真实命令事件")
                    require(delivery.get("source") == "command", "待办命令未通过真实命令分发")
                    replies.append(reply)

                listing, lookup = replies
                source_id = f"{case['prefix']}-source"
                source_text = f"行动项：{case['task']}。负责人：{OWNER}。期限：后天。"
                detail = f"{case['task']}；负责人：{OWNER}；期限：后天（{case['deadline']}）"
                for expected in ("匹配待办：1 条", "回查编号：1", source_id, detail, source_text):
                    require(expected in listing, f"{case['label']}待办清单缺少：{expected}")
                for expected in (
                    "待办编号：1",
                    f"### 待办事项：{detail}",
                    f"#### {case['date']} 10:00:00 · {replay_support.SENDER_ID} · 消息 ID：`{source_id}`",
                    f"> {source_text}",
                    f"### 上一条 · {case['date']} 09:00:00 · {replay_support.SENDER_ID} · 消息 ID：`{case['prefix']}-previous`",
                    f"> 讨论：{case['label']}清单需要逐条核对。",
                    f"### 下一条 · {case['date']} 11:00:00 · {replay_support.SENDER_ID} · 消息 ID：`{case['prefix']}-next`",
                    f"> 补充：{case['label']}清单核对后保留本群记录。",
                ):
                    require(expected in lookup, f"{case['label']}原文回查缺少：{expected}")
                for reply in replies:
                    require(f"群 ID：`{case['group_id']}`" in reply, "回复群标识不符")
                    for other_case in GROUP_CASES:
                        if other_case["group_id"] != case["group_id"]:
                            for marker in (other_case["group_id"], other_case["prefix"], other_case["label"]):
                                require(marker not in reply, f"{case['label']}回复混入其他群内容：{marker}")
                    for message_id, task, _date, _owner in excluded:
                        require(
                            message_id not in reply and task not in reply,
                            f"回复混入筛选范围外消息：{message_id}",
                        )
                results.append({
                    "群": case["label"],
                    "筛选命令": COMMAND,
                    "待办清单": listing.partition("📄 Markdown 导出路径：")[0].rstrip(),
                    "回查命令": f"{COMMAND} 回查 1",
                    "原文回查": lookup,
                })

            session_inputs = replay_support.read_json_lines(root / "session-inputs.jsonl")
            require(len(session_inputs) == len(messages), "待办命令意外进入离线模型边界")
            require(not fixture.errors, str(fixture.errors))
            process.send_signal(signal.SIGINT)
            return_code = process.wait(timeout=10)
            require(return_code == 0, "服务未正常退出")
            require((root / "stopped").exists(), "缺少服务停止标记")
            return {
                "验证结论": "通过",
                "入口": "G4WService → CommandRouter → 群摘要待办与原文回查 → 发件箱 → 本机 iLink 接收端",
                "持久化普通群消息数": len(messages),
                "真实命令事件数": len(results) * 2,
                "结果": results,
                "边界": "仅使用临时持久化目录和双群合成消息，不调用在线模型或真实微信账号；本机协议 HTTP 200、ret=0 和发件箱 sent 不代表真实微信平台送达。",
            }
    except Exception as error:
        detail = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        raise AssertionError(f"微信群待办恢复回放失败：{error}\n服务日志：\n{detail}") from error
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
    with tempfile.TemporaryDirectory(
        prefix="g4w-wechat-current-todo-recovery-", dir=os.environ.get("TMPDIR"),
    ) as temporary_directory:
        result = replay(Path(temporary_directory))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
