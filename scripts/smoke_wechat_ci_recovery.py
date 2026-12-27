#!/usr/bin/env python3
"""Exercise the documented local WeChat todo demo against its checked-in data."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples" / "action_source_context" / "messages.json"
OWNER = "姓名:合成负责人甲"
START_DATE = "2026-12-19"
END_DATE = "2026-12-20"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    source_messages = json.loads(INPUT.read_text(encoding="utf-8"))
    require(
        {"synthetic-action-source-002", "synthetic-action-source-005", "synthetic-action-source-008"}
        <= {item["message_id"] for item in source_messages},
        "输入必须同时包含日期排除项、其他负责人项与目标项",
    )
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temp_root.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    environment["TMPDIR"] = str(temp_root)
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "demo_wechat_actions.py"),
            "--input",
            str(INPUT),
            "--owner",
            OWNER,
            "--start-date",
            START_DATE,
            "--end-date",
            END_DATE,
            "--lookup-number",
            "1",
            "--json",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
    )
    result = json.loads(completed.stdout)
    messages = result["messages"]
    source_count = len(source_messages)
    require(len(messages) == source_count + 2, "应回放全部输入，随后执行筛选与回查命令")
    summary, lookup = messages[source_count:]

    for source, event in zip(source_messages, messages[:source_count], strict=True):
        require(
            (event["messageId"], event["groupId"], event["senderId"], event["text"])
            == (source["message_id"], source["group_id"], source["sender_id"], source["text"]),
            f"实际事件与输入不符：{source['message_id']}",
        )
    require(
        all(item["eventType"] == "wechat.user_message" for item in messages[:source_count]),
        "输入消息的事件类型不符",
    )
    require(summary["eventType"] == lookup["eventType"] == "wechat.command", "命令事件类型不符")
    require(all(item["deliveryStatus"] == "sent" for item in messages), "存在未投递的本地回复")
    command = f"/群摘要 {START_DATE} {END_DATE} 负责人 {OWNER}"
    require(summary["text"] == command, "筛选命令不符")
    require(lookup["text"] == f"{command} 回查 1", "回查必须沿用相同筛选条件")

    summary_reply = summary["reply"]
    for expected in (
        f"{START_DATE} 至 {END_DATE}", "匹配待办：1 条", "负责人：合成负责人甲",
        "synthetic-action-source-008", "期限：后天（2026-12-22）", "回查编号：1",
    ):
        require(expected in summary_reply, f"筛选结果缺少：{expected}")
    for excluded in ("synthetic-action-source-002", "synthetic-action-source-005", "负责人：合成负责人乙"):
        require(excluded not in summary_reply, f"筛选结果混入：{excluded}")

    lookup_reply = result["lookupReply"]
    require(lookup_reply == lookup["reply"], "回查结果与正式事件回复不一致")
    require(summary_reply in result["sentTexts"] and lookup_reply in result["sentTexts"], "本地接收端未收到回复")
    for expected in (
        "待办编号：1", "synthetic-action-source-008",
        "### 待办事项：核对发布清单；负责人：合成负责人甲；期限：后天（2026-12-22）",
        "#### 2026-12-20 10:00:00 · synthetic-member-a",
        "> 行动项：核对发布清单。负责人：合成负责人甲。期限：后天。",
        "synthetic-action-context-007", "> 讨论：昨天的检查结果已单独记录，今天确认新的清单状态。",
        "synthetic-action-context-009", "> 补充：本条核对结果只关联今天的来源消息。",
    ):
        require(expected in lookup_reply, f"原文回查缺少：{expected}")
    for excluded in ("synthetic-action-source-002", "synthetic-action-context-006"):
        require(excluded not in lookup_reply, f"原文回查混入非相邻或日期范围外的消息：{excluded}")

    print("入口：scripts/demo_wechat_actions.py → G4WService / iLink / 发件箱（仅本机）")
    print(f"事件输入：{INPUT.relative_to(ROOT)}；{source_count} 条 wechat.user_message + 2 条 wechat.command；全部 sent")
    for source, event in zip(source_messages, messages[:source_count], strict=True):
        print(
            f"  {source['date']} {source['hour']:02}:00 | {event['groupId']} | "
            f"{event['messageId']} | {event['senderId']} | {event['text']}"
        )
    print(f"筛选命令：{summary['text']}")
    print(f"回查命令：{lookup['text']}")
    print("\n筛选结果（正式回复，省略临时导出路径）：")
    print(summary_reply.partition("📄 Markdown 导出路径：")[0].rstrip())
    print("\n原文上下文（正式回复）：")
    print(lookup_reply)
    print()
    print("通过：真实本地 G4W 演示已回放仓库内群聊事件。")
    print(f"通过：负责人 {OWNER} 和日期 {START_DATE}..{END_DATE} 仅筛出 source-008。")
    print("通过：待办回查包含来源原文及日期范围内的相邻上下文。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
